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
SOURCE_SYSTEM = "PAYMENT_API"
TARGET_TABLE = "bronze_api_transactions"
STAGING_ROOT = "/lakehouse/default/Files/staging/api"

PAGE_SIZE = 500    
EXPECTED_ROWS = 100_120
FIRST_TIMEOUT = (10.0, 90.0)
STEADY_TIMEOUT = (10.0, 30.0)
MAX_ATTEMPTS = 5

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

# # Staging and Bronze ingestion

# CELL ********************

from pathlib import Path
from pyspark.sql import Row, functions as F
from pyspark.sql.types import IntegerType, StringType, StructField, StructType, TimestampType

BRONZE_API_SCHEMA = StructType([
    StructField("_raw_payload", StringType(), nullable=False),
    StructField("_page", IntegerType(), nullable=False),
    StructField("_page_index", IntegerType(), nullable=False),
    StructField("_request_ts", TimestampType(), nullable=False),
    StructField("_batch_id", StringType(), nullable=False),
    StructField("_ingested_at", TimestampType(), nullable=False),
    StructField("_source_system", StringType(), nullable=False),
    StructField("_source_request", StringType(), nullable=False),
])


def serialise_record(record: dict[str, Any]) -> str:
    """Deterministic compact JSON serialisation preserving source key order."""
    return json.dumps(record, separators=(",", ":"), ensure_ascii=False)


def _parse_utc_naive(iso_ts: str) -> datetime:
    """Parse ISO-8601 UTC timestamp string into naive UTC datetime for Spark TimestampType."""
    return (
        datetime.fromisoformat(iso_ts.replace("Z", "+00:00"))
        .astimezone(timezone.utc)
        .replace(tzinfo=None)
    )


