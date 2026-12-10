# Fabric notebook source

# METADATA ********************

# META {
# META   "kernel_info": {
# META     "name": "synapse_pyspark"
# META   },
# META   "dependencies": {
# META     "lakehouse": {
# META       "default_lakehouse": "ba387aa4-1bdf-4025-82a7-dd1088cc54e9",
# META       "default_lakehouse_name": "lakehouse_main",
# META       "default_lakehouse_workspace_id": "b65d3872-5d59-411e-aa99-ab3f6beff293",
# META       "known_lakehouses": [
# META         {
# META           "id": "ba387aa4-1bdf-4025-82a7-dd1088cc54e9"
# META         }
# META       ]
# META     },
# META     "environment": {
# META       "environmentId": "6c9732e3-e471-ab0f-485e-0e22f138c1eb",
# META       "workspaceId": "00000000-0000-0000-0000-000000000000"
# META     }
# META   }
# META }

# MARKDOWN ********************

# # Parameters 
# Click the `...` in the cell below to toggle parameter cell

# PARAMETERS CELL ********************

KEY_VAULT_URL = "https://kv-de-path-2fee01e0.vault.azure.net/"
SECRET_NAME = "paysim-api-key"
API_BASE_URL = "https://ca-paysim-api.orangemoss-4827bdde.eastus.azurecontainerapps.io"
PAGE_SIZE = 500
FIRST_TIMEOUT = (10.0, 90.0)
STEADY_TIMEOUT = (10.0, 30.0)
MAX_ATTEMPTS = 5         # Total attempts per page (1 initial + up to 4 retries)
BASE_BACKOFF_S = 1.0
MAX_BACKOFF_S = 30.0     # Exponential backoff capped

# METADATA ********************

# META {
# META   "language": "python",
# META   "language_group": "synapse_pyspark"
# META }

# MARKDOWN ********************

# # Load shared Notebook `nb_batch_helper`

# CELL ********************

%run ./nb_batch_helper

# METADATA ********************

# META {
# META   "language": "python",
# META   "language_group": "synapse_pyspark"
# META }

# MARKDOWN ********************

# # ResilientPaySimClient
# This is a resilient session and paginated client

# CELL ********************

from __future__ import annotations

import json
import random
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Iterator, Optional

import requests

RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})


class ApiAuthError(RuntimeError):
    """Raised immediately on HTTP 401 Unauthorized (fail fast, no retry)."""


@dataclass(frozen=True)
class PageFetchResult:
    """Output contract per page for S1-06 Bronze staging."""
    page: int
    page_size: int
    body: dict[str, Any]
    request_url: str
    request_time_utc: str


