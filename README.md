# Bronze Layer Ingestion & Data Quality Runbook (Gate G1)

This repository implements the **Bronze ingestion layer** and **Gate G1 Great Expectations (GX) reconciliation suite** in Microsoft Fabric (`de-path-workspace-jjackson` / `lakehouse_main`). All raw files and API pages are landed unchanged with lineage metadata, tracked in `ops_batch_log`, and validated against independent source row counts in `ops_dq_results`[cite: 1, 3, 7].

---

## Architecture & Flow

```text
+-----------------------------------+      +------------------------------------+
|        Landing / Upstream         |      |      Fabric Pipeline & Control     |
+-----------------------------------+      +------------------------------------+
| Files/landing/core_banking/       |      |  pl_ingest_bronze                  |
|   paysim_core.csv                 | ---> |   ├─ nb_ingest_core_banking        |
|                                   |      |   ├─ nb_ingest_hmda                |
| Files/landing/hmda/               | ---> |   └─ nb_ingest_payment_api         |
|   hmda_2023.csv                   |      |         │ (On success)             |
|                                   |      |         ▼                          |
| PaySim REST API (/v1/transactions)| ---> |      nb_gx_bronze_check (GX 1.25)  |
|   -> Files/staging/api/<batch_id> |      +------------------------------------+
+-----------------------------------+               │                  │
                                                    ▼                  ▼
                                          +------------------+ +----------------+
                                          |  Bronze Tables   | |  Ops Tables    |
                                          |  (Delta, Append) | |  (Audit & DQ)  |
                                          +------------------+ +----------------+
                                          | bronze_core_     | | ops_batch_log  |
                                          |   transactions   | | ops_dq_results |
                                          | bronze_mortgage_ | +----------------+
                                          |   applications   |
                                          | bronze_api_      |
                                          |   transactions   |
                                          +------------------+
```


### Key Ingestion Guarantees:
**Raw Fidelity (DDR-G1 Rule 1):** CSV sources are read with an explicit all-STRING schema (df.na.fill("", subset=file_columns) restores unquoted empty fields to ""). No trimming, type casting, or deduplication is performed in Bronze.

**Atomic Appends (DDR-00):** Each batch is written in a single Delta .mode("append") operation with _batch_id, _ingested_at (UTC), _source_system, and _source_file / _source_request.

**API Staging (DDR-G1 Rule 2):** API pages are saved to Files/staging/api/<_batch_id>/page_<n>.json as they arrive and exploded into bronze_api_transactions only after the final page succeeds.

# How to Run pl_ingest_bronze
## Prerequisites
Lakehouse & Environment: lakehouse_main and env-gx-core (great-expectations==1.25.0) are attached to all notebooks in de-path-workspace-jjackson.

Landing Data: Files/landing/core_banking/paysim_core.csv and Files/landing/hmda/hmda_2023.csv exist in lakehouse_main.

Key Vault Secret: Azure Key Vault https://kv-de-path-2fee01e0.vault.azure.net/ contains a valid paysim-api-key secret, and the executing Fabric identity holds the Key Vault Secrets User role.

Git State: All changes are synced from the workspace Git branch (gate/s1-bronze) with no uncommitted manual edits.

## Execution Steps
1. Open Microsoft Fabric workspace de-path-workspace-jjackson.

2. Open Data Pipeline pl_ingest_bronze.

3. Click Run on the top toolbar:

    - Runs nb_ingest_core_banking, nb_ingest_hmda, and nb_ingest_payment_api.

    - On success of all three ingestion notebooks, runs nb_gx_bronze_check, which counts source rows independently from the landing files and staged API JSON pages and asserts bronze_rows == source_rows using Great Expectations 1.25.0[cite: 1, 2].

4. Monitor progress in the pipeline Output tab or the Fabric Monitor hub until all activities show Succeeded.

# Operational Verification Queries
Run these queries against lakehouse_main (via Fabric SQL Analytics Endpoint or a Spark notebook) to verify ingestion runs and Gate G1 data quality results.

1. Check Batch Execution History (ops_batch_log)
```sql
SELECT
    _batch_id,
    _source_system,
    status,
    rows_landed,
    source_fingerprint,
    started_at,
    finished_at,
    error_message
FROM ops_batch_log
ORDER BY finished_at DESC
LIMIT 15;
```
Expected output: One row per source per pipeline run with status = 'SUCCEEDED', error_message IS NULL, and rows_landed matching the table map above (6352620, 81435, 123880).

2. Check Gate G1 Great Expectations Results (ops_dq_results)
```sql
SELECT
    run_id,
    gate,
    table_name,
    rule_id,
    severity,
    evaluated_rows,
    failed_rows,
    passed,
    run_ts
FROM ops_dq_results
WHERE gate = 'G1'
ORDER BY run_ts DESC, table_name
LIMIT 15;
```
Expected output: Three rows per pipeline run (bronze_core_transactions, bronze_mortgage_applications, bronze_api_transactions) with gate = 'G1', severity = 'Suite', failed_rows = 0, and passed = true.

# Failure Modes & Recovery Runbook
**How a Failed Batch Shows Up:**
**Pipeline Monitor (pl_ingest_bronze):** The failing activity displays Failed with the exception traceback; downstream activities (such as nb_gx_bronze_check) are Skipped, and the overall pipeline run status is Failed.

**ops_batch_log (Ingestion Failure):** nb_batch_helper writes a single row with status = 'FAILED', rows_landed = 0, and the truncated exception text in error_message.

**ops_dq_results (GX Row-Count Mismatch):** If ingestion succeeded but Bronze row counts do not match independent source counts, nb_gx_bronze_check writes a row with passed = false and failed_rows > 0 before raising RuntimeError to fail the pipeline.

**Bronze Tables & API Staging:** Because Bronze writes are atomic Delta appends, zero partial rows are committed to bronze_* on failure. For PAYMENT_API, any pages downloaded prior to failure remain preserved on disk under Files/staging/api/<_batch_id>/ for inspection.

**What to Do About a Failed Batch?**
1. Diagnose the root cause from ops_batch_log.error_message or ops_dq_results:

    - ApiAuthError: HTTP 401 Unauthorized: Verify paysim-api-key in Key Vault (kv-de-path-2fee01e0) has not expired, been rotated, or been overridden with an invalid secret version.

    - FileNotFoundError or SHA-256 mismatch: Confirm the landing CSVs in Files/landing/... are present and unmodified.

    - GX Gate G1 check FAILED (passed = false): Compare evaluated_rows vs. failed_rows in ops_dq_results and inspect Files/staging/api/<_batch_id>/ or the landing CSV to verify source completeness.

2. Do not manually edit Bronze tables: If a batch failed during ingestion, Delta's atomic commit guarantees no partial data was written. If a post-append DQ failure left a corrupt batch in Bronze, restore or delete only that specific _batch_id via Delta time travel (RESTORE TABLE ... TO VERSION AS OF <prev_version> or DELETE FROM <table_name> WHERE _batch_id = '<failed_batch_id>').

3. Re-run pl_ingest_bronze: Once the underlying configuration, secret, or file issue is resolved, trigger pl_ingest_bronze again to append a fresh SUCCEEDED batch and pass the G1 GX suite.