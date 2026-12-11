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

# # Cell 1: Imports, `ops_dq_results` table creation, & GX version guardrail

# CELL ********************

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import great_expectations as gx
from pyspark.sql import Row, functions as F
from pyspark.sql.types import (
    BooleanType,
    LongType,
    StringType,
    StructField,
    StructType,
    TimestampType,
)

# Verify pinned GX version from env-gx-core (1.25.0)
print(f"Great Expectations version: {gx.__version__}")
assert gx.__version__ == "1.25.0", f"Expected pinned GX 1.25.0, got {gx.__version__}"

OPS_DQ_RESULTS_TABLE = "ops_dq_results"

# Exact DDR-00 column order and types
OPS_DQ_RESULTS_SCHEMA = StructType([
    StructField("run_id", StringType(), nullable=False),
    StructField("gate", StringType(), nullable=False),
    StructField("table_name", StringType(), nullable=False),
    StructField("rule_id", StringType(), nullable=False),
    StructField("severity", StringType(), nullable=False),
    StructField("evaluated_rows", LongType(), nullable=False),
    StructField("failed_rows", LongType(), nullable=False),
    StructField("passed", BooleanType(), nullable=False),
    StructField("run_ts", TimestampType(), nullable=False),
])


def ensure_ops_dq_results() -> None:
    """Create ops_dq_results with the exact DDR-00 columns if it does not exist."""
    spark.sql(f"""
        CREATE TABLE IF NOT EXISTS {OPS_DQ_RESULTS_TABLE} (
            run_id STRING NOT NULL,
            gate STRING NOT NULL,
            table_name STRING NOT NULL,
            rule_id STRING NOT NULL,
            severity STRING NOT NULL,
            evaluated_rows BIGINT NOT NULL,
            failed_rows BIGINT NOT NULL,
            passed BOOLEAN NOT NULL,
            run_ts TIMESTAMP NOT NULL
        )
        USING DELTA
    """)

    actual_cols = [f.name for f in spark.table(OPS_DQ_RESULTS_TABLE).schema.fields]
    expected_cols = [f.name for f in OPS_DQ_RESULTS_SCHEMA.fields]
    if actual_cols != expected_cols:
        raise RuntimeError(
            f"{OPS_DQ_RESULTS_TABLE} schema mismatch. Expected {expected_cols}, got {actual_cols}"
        )


ensure_ops_dq_results()

# METADATA ********************

# META {
# META   "language": "python",
# META   "language_group": "synapse_pyspark"
# META }

# MARKDOWN ********************

# # Cell 2: Independent source row counters (File lines & staged API pages)
# These functions count source rows strictly from the landing files and staged API JSON pages--never from the Bronze tables.

# CELL ********************

