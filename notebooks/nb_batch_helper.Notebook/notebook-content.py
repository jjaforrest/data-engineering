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

# CELL ********************

# Cell 1 - create Schema and Ops Batch Table

from __future__ import annotations

import gzip
import hashlib
import json
import urllib.request
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from pyspark.sql import Row
from pyspark.sql.types import LongType, StringType, StructField, StructType, TimestampType

DEFAULT_BATCH_LOG_TABLE = "ops_batch_log"

VALID_BATCH_STATUSES = frozenset({
    "SUCCEEDED",
    "FAILED",
    "SKIPPED_UNCHANGED",
})

# Exact DDR-G1 column order and types
OPS_BATCH_LOG_SCHEMA = StructType([
    StructField("_batch_id", StringType(), nullable=False),
    StructField("_source_system", StringType(), nullable=False),
    StructField("started_at", TimestampType(), nullable=False),
    StructField("finished_at", TimestampType(), nullable=False),
    StructField("status", StringType(), nullable=False),
    StructField("rows_landed", LongType(), nullable=False),
    StructField("source_fingerprint", StringType(), nullable=True),
    StructField("resumed_from", StringType(), nullable=True),
    StructField("error_message", StringType(), nullable=True),
])


def ensure_batch_log_table(table_name: str = DEFAULT_BATCH_LOG_TABLE) -> None:
    """Create a batch log Delta table with the exact DDR-G1 columns if missing."""
    spark.sql(f"""
        CREATE TABLE IF NOT EXISTS {table_name} (
            _batch_id STRING NOT NULL,
            _source_system STRING NOT NULL,
            started_at TIMESTAMP NOT NULL,
            finished_at TIMESTAMP NOT NULL,
            status STRING NOT NULL,
            rows_landed BIGINT NOT NULL,
            source_fingerprint STRING,
            resumed_from STRING,
            error_message STRING
        )
        USING DELTA
    """)

    actual_cols = [f.name for f in spark.table(table_name).schema.fields]
    expected_cols = [f.name for f in OPS_BATCH_LOG_SCHEMA.fields]
    if actual_cols != expected_cols:
        raise RuntimeError(
            f"{table_name} schema mismatch. Expected {expected_cols}, got {actual_cols}"
        )


# Ensure production ops_batch_log exists immediately upon %run
ensure_batch_log_table(DEFAULT_BATCH_LOG_TABLE)

# METADATA ********************

# META {
# META   "language": "python",
# META   "language_group": "synapse_pyspark"
# META }

# CELL ********************

# Create SHA-256 for File & Get API fingerprint for API from /v1/meta

def compute_file_fingerprint(lakehouse_rel_path: str, chunk_size: int = 1 << 20) -> str:
    """
    Compute SHA-256 hex digest of a landing file via the default Lakehouse mount
    (/lakehouse/default/Files/...), matching setup/prepare_sources.py.
    """
    clean_rel = lakehouse_rel_path.lstrip("/")
    if clean_rel.startswith("Files/"):
        clean_rel = clean_rel[len("Files/"):]

    mount_path = Path("/lakehouse/default/Files") / clean_rel
    if not mount_path.is_file():
        raise FileNotFoundError(f"Landing file not found on Lakehouse mount: {mount_path}")

    h = hashlib.sha256()
    with mount_path.open("rb") as f:
        for chunk in iter(lambda: f.read(chunk_size), b""):
            h.update(chunk)
    return h.hexdigest()


