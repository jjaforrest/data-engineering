# DDR-G1 — Week 1: Ingestion & Bronze

**Baseline version:** v2.0.2 · **Effective:** 2026-10-15 · **Owner:** Data Engineering path owners

> Baseline DDR, provided centrally. Copy into `docs/ddr/` unchanged; record your own choices in `docs/ddr/DDR-ADDENDUM.md`.

**Purpose.** Land all three sources unchanged in Bronze, with lineage metadata and a batch log, from one re-runnable pipeline. Effort 28–33 h. Inputs: everything from G0.

**Outputs**

| Table / item | Grain | Contract |
|---|---|---|
| `bronze_core_transactions` | One row per CSV data row per batch | All file columns as `STRING`, plus metadata. |
| `bronze_mortgage_applications` | One row per CSV data row per batch | All file columns as `STRING`, plus metadata. |
| `bronze_api_transactions` | One row per record received per batch (repeats included) | `_raw_payload` (record JSON), `_page`, `_page_index` (0-based position in the page's `data`), `_request_ts`, plus metadata. |
| Metadata on every Bronze row | — | `_batch_id`, `_ingested_at` (UTC), `_source_system` (`CORE_BANKING`, `HMDA`, `PAYMENT_API`), `_source_file` or `_source_request`. |
| `ops_batch_log` | One row per run per source | `_batch_id`, `_source_system`, `started_at`, `finished_at`, `status`, `rows_landed`, `source_fingerprint` (file SHA-256 or API `contentHash`), `resumed_from` (nullable), `error_message`. |
| `pl_ingest_bronze` | — | Fabric Data Factory pipeline running the three ingestion notebooks, then the Bronze GX check. |
| `README.md` | — | Source → Bronze table map and how to run the pipeline. |

**Rules**
1. Bronze values are never altered: no trimming, casting or deduplication. Spark's CSV reader turns an unquoted empty field into null, so restore those nulls to empty strings after the read (e.g. `df.na.fill("", subset=file_columns)`): every value lands exactly as written.
2. **API pulls stage first.** Pages are written as JSON to `Files/staging/api/<_batch_id>/page_<n>.json`. Only when every page has arrived are they appended to `bronze_api_transactions` in one write and the batch marked `SUCCEEDED`. A failure marks it `FAILED` with nothing in Bronze.
3. **Resume** (optional, see stretch): a new run may reuse a failed batch's staged pages, fetching only the missing ones. It gets a new `_batch_id`, records the failed one in `resumed_from`, and appends all pages at once.
4. **Skip unchanged** (optional, see stretch): if the source fingerprint equals the latest `SUCCEEDED` batch's, log `SKIPPED_UNCHANGED` and append nothing. A force-reload parameter must still append a full new batch, so G1-AC04 can be shown.
5. The client handles 401 (fail fast), 429 (wait `Retry-After`), 500 and timeouts (retry with exponential backoff, max 5 attempts) and cold starts after the API has scaled to zero (first request timeout ≥ 60 s).
6. **First GX check:** after each run, a GX suite asserts Bronze rows in the new batch = source rows (file data rows, or API records received) and writes the result to `ops_dq_results`.

**Acceptance checks**
- G1-AC01 Core Bronze batch has 6,352,620 rows; HMDA Bronze batch equals the addendum row count.
- G1-AC02 API Bronze batch has 100,000 + the number of injected repeats; all pages present.
- G1-AC03 Every Bronze row has all metadata; a spot check shows values byte-identical to the source.
- G1-AC04 Running the pipeline twice (with force-reload on, if skip-unchanged is built) gives two `SUCCEEDED` batches per source and no change to the first.
- G1-AC05 A forced failure (e.g. wrong API key) logs a `FAILED` batch and leaves Bronze untouched.
- G1-AC06 Client logs show injected 500s retried and 429s honoured.
- G1-AC07 Bronze row-count GX check passes and appears in `ops_dq_results`.
- G1-AC08 Pipeline, notebooks and README are on the gate PR.

**Stretch hooks (pick at most one).** Resume + skip-unchanged (rules 3–4) → *API handling: Exceeds*. A fourth source, or config-driven ingestion → *Source coverage: Exceeds*. Schema-drift detection, shown with a simulated drifted file → *Data fidelity: Exceeds*.