@dataclass
class ResilientPaySimClient:
    base_url: str
    api_key: str
    page_size: int = 500
    first_timeout: tuple[float, float] = (10.0, 90.0)
    steady_timeout: tuple[float, float] = (10.0, 30.0)
    max_attempts: int = 5
    base_backoff_s: float = 1.0
    max_backoff_s: float = 30.0
    retry_logs: list[dict[str, Any]] = field(default_factory=list, init=False)
    _first_request_done: bool = field(default=False, init=False, repr=False)

    def __post_init__(self) -> None:
        if not self.api_key or not self.api_key.strip():
            raise ValueError("API key must be non-empty.")
        if self.first_timeout[1] < 60.0:
            raise ValueError(f"First-request read timeout must be >= 60s, got {self.first_timeout[1]}s")

        self.base_url = self.base_url.rstrip("/")
        self.session = requests.Session()
        # Never log or print self.session.headers
        self.session.headers.update({
            "X-API-Key": self.api_key,
            "Accept": "application/json",
            "Accept-Encoding": "gzip",
        })

    def _current_timeout(self) -> tuple[float, float]:
        return self.steady_timeout if self._first_request_done else self.first_timeout

    @staticmethod
    def _parse_retry_after(header_value: Optional[str], fallback_s: float) -> float:
        if not header_value:
            return fallback_s
        try:
            return max(0.0, float(header_value.strip()))
        except ValueError:
            try:
                retry_dt = parsedate_to_datetime(header_value)
                if retry_dt.tzinfo is None:
                    retry_dt = retry_dt.replace(tzinfo=timezone.utc)
                return max(0.0, (retry_dt - datetime.now(timezone.utc)).total_seconds())
            except Exception:
                return fallback_s

    def _record_retry(
        self,
        *,
        page: int,
        attempt: int,
        status_code: Optional[int],
        error_type: str,
        wait_seconds: float,
        url: str,
        retry_after_header: Optional[str] = None,
    ) -> None:
        entry = {
            "event": "api_retry_wait",
            "page": page,
            "status_code": status_code,
            "error_type": error_type,
            "attempt": attempt,
            "max_attempts": self.max_attempts,
            "wait_seconds": round(wait_seconds, 3),
            "retry_after_header": retry_after_header,
            "url": url,
            "logged_at_utc": datetime.now(timezone.utc).isoformat(),
        }
        self.retry_logs.append(entry)
        print(json.dumps(entry))

    def _get_json(
        self,
        path: str,
        *,
        params: Optional[dict[str, Any]] = None,
        page_label: int = 0,
    ) -> tuple[dict[str, Any], str, str]:
        """
        Execute GET with:
        - 401 -> fail fast (no retry)
        - 429 -> honour Retry-After, then retry
        - 500 / Timeout / ConnectionError -> exponential backoff, max `max_attempts`
        Returns (body_dict, final_request_url, request_time_utc).
        """
        url = f"{self.base_url}{path}"

        for attempt in range(1, self.max_attempts + 1):
            timeout = self._current_timeout()
            request_time_utc = datetime.now(timezone.utc).isoformat()

            try:
                resp = self.session.get(url, params=params, timeout=timeout)
                self._first_request_done = True

                # 1. Success
                if resp.status_code == 200:
                    return resp.json(), resp.url, request_time_utc

                # 2. 401 Unauthorized -> fail fast, zero retries
                if resp.status_code == 401:
                    raise ApiAuthError(
                        f"HTTP 401 Unauthorized on {resp.url} (attempt {attempt}; failing fast without retry)."
                    )

                # 3. Other non-retryable 4xx -> fail fast
                if resp.status_code not in RETRYABLE_STATUS_CODES:
                    resp.raise_for_status()

                # 4. Retryable status (429, 500, 502, 503, 504)
                if attempt == self.max_attempts:
                    resp.raise_for_status()

                exp_wait = min(
                    self.max_backoff_s,
                    self.base_backoff_s * (2 ** (attempt - 1)),
                ) + random.uniform(0.0, 0.25)

                if resp.status_code == 429:
                    ra_raw = resp.headers.get("Retry-After")
                    # Add tiny 0.1s buffer so sliding window boundary cleanly expires
                    wait_s = self._parse_retry_after(ra_raw, fallback_s=exp_wait) + 0.1
                    self._record_retry(
                        page=page_label,
                        attempt=attempt,
                        status_code=429,
                        error_type="RateLimited",
                        wait_seconds=wait_s,
                        url=resp.url,
                        retry_after_header=ra_raw,
                    )
                else:
                    wait_s = exp_wait
                    self._record_retry(
                        page=page_label,
                        attempt=attempt,
                        status_code=resp.status_code,
                        error_type=f"HTTP_{resp.status_code}",
                        wait_seconds=wait_s,
                        url=resp.url,
                    )

                time.sleep(wait_s)

            except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as exc:
                self._first_request_done = True
                if attempt == self.max_attempts:
                    raise RuntimeError(
                        f"Exhausted {self.max_attempts} attempts on page={page_label} ({url}): {type(exc).__name__}"
                    ) from exc

                wait_s = min(
                    self.max_backoff_s,
                    self.base_backoff_s * (2 ** (attempt - 1)),
                ) + random.uniform(0.0, 0.25)

                self._record_retry(
                    page=page_label,
                    attempt=attempt,
                    status_code=None,
                    error_type=type(exc).__name__,
                    wait_seconds=wait_s,
                    url=url,
                )
                time.sleep(wait_s)

        raise RuntimeError(f"Unreachable retry loop exit for page={page_label}")

    def get_meta(self) -> dict[str, Any]:
        """Fetch /v1/meta (also warms cold-start container with timeout >= 60s)."""
        body, _, _ = self._get_json("/v1/meta", page_label=0)
        return body

    def iter_transactions(self) -> Iterator[PageFetchResult]:
        """
        Pull pages 1..N at fixed `self.page_size` until `nextPage` is None.
        Yields PageFetchResult(page, page_size, body, request_url, request_time_utc).
        """
        page = 1
        while True:
            body, req_url, req_time = self._get_json(
                "/v1/transactions",
                params={"page": page, "pageSize": self.page_size},
                page_label=page,
            )
            yield PageFetchResult(
                page=page,
                page_size=self.page_size,
                body=body,
                request_url=req_url,
                request_time_utc=req_time,
            )

            next_page = body.get("nextPage")
            if next_page is None:
                break
            page = int(next_page)

    def close(self) -> None:
        self.session.close()