def count_csv_data_rows(mount_csv_path: str) -> int:
    """
    Count data lines in a landing CSV file independently of Spark/Bronze
    by counting newline-delimited lines and subtracting 1 for the header.
    """
    path = Path(mount_csv_path)
    if not path.is_file():
        raise FileNotFoundError(f"Landing CSV not found at {mount_csv_path}")

    line_count = 0
    with open(path, mode="rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            line_count += chunk.count(b"\n")

    if line_count <= 1:
        raise ValueError(f"CSV file {mount_csv_path} has no data rows (lines={line_count})")

    return line_count - 1


def count_staged_api_records(staging_batch_dir: str) -> int:
    """
    Count total records across all staged page_<n>.json files for an API batch
    (repeats included), independently of Bronze.
    """
    stage_path = Path(staging_batch_dir)
    if not stage_path.is_dir():
        raise FileNotFoundError(f"API staging directory not found: {staging_batch_dir}")

    page_files = sorted(
        stage_path.glob("page_*.json"),
        key=lambda p: int(p.stem.split("_")[1]),
    )
    if not page_files:
        raise FileNotFoundError(f"No page_*.json files found in {staging_batch_dir}")

    expected_names = [f"page_{i}.json" for i in range(1, len(page_files) + 1)]
    actual_names = [p.name for p in page_files]
    if actual_names != expected_names:
        raise RuntimeError(f"Non-contiguous staged API pages in {staging_batch_dir}: {actual_names[:5]}...")

    total_records = 0
    for pf in page_files:
        with open(pf, mode="r", encoding="utf-8") as f:
            payload = json.load(f)
        total_records += len(payload.get("data", []))

    return total_records


def get_latest_succeeded_batch_id(source_system: str) -> str:
    """Look up the most recent SUCCEEDED _batch_id for a source system from ops_batch_log."""
    rows = spark.sql(f"""
        SELECT _batch_id
        FROM ops_batch_log
        WHERE _source_system = '{source_system}'
          AND status = 'SUCCEEDED'
        ORDER BY finished_at DESC
        LIMIT 1
    """).collect()
    if not rows:
        raise RuntimeError(f"No SUCCEEDED batch found in ops_batch_log for {source_system}")
    return rows[0]["_batch_id"]

# METADATA ********************

# META {
# META   "language": "python",
# META   "language_group": "synapse_pyspark"
# META }

# MARKDOWN ********************

# # Cell 3: GX table-level reconciliation runner
# This cell builds the one-row Spark metrics DataFrame (`bronze_rows`, `source_rows`, `row_diff`), validates it with GX, and raises `RuntimeError` if the check fails.

# CELL ********************

METRICS_SCHEMA = StructType([
    StructField("table_name", StringType(), nullable=False),
    StructField("batch_id", StringType(), nullable=False),
    StructField("bronze_rows", LongType(), nullable=False),
    StructField("source_rows", LongType(), nullable=False),
    StructField("row_diff", LongType(), nullable=False),
])


def run_bronze_rowcount_gx_check(
    table_name: str,
    batch_id: str,
    source_rows: int,
    rule_id: str = "DDR-G1-R6_BRONZE_ROWCOUNT_EQ_SOURCE",
    run_id: Optional[str] = None,
) -> dict:
    """
    Asserts via Great Expectations that Bronze batch rows == independent source rows.
    Writes one result row to ops_dq_results (gate='G1', severity='Suite').
    Raises RuntimeError if the GX validation fails.
    """
    ensure_ops_dq_results()

    effective_run_id = run_id or f"dq_g1_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}_{uuid.uuid4().hex[:8]}"
    run_ts = datetime.now(timezone.utc).replace(tzinfo=None)

    # 1. Count rows in the target Bronze batch
    bronze_rows = (
        spark.table(table_name)
        .filter(F.col("_batch_id") == batch_id)
        .count()
    )
    row_diff = int(bronze_rows) - int(source_rows)

    # 2. Build the one-row metrics DataFrame as required by DDR-00 Table-level rules
    df_metrics = spark.createDataFrame(
        [
            Row(
                table_name=table_name,
                batch_id=batch_id,
                bronze_rows=int(bronze_rows),
                source_rows=int(source_rows),
                row_diff=row_diff,
            )
        ],
        schema=METRICS_SCHEMA,
    )

    # 3. Validate with GX Core 1.25.0 using an ephemeral Spark DataFrame context
    context = gx.get_context(mode="ephemeral")
    ds_name = f"spark_ds_{uuid.uuid4().hex[:8]}"
    datasource = context.data_sources.add_spark(name=ds_name)
    asset = datasource.add_dataframe_asset(name=f"{table_name}_metrics")
    batch_def = asset.add_batch_definition_whole_dataframe("whole_metrics_df")
    gx_batch = batch_def.get_batch(batch_parameters={"dataframe": df_metrics})

    suite = context.suites.add(
        gx.ExpectationSuite(name=f"suite_g1_{table_name}_{uuid.uuid4().hex[:8]}")
    )
    suite.add_expectation(
        gx.expectations.ExpectColumnValuesToBeBetween(
            column="row_diff",
            min_value=0,
            max_value=0,
        )
    )

    validation_def = context.validation_definitions.add(
        gx.ValidationDefinition(
            name=f"val_g1_{table_name}_{uuid.uuid4().hex[:8]}",
            data=batch_def,
            suite=suite,
        )
    )
    validation_result = validation_def.run(batch_parameters={"dataframe": df_metrics})
    passed = bool(validation_result.success)

    # 4. Record metrics per DDR-00 (evaluated_rows = source_rows, failed_rows = abs(row_diff))
    evaluated_rows = int(source_rows)
    failed_rows = 0 if passed else abs(row_diff)

    result_row = Row(
        run_id=effective_run_id,
        gate="G1",
        table_name=table_name,
        rule_id=rule_id,
        severity="Suite",
        evaluated_rows=evaluated_rows,
        failed_rows=failed_rows,
        passed=passed,
        run_ts=run_ts,
    )

    # Write the single result row to ops_dq_results BEFORE raising on failure
    spark.createDataFrame([result_row], schema=OPS_DQ_RESULTS_SCHEMA) \
        .write.format("delta").mode("append").saveAsTable(OPS_DQ_RESULTS_TABLE)

    print(
        f"[GX G1] table={table_name} batch={batch_id} "
        f"bronze={bronze_rows:,} source={source_rows:,} diff={row_diff:+,} -> passed={passed}"
    )

    if not passed:
        raise RuntimeError(
            f"GX Gate G1 check FAILED for {table_name} (batch={batch_id}): "
            f"bronze_rows={bronze_rows:,}, source_rows={source_rows:,}, diff={row_diff:+,}"
        )

    return result_row.asDict()

# METADATA ********************

# META {
# META   "language": "python",
# META   "language_group": "synapse_pyspark"
# META }

# MARKDOWN ********************

# # Cell 4: Test a failing GX check logs `passed = False` and fails the run
# This test satisfies "make a failed check fail the run (test once)", and then deletes the synthetic test row from `ops_dq_results` so only real suite runs remain.

# CELL ********************

core_batch_id = get_latest_succeeded_batch_id("CORE_BANKING")
actual_core_source_rows = count_csv_data_rows("/lakehouse/default/Files/landing/core_banking/paysim_core.csv")

test_fail_run_id = f"dq_g1_fail_test_{uuid.uuid4().hex[:8]}"

try:
    # Pass an intentionally wrong source_rows (+100) to force a GX row_diff != 0 failure
    run_bronze_rowcount_gx_check(
        table_name="bronze_core_transactions",
        batch_id=core_batch_id,
        source_rows=actual_core_source_rows + 100,
        run_id=test_fail_run_id,
    )
    raise AssertionError("Expected run_bronze_rowcount_gx_check to fail on mismatched row count!")
except RuntimeError as exc:
    print("Failing GX check failed the run as expected ->", exc)

# Verify the failed row was written to ops_dq_results with gate='G1', severity='Suite', passed=False
df_fail_check = spark.sql(f"""
    SELECT *
    FROM ops_dq_results
    WHERE run_id = '{test_fail_run_id}'
""")
df_fail_check.show(truncate=False)

fail_rec = df_fail_check.collect()[0]
assert fail_rec["gate"] == "G1"
assert fail_rec["severity"] == "Suite"
assert fail_rec["passed"] is False
assert fail_rec["failed_rows"] == 100

# Clean up the synthetic failure-test row from ops_dq_results
spark.sql(f"DELETE FROM ops_dq_results WHERE run_id = '{test_fail_run_id}'")
print("PASS: Verified failed GX check logs passed=False and aborts run; synthetic test row cleaned up.")

# METADATA ********************

# META {
# META   "language": "python",
# META   "language_group": "synapse_pyspark"
# META }

# MARKDOWN ********************

# # Cell 5: Run the G1 GX check across all three Bronze sources
# This test executes the GX check for bronze sources, writing one `SUCCEEDED (passed = True)` row per source into `ops_dq_results`.

# CELL ********************

g1_suite_run_id = f"dq_g1_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}_{uuid.uuid4().hex[:8]}"

# 1. Core Banking (6,352,620 rows)
core_batch_id = get_latest_succeeded_batch_id("CORE_BANKING")
core_source_rows = count_csv_data_rows("/lakehouse/default/Files/landing/core_banking/paysim_core.csv")
run_bronze_rowcount_gx_check(
    table_name="bronze_core_transactions",
    batch_id=core_batch_id,
    source_rows=core_source_rows,
    run_id=g1_suite_run_id,
)

# 2. HMDA (81,435 rows)
hmda_batch_id = get_latest_succeeded_batch_id("HMDA")
hmda_source_rows = count_csv_data_rows("/lakehouse/default/Files/landing/hmda/hmda_2023.csv")
run_bronze_rowcount_gx_check(
    table_name="bronze_mortgage_applications",
    batch_id=hmda_batch_id,
    source_rows=hmda_source_rows,
    run_id=g1_suite_run_id,
)

# 3. Payment API (123,880 rows across staged page_1.json .. page_200.json)
api_batch_id = get_latest_succeeded_batch_id("PAYMENT_API")
api_source_rows = count_staged_api_records(f"/lakehouse/default/Files/staging/api/{api_batch_id}")
run_bronze_rowcount_gx_check(
    table_name="bronze_api_transactions",
    batch_id=api_batch_id,
    source_rows=api_source_rows,
    run_id=g1_suite_run_id,
)

# Verify all 3 result rows in ops_dq_results (G1-AC07)
df_results = spark.sql(f"""
    SELECT run_id, gate, table_name, rule_id, severity, evaluated_rows, failed_rows, passed, run_ts
    FROM ops_dq_results
    WHERE run_id = '{g1_suite_run_id}'
    ORDER BY table_name
""")
df_results.show(truncate=False)

rows = df_results.collect()
assert len(rows) == 3, f"Expected 3 rows in ops_dq_results, found {len(rows)}"
assert all(r["gate"] == "G1" and r["severity"] == "Suite" and r["passed"] is True and r["failed_rows"] == 0 for r in rows)
print(f"PASS [G1-AC07]: All 3 Bronze sources verified with GX 1.25.0 in ops_dq_results (run_id={g1_suite_run_id}).")

# METADATA ********************

# META {
# META   "language": "python",
# META   "language_group": "synapse_pyspark"
# META }
