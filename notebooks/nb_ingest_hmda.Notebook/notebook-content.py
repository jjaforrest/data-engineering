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

# # Cell #1: load shared batch helper notebook

# CELL ********************

%run ./nb_batch_helper

# METADATA ********************

# META {
# META   "language": "python",
# META   "language_group": "synapse_pyspark"
# META }

# CELL ********************

# parameter cell
force_skip_check = True

# METADATA ********************

# META {
# META   "language": "python",
# META   "language_group": "synapse_pyspark"
# META }

# CELL ********************

# config & all-STRING schema discovery

from pyspark.sql import functions as F
from pyspark.sql.types import StructType, StructField, StringType

SOURCE_SYSTEM = "HMDA"
LANDING_PATH = "Files/landing/hmda/hmda_2023.csv"
TARGET_TABLE = "bronze_mortgage_applications"
EXPECTED_ROWS = 81_435
EXPECTED_SHA256 = "408b509e6f90c1a82686b780477b52482cfca9410b62afb2dacd74ecb1fa27d4"

# Discover exact column names from line 1 without type inference
header_row = (
    spark.read
    .option("header", "false")
    .csv(LANDING_PATH)
    .limit(1)
    .collect()[0]
)
file_columns = [header_row[i] for i in range(len(header_row))]

assert file_columns[0] == "hmda_row_num", f"Expected leading 'hmda_row_num', got {file_columns[0]}"
assert len(set(file_columns)) == len(file_columns), "Duplicate column names detected in header!"

explicit_string_schema = StructType([
    StructField(col_name, StringType(), nullable=True)
    for col_name in file_columns
])

print(f"Discovered {len(file_columns)} columns from {LANDING_PATH}.")
print("First 5:", file_columns[:5])
print("Last 5 :", file_columns[-5:])

# METADATA ********************

# META {
# META   "language": "python",
# META   "language_group": "synapse_pyspark"
# META }

# CELL ********************

# atomic ingestion (bronze) & batch logging

with BatchRun(SOURCE_SYSTEM) as batch:
    fp = compute_file_fingerprint(LANDING_PATH)
    batch.source_fingerprint = fp

    if fp != EXPECTED_SHA256:
        raise ValueError(
            f"SHA-256 mismatch for {LANDING_PATH}: expected {EXPECTED_SHA256}, got {fp}"
        )

    if not force_skip_check and is_unchanged_since_last_success(SOURCE_SYSTEM, fp):
        batch.skip_unchanged(source_fingerprint=fp)
        print(f"Source unchanged (SHA-256={fp}); logged SKIPPED_UNCHANGED.")
    else:
        # 1. Read raw CSV with header=true and explicit all-STRING schema (no trimming/casting)
        df_raw = (
            spark.read
            .option("header", "true")
            .option("mode", "FAILFAST")
            .schema(explicit_string_schema)
            .csv(LANDING_PATH)
        )

        # 2. Restore unquoted empty fields from null back to "" (DDR-G1 rule 1)
        df_clean_bronze = df_raw.na.fill("", subset=file_columns)

        # 3. Attach Bronze lineage metadata
        df_bronze = (
            df_clean_bronze
            .withColumn("_batch_id", F.lit(batch._batch_id))
            .withColumn("_ingested_at", F.lit(batch.started_at))
            .withColumn("_source_system", F.lit(SOURCE_SYSTEM))
            .withColumn("_source_file", F.lit(LANDING_PATH))
        )

        # Verify all file columns remain StringType
        for col_name in file_columns:
            assert isinstance(df_bronze.schema[col_name].dataType, StringType), f"{col_name} is not STRING"

        # 4. Single atomic append to bronze_mortgage_applications
        df_bronze.write.format("delta").mode("append").saveAsTable(TARGET_TABLE)

        # 5. Verify landed row count = 81,435 before logging SUCCEEDED
        landed_count = (
            spark.table(TARGET_TABLE)
            .filter(F.col("_batch_id") == batch._batch_id)
            .count()
        )
        if landed_count != EXPECTED_ROWS:
            raise RuntimeError(
                f"Expected {EXPECTED_ROWS:,} rows for batch {batch._batch_id}, found {landed_count:,}"
            )

        batch.succeed(rows_landed=landed_count, source_fingerprint=fp)
        print(f"Batch {batch._batch_id} SUCCEEDED: landed {landed_count:,} rows (SHA-256={fp}).")

