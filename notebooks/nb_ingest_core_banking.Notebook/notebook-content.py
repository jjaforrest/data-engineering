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

# # Cell #1 - Load Shared Batch Helper
# No comments or other commands can be included in the cell when running the `%run` command.

# CELL ********************

%run ./nb_batch_helper

# METADATA ********************

# META {
# META   "language": "python",
# META   "language_group": "synapse_pyspark"
# META }

# PARAMETERS CELL ********************

# parameter cell
force_skip_check = True

# METADATA ********************

# META {
# META   "language": "python",
# META   "language_group": "synapse_pyspark"
# META }

# CELL ********************

# configuration & All-STRING Schema discovery

from pyspark.sql import functions as F
from pyspark.sql.types import StructType, StructField, StringType

SOURCE_SYSTEM = "CORE_BANKING"
LANDING_PATH = "Files/landing/core_banking/paysim_core.csv"
TARGET_TABLE = "bronze_core_transactions"
EXPECTED_ROWS = 6_352_620

# Discover exact column names from header without type inference
header_row = (
    spark.read
    .option("header", "false")
    .csv(LANDING_PATH)
    .limit(1)
    .collect()[0]
)
file_columns = [header_row[i] for i in range(len(header_row))]

explicit_string_schema = StructType([
    StructField(col_name, StringType(), nullable=True)
    for col_name in file_columns
])

print(f"Discovered {len(file_columns)} columns: {file_columns}")

# METADATA ********************

# META {
# META   "language": "python",
# META   "language_group": "synapse_pyspark"
# META }

# CELL ********************

# Atomic ingestion & batch logging

with BatchRun(SOURCE_SYSTEM) as batch:
    fp = compute_file_fingerprint(LANDING_PATH)
    batch.source_fingerprint = fp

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

        # 2. Restore any unquoted empty fields from null to "" (DDR-G1 rule 1)
        df_clean_bronze = df_raw.na.fill("", subset=file_columns)

        # 3. Attach Bronze lineage metadata
        df_bronze = (
            df_clean_bronze
            .withColumn("_batch_id", F.lit(batch.batch_id))
            .withColumn("_ingested_at", F.lit(batch.started_at))
            .withColumn("_source_system", F.lit(SOURCE_SYSTEM))
            .withColumn("_source_file", F.lit(LANDING_PATH))
        )

        # Verify all file columns remain StringType
        for col_name in file_columns:
            assert isinstance(df_bronze.schema[col_name].dataType, StringType), f"{col_name} is not STRING"

        # 4. Single atomic append to bronze_core_transactions
        df_bronze.write.format("delta").mode("append").saveAsTable(TARGET_TABLE)

        # 5. Verify batch row count = 6,352,620 before logging SUCCEEDED
        landed_count = (
            spark.table(TARGET_TABLE)
            .filter(F.col("_batch_id") == batch.batch_id)
            .count()
        )
        if landed_count != EXPECTED_ROWS:
            raise RuntimeError(
                f"Expected {EXPECTED_ROWS:,} rows for batch {batch.batch_id}, found {landed_count:,}"
            )

        batch.succeed(rows_landed=landed_count, source_fingerprint=fp)
        print(f"Batch {batch.batch_id} SUCCEEDED: landed {landed_count:,} rows (SHA-256={fp}).")


# METADATA ********************

# META {
# META   "language": "python",
# META   "language_group": "synapse_pyspark"
# META }