def ingest_payment_api_batch(
    api_key_override: Optional[str] = None,
    force_skip_check: bool = True,
) -> tuple[str, list[dict[str, Any]]]:
    """
    Pulls all pages from /v1/transactions, stages each page_<n>.json as it arrives,
    and after the final page explodes and appends all records atomically to Bronze.
    """
    api_key = (
        api_key_override
        if api_key_override is not None
        else notebookutils.credentials.getSecret(KEY_VAULT_URL, SECRET_NAME)
    )
    assert isinstance(api_key, str) and len(api_key.strip()) > 0, "API key is empty!"

    client = ResilientPaySimClient(
        base_url=API_BASE_URL,
        api_key=api_key,
        page_size=PAGE_SIZE,
        first_timeout=FIRST_TIMEOUT,
        steady_timeout=STEADY_TIMEOUT,
        max_attempts=MAX_ATTEMPTS,
    )

    try:
        with BatchRun(SOURCE_SYSTEM) as batch:
            batch_id = batch._batch_id
            batch_staging_dir = Path(STAGING_ROOT) / batch_id
            batch_staging_dir.mkdir(parents=True, exist_ok=True)

            # 1. Fetch /v1/meta (fails fast on 401; warms cold start with timeout >= 60s)
            meta = client.get_meta()
            content_hash = meta.get("contentHash")
            base_total_records = int(meta.get("totalRecords", 100_000))
            if not content_hash:
                raise RuntimeError(f"/v1/meta missing contentHash: {meta}")
            batch.source_fingerprint = content_hash

            if not force_skip_check and is_unchanged_since_last_success(SOURCE_SYSTEM, content_hash):
                batch.skip_unchanged(source_fingerprint=content_hash)
                print(f"Batch {batch_id} SKIPPED_UNCHANGED (contentHash={content_hash}).")
                return batch_id, client.retry_logs

            # 2. Stage each page body to Files/staging/api/<_batch_id>/page_<n>.json as it arrives
            request_meta_by_page: dict[int, dict[str, str]] = {}
            last_page_num = 0

            for page_res in client.iter_transactions():
                page_num = int(page_res.page)
                page_file = batch_staging_dir / f"page_{page_num}.json"

                with open(page_file, mode="w", encoding="utf-8") as f:
                    json.dump(page_res.body, f, separators=(",", ":"), ensure_ascii=False)

                request_meta_by_page[page_num] = {
                    "request_url": page_res.request_url,
                    "request_ts": page_res.request_time_utc,
                }
                last_page_num = page_num

                if page_num % 50 == 0 or page_res.body.get("nextPage") is None:
                    print(f"Staged page_{page_num}.json -> {page_file}")

            # 3. Verify contiguous pages 1..last_page_num exist on disk before exploding
            expected_pages = list(range(1, last_page_num + 1))
            missing_pages = [
                p for p in expected_pages if not (batch_staging_dir / f"page_{p}.json").is_file()
            ]
            if missing_pages or set(request_meta_by_page.keys()) != set(expected_pages):
                raise RuntimeError(f"Incomplete staged pages! Missing: {missing_pages}")

            # 4. Explode all staged pages into one row per record in `data` (repeats included)
            ingested_at = batch.started_at
            bronze_rows: list[Row] = []

            for page_num in expected_pages:
                page_file = batch_staging_dir / f"page_{page_num}.json"
                with open(page_file, mode="r", encoding="utf-8") as f:
                    page_payload = json.load(f)

                records = page_payload.get("data", [])
                req_info = request_meta_by_page[page_num]
                req_ts = _parse_utc_naive(req_info["request_ts"])
                req_url = req_info["request_url"]

                for idx, record in enumerate(records):
                    bronze_rows.append(
                        Row(
                            _raw_payload=serialise_record(record),
                            _page=page_num,
                            _page_index=idx,
                            _request_ts=req_ts,
                            _batch_id=batch_id,
                            _ingested_at=ingested_at,
                            _source_system=SOURCE_SYSTEM,
                            _source_request=req_url,
                        )
                    )

            staged_record_count = len(bronze_rows)

            # 5. Single atomic append to bronze_api_transactions
            df_bronze = spark.createDataFrame(bronze_rows, schema=BRONZE_API_SCHEMA)
            df_bronze.write.format("delta").mode("append").saveAsTable(TARGET_TABLE)

            # 6. Verify landed count matches staged records (100,000 base + injected repeats)
            landed_count = (
                spark.table(TARGET_TABLE)
                .filter(F.col("_batch_id") == batch_id)
                .count()
            )
            if landed_count != staged_record_count:
                raise RuntimeError(
                    f"Expected {staged_record_count:,} staged records for batch {batch_id}, landed {landed_count:,}"
                )
            if landed_count <= base_total_records:
                raise RuntimeError(
                    f"Expected > {base_total_records:,} rows (base + repeats), landed {landed_count:,}"
                )

            batch.succeed(rows_landed=landed_count, source_fingerprint=content_hash)
            print(
                f"Batch {batch_id} SUCCEEDED: staged {last_page_num} pages, "
                f"landed {landed_count:,} rows ({base_total_records:,} base + {landed_count - base_total_records:,} repeats; "
                f"contentHash={content_hash})."
            )
            return batch_id, client.retry_logs
    finally:
        client.close()

# METADATA ********************

# META {
# META   "language": "python",
# META   "language_group": "synapse_pyspark"
# META }

# MARKDOWN ********************

# # Test 1: Wrong API key & Mid-pull Failure

# CELL ********************

from pathlib import Path

bronze_exists_before = spark.catalog.tableExists(TARGET_TABLE)
rows_before = spark.table(TARGET_TABLE).count() if bronze_exists_before else 0

try:
    ingest_payment_api_batch(api_key_override="invalid-test-key-401")
    raise AssertionError("Expected forced failure on wrong API key, but batch succeeded!")
except Exception as exc:
    print("Forced failure caught as expected:", type(exc).__name__, "->", exc)