# METADATA ********************

# META {
# META   "language": "python",
# META   "language_group": "synapse_pyspark"
# META }

# CELL ********************

# 10-row spot check & verification

import csv

# 1. Verify ops_batch_log entry
spark.sql("""
    SELECT _batch_id, _source_system, status, rows_landed, source_fingerprint, error_message
    FROM ops_batch_log
    WHERE _source_system = 'HMDA'
    ORDER BY finished_at DESC
    LIMIT 1
""").show(truncate=False)

# 2. Verify zero SQL NULLs exist across all file columns in Bronze (DDR-G1 rule 1)
null_exprs = [F.sum(F.col(c).isNull().cast("int")).alias(c) for c in file_columns]
null_counts = spark.table(TARGET_TABLE).agg(*null_exprs).collect()[0].asDict()
cols_with_nulls = {k: v for k, v in null_counts.items() if v > 0}
assert not cols_with_nulls, f"Found unexpected NULLs in Bronze columns: {cols_with_nulls}"
print(f"Verified 0 NULL values across all {len(file_columns)} file columns.")

# 3. Verify 'NA', 'Exempt', and '' (empty string) values landed verbatim
sentinel_stats = (
    spark.table(TARGET_TABLE)
    .select(
        F.sum((F.col("interest_rate") == "NA").cast("int")).alias("na_count"),
        F.sum((F.col("interest_rate") == "Exempt").cast("int")).alias("exempt_count"),
        F.sum((F.col("denial_reason-2") == "").cast("int")).alias("empty_str_count"),
    )
    .collect()[0]
)
print(
    f"Sentinel check -> NA: {sentinel_stats['na_count']:,}, "
    f"Exempt: {sentinel_stats['exempt_count']:,}, "
    f"Empty '': {sentinel_stats['empty_str_count']:,}"
)

# 4. Select 10 hmda_row_num targets: first ("1"), first row of each state (ND, RI, SD), last ("81435"), plus 5 more
first_per_state = (
    spark.table(TARGET_TABLE)
    .groupBy("state_code")
    .agg(F.min(F.col("hmda_row_num").cast("long")).alias("first_row_num"))
    .orderBy("state_code")
    .collect()
)
print("First hmda_row_num per state:", [(r["state_code"], r["first_row_num"]) for r in first_per_state])

state_first_nums = [str(r["first_row_num"]) for r in first_per_state]
extra_nums = ["2", "10000", "18651", "35000", "57124", "70000"]
spot_row_nums = list(dict.fromkeys(["1"] + state_first_nums + extra_nums + [str(EXPECTED_ROWS)]))[:10]
print("Spot-checking 10 hmda_row_num values:", spot_row_nums)

# 5. Compare all 10 Bronze rows column-for-column against the raw landing CSV
bronze_rows = {
    r["hmda_row_num"]: r.asDict()
    for r in spark.table(TARGET_TABLE).filter(F.col("hmda_row_num").isin(spot_row_nums)).collect()
}

raw_rows = {}
target_set = set(spot_row_nums)
with open("/lakehouse/default/Files/landing/hmda/hmda_2023.csv", mode="r", encoding="utf-8", newline="") as f:
    reader = csv.reader(f)
    raw_header = next(reader)
    assert raw_header == file_columns
    for row in reader:
        if row[0] in target_set:
            raw_rows[row[0]] = dict(zip(raw_header, row))
            if len(raw_rows) == len(target_set):
                break

assert len(bronze_rows) == 10 and len(raw_rows) == 10, f"Missing spot rows: bronze={len(bronze_rows)}, raw={len(raw_rows)}"

for rnum in spot_row_nums:
    for col_name in file_columns:
        b_val = bronze_rows[rnum][col_name]
        r_val = raw_rows[rnum][col_name]
        assert b_val == r_val, f"Mismatch at row {rnum}, col '{col_name}': bronze={b_val!r} vs raw={r_val!r}"

print("All 10 spot-checked HMDA rows (first, state starts, and last) are 100% identical to the landing file!")

# METADATA ********************

# META {
# META   "language": "python",
# META   "language_group": "synapse_pyspark"
# META }