# METADATA ********************

# META {
# META   "language": "python",
# META   "language_group": "synapse_pyspark"
# META }

# MARKDOWN ********************

# # Test 1: HTTP 401 fails fast / no retry

# CELL ********************

bad_client = ResilientPaySimClient(
    base_url=API_BASE_URL,
    api_key="invalid-api-key-test",
    page_size=PAGE_SIZE,
    first_timeout=FIRST_TIMEOUT,
    max_attempts=MAX_ATTEMPTS,
)

try:
    bad_client.get_meta()
    raise AssertionError("Expected ApiAuthError on 401, but request succeeded!")
except ApiAuthError as exc:
    assert len(bad_client.retry_logs) == 0, f"Expected 0 retries on 401, got {bad_client.retry_logs}"
    print("PASS [401 Fail-Fast]:", exc)
finally:
    bad_client.close()

# METADATA ********************

# META {
# META   "language": "python",
# META   "language_group": "synapse_pyspark"
# META }

# MARKDOWN ********************

# # Test 2: Full pull at `pageSize=500`
# Should show deterministic faults for `500` retried and `429` retry-after behavior.  
# Using `FAULT_SEED=42`, There will be deterministic `500` on pages `[13, 171, 178]` & `429` with `Retry-After` once 60 requests within 60 seconds.

# CELL ********************

api_key = notebookutils.credentials.getSecret(KEY_VAULT_URL, SECRET_NAME)
assert isinstance(api_key, str) and len(api_key.strip()) > 0
print(f"Loaded secret '{SECRET_NAME}' from Key Vault (length={len(api_key)}, redacted).")

client = ResilientPaySimClient(
    base_url=API_BASE_URL,
    api_key=api_key,
    page_size=PAGE_SIZE,
    first_timeout=FIRST_TIMEOUT,
    steady_timeout=STEADY_TIMEOUT,
    max_attempts=MAX_ATTEMPTS,
)

pages_fetched: list[PageFetchResult] = []
total_items = 0

try:
    meta = client.get_meta()
    print("Connected /v1/meta -> contentHash:", meta.get("contentHash"))

    for page_res in client.iter_transactions():
        items = page_res.body.get("data", [])
        total_items += len(items)
        pages_fetched.append(page_res)

        if page_res.page % 50 == 0 or page_res.body.get("nextPage") is None:
            print(
                f"Progress: page={page_res.page}, cumulative_items={total_items:,}, "
                f"last_url={page_res.request_url}, req_time={page_res.request_time_utc}"
            )
finally:
    client.close()

# Inspect structured retry & wait log (G1-AC06)
retries_500 = [r for r in client.retry_logs if r["status_code"] == 500]
waits_429 = [r for r in client.retry_logs if r["status_code"] == 429]

print(f"\n--- Full Pull Summary (pageSize={PAGE_SIZE}) ---")
print(f"Pages pulled      : {len(pages_fetched)}")
print(f"Total items pulled: {total_items:,}")
print(f"500 retries logged: {len(retries_500)} (pages: {[r['page'] for r in retries_500]})")
print(f"429 waits logged  : {len(waits_429)} (pages: {[r['page'] for r in waits_429]})")

# Verify per-page return contract for S1-06
sample = pages_fetched[0]
assert isinstance(sample.body, dict) and "data" in sample.body
assert f"pageSize={PAGE_SIZE}" in sample.request_url
assert sample.request_time_utc.endswith("+00:00") or sample.request_time_utc.endswith("Z")

assert len(retries_500) >= 1, "Expected at least one HTTP 500 retry in log!"
assert len(waits_429) >= 1, "Expected at least one HTTP 429 Retry-After wait in log!"
print("PASS [G1-AC06]: Confirmed 500 backoff retries and 429 Retry-After waits logged.")

# METADATA ********************

# META {
# META   "language": "python",
# META   "language_group": "synapse_pyspark"
# META }