# 1. Verify ops_batch_log recorded FAILED with error_message
df_failed_log = spark.sql("""
    SELECT _batch_id, _source_system, status, rows_landed, source_fingerprint, error_message
    FROM ops_batch_log
    WHERE _source_system = 'PAYMENT_API'
    ORDER BY finished_at DESC
    LIMIT 1
""")
df_failed_log.show(truncate=False)

failed_row = df_failed_log.collect()[0]
assert failed_row["status"] == "FAILED", f"Expected FAILED, got {failed_row['status']}"
assert failed_row["rows_landed"] == 0
assert failed_row["error_message"] is not None and len(failed_row["error_message"]) > 0

# 2. Verify staging directory for the failed batch was kept
failed_batch_id = failed_row["_batch_id"]
failed_stage_dir = Path(STAGING_ROOT) / failed_batch_id
assert failed_stage_dir.exists(), f"Expected staging dir {failed_stage_dir} to be kept!"

# 3. Verify Bronze table remained completely unchanged
rows_after = spark.table(TARGET_TABLE).count() if spark.catalog.tableExists(TARGET_TABLE) else 0
assert rows_after == rows_before, f"Bronze changed on failed run: {rows_before} -> {rows_after}"
print(f"PASS [G1-AC05]: Batch {failed_batch_id} logged FAILED, staging dir kept, Bronze unchanged ({rows_after} rows).")

# METADATA ********************

# META {
# META   "language": "python",
# META   "language_group": "synapse_pyspark"
# META }

# MARKDOWN ********************

# # Test 2: Full production pull & G1-AC02 verification

# CELL ********************

from pathlib import Path
from pyspark.sql import functions as F

succeeded_batch_id, retry_logs = ingest_payment_api_batch(force_skip_check=True)

# 1. Verify ops_batch_log row SUCCEEDED with contentHash and 100,000 + repeats
df_ok_log = spark.sql(f"""
    SELECT _batch_id, _source_system, status, rows_landed, source_fingerprint, error_message
    FROM ops_batch_log
    WHERE _batch_id = '{succeeded_batch_id}'
""")
df_ok_log.show(truncate=False)

ok_row = df_ok_log.collect()[0]
expected_total_rows = ok_row["rows_landed"]
assert ok_row["status"] == "SUCCEEDED"
assert expected_total_rows == 123_880, f"Expected 123,880 rows, got {expected_total_rows}"
assert ok_row["source_fingerprint"] is not None and len(ok_row["source_fingerprint"]) > 0

# 2. Verify all pages 1..last are staged on disk AND present in Bronze
stage_dir = Path(STAGING_ROOT) / succeeded_batch_id
staged_files = sorted(p.name for p in stage_dir.glob("page_*.json"))
num_pages = len(staged_files)
assert num_pages >= 200, f"Expected >= 200 staged files, found {num_pages}"
assert "page_1.json" in staged_files and f"page_{num_pages}.json" in staged_files

df_batch = spark.table(TARGET_TABLE).filter(F.col("_batch_id") == succeeded_batch_id)
assert df_batch.count() == expected_total_rows

distinct_pages = [r["_page"] for r in df_batch.select("_page").distinct().orderBy("_page").collect()]
assert distinct_pages == list(range(1, num_pages + 1)), "Missing page numbers in Bronze!"

# 3. Verify exact Bronze schema & sample rows
expected_cols = [
    "_raw_payload", "_page", "_page_index", "_request_ts",
    "_batch_id", "_ingested_at", "_source_system", "_source_request"
]
assert df_batch.columns == expected_cols, f"Column mismatch: {df_batch.columns}"
assert df_batch.filter(F.col("_source_system") != "PAYMENT_API").count() == 0

df_batch.orderBy("_page", "_page_index").show(5, truncate=80)
print(
    f"PASS [G1-AC02]: Verified {expected_total_rows:,} rows (100,000 base + {expected_total_rows - 100_000:,} repeats) "
    f"across pages 1..{num_pages} for batch {succeeded_batch_id}."
)

# METADATA ********************

# META {
# META   "language": "python",
# META   "language_group": "synapse_pyspark"
# META }