def fetch_api_content_hash(
    api_base_url: str,
    api_key: str,
    timeout: int = 90,
) -> str:
    """
    Fetch contentHash from GET /v1/meta for PAYMENT_API fingerprinting.
    Uses timeout >= 60s to absorb Container App cold starts.
    """
    meta_url = f"{api_base_url.rstrip('/')}/v1/meta"
    req = urllib.request.Request(
        meta_url,
        headers={
            "X-API-Key": api_key,
            "Accept": "application/json",
            "Accept-Encoding": "gzip",
        },
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        if resp.headers.get("Content-Encoding", "").lower() == "gzip":
            raw = gzip.decompress(raw)
        payload = json.loads(raw.decode("utf-8"))

    content_hash = payload.get("contentHash")
    if not content_hash or not isinstance(content_hash, str):
        raise ValueError(f"GET /v1/meta response missing valid 'contentHash': {payload}")
    return content_hash


def get_last_succeeded_fingerprint(
    source_system: str,
    log_table: str = DEFAULT_BATCH_LOG_TABLE,
) -> Optional[str]:
    """Return the source_fingerprint from the latest SUCCEEDED batch, or None."""
    rows = spark.sql(f"""
        SELECT source_fingerprint
        FROM {log_table}
        WHERE _source_system = '{source_system}'
          AND status = 'SUCCEEDED'
        ORDER BY finished_at DESC
        LIMIT 1
    """).collect()

    return rows[0]["source_fingerprint"] if rows else None


def is_unchanged_since_last_success(
    source_system: str,
    current_fingerprint: str,
    log_table: str = DEFAULT_BATCH_LOG_TABLE,
) -> bool:
    """True when `current_fingerprint` matches the most recent SUCCEEDED batch."""
    last_fp = get_last_succeeded_fingerprint(source_system, log_table=log_table)
    return last_fp is not None and last_fp == current_fingerprint

# METADATA ********************

# META {
# META   "language": "python",
# META   "language_group": "synapse_pyspark"
# META }

# CELL ********************

# BatchRun Context Manager

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional
from pyspark.sql import Row

def _utc_now() -> datetime:
    """Return naive UTC datetime compatible with Spark TimestampType."""
    return datetime.now(timezone.utc).replace(tzinfo=None)

def _utc_now() -> datetime:
    """Return naive UTC datetime compatible with Spark TimestampType."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _generate_batch_id(source_system: str, started_at: datetime) -> str:
    """Generate a sortable, collision-free batch identifier."""
    ts_part = started_at.strftime("%Y%m%dT%H%M%SZ")
    short_uuid = uuid.uuid4().hex[:8]
    return f"{source_system.lower()}_{ts_part}_{short_uuid}"


@dataclass
class BatchRun:
    """
    Opens, tracks, and closes an ingestion batch, writing exactly one log row
    when the batch finishes (SUCCEEDED, FAILED, or SKIPPED_UNCHANGED).
    """
    source_system: str
    resumed_from: Optional[str] = None
    log_table: str = DEFAULT_BATCH_LOG_TABLE
    _batch_id: str = field(init=False)
    started_at: datetime = field(init=False)
    rows_landed: int = field(default=0)
    source_fingerprint: Optional[str] = field(default=None)
    _closed: bool = field(default=False, init=False, repr=False)

    # Add @property so batch._batch_id & batch.batch_id can be used interchangeably
    @property
    def batch_id(self) -> str:
        return self._batch_id

    def __post_init__(self) -> None:
        ensure_batch_log_table(self.log_table)
        self.started_at = _utc_now()
        self._batch_id = _generate_batch_id(self.source_system, self.started_at)

    def _write_log_row(
        self,
        status: str,
        rows_landed: Optional[int] = None,
        source_fingerprint: Optional[str] = None,
        error_message: Optional[str] = None,
    ) -> dict:
        if self._closed:
            raise RuntimeError(f"Batch {self._batch_id} has already been closed.")
        if status not in VALID_BATCH_STATUSES:
            raise ValueError(
                f"Invalid batch status {status!r}. Must be one of {sorted(VALID_BATCH_STATUSES)}."
            )

        final_rows = self.rows_landed if rows_landed is None else int(rows_landed)
        final_fp = self.source_fingerprint if source_fingerprint is None else source_fingerprint
        finished_at = _utc_now()

        record = Row(
            _batch_id=self._batch_id,
            _source_system=self.source_system,
            started_at=self.started_at,
            finished_at=finished_at,
            status=status,
            rows_landed=final_rows,
            source_fingerprint=final_fp,
            resumed_from=self.resumed_from,
            error_message=error_message,
        )

        df_log = spark.createDataFrame([record], schema=OPS_BATCH_LOG_SCHEMA)
        df_log.write.format("delta").mode("append").saveAsTable(self.log_table)
        self._closed = True

        print(
            f"[{self.log_table}] [{self.source_system}] batch={self._batch_id} "
            f"status={status} rows_landed={final_rows} fingerprint={final_fp}"
        )
        return record.asDict()

    def succeed(
        self,
        rows_landed: int,
        source_fingerprint: Optional[str] = None,
    ) -> dict:
        return self._write_log_row(
            status="SUCCEEDED",
            rows_landed=rows_landed,
            source_fingerprint=source_fingerprint,
            error_message=None,
        )

    def skip_unchanged(self, source_fingerprint: Optional[str] = None) -> dict:
        return self._write_log_row(
            status="SKIPPED_UNCHANGED",
            rows_landed=0,
            source_fingerprint=source_fingerprint,
            error_message=None,
        )

    def fail(
        self,
        error: Exception | str,
        rows_landed: int = 0,
        source_fingerprint: Optional[str] = None,
    ) -> dict:
        msg = str(error) if not isinstance(error, Exception) else f"{type(error).__name__}: {error}"
        return self._write_log_row(
            status="FAILED",
            rows_landed=rows_landed,
            source_fingerprint=source_fingerprint,
            error_message=msg[:4000],
        )

    def __enter__(self) -> "BatchRun":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> bool:
        if exc_type is not None and not self._closed:
            self.fail(exc_val, rows_landed=0)
        return False

# METADATA ********************

# META {
# META   "language": "python",
# META   "language_group": "synapse_pyspark"
# META }
