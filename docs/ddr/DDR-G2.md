# DDR-G2 — Week 2: Transformation & Silver

**Baseline version:** v2.0.2 · **Effective:** 2026-10-15 · **Owner:** Data Engineering path owners

> Baseline DDR, provided centrally. Copy into `docs/ddr/` unchanged; record your own choices in `docs/ddr/DDR-ADDENDUM.md`.

**Purpose.** Turn the latest `SUCCEEDED` Bronze batch of each source into typed, validated, deduplicated Silver tables, match the two payment channels, and prove every row is accounted for. Effort 30–37 h. Inputs: G1 Bronze tables and `ops_batch_log`.

**Outputs** (all columns NOT NULL unless marked *nullable*)

| Table | Grain | Columns |
|---|---|---|
| `silver_core_transactions` | One row per core CSV row | `core_row_num` BIGINT, `step` INT, `txn_ts`, `txn_date`, `txn_type`, `txn_type_desc`, `amount`, `orig_account_id`, `dest_account_id`, `dest_is_merchant`, `orig_balance_before`, `orig_balance_after`, `dest_balance_before`, `dest_balance_after`, `is_fraud`, `is_flagged_fraud`, `match_key` |
| `silver_mortgage_applications` | One row per HMDA record | `application_sk` = sha2(`activity_year`\|`hmda_row_num`), `hmda_row_num`, `activity_year`, `lei`, `state_code`, `county_code` *nullable* (`NA` → null), `loan_type`, `action_taken`, `preapproval`, `loan_purpose` *nullable*, `lien_status` *nullable*, `occupancy_type` *nullable*, `loan_amount` DECIMAL(14,0) *nullable* (a value that doesn't cast, e.g. `NA` or `Exempt`, → null), `is_decided_application` (= `action_taken` IN (1,2,3)), and a `_desc` for every coded column |
| `silver_api_transactions` | One row per distinct `transactionId` | `api_txn_id`, `txn_ts`, `txn_date`, `txn_type`, `amount`, `orig_account_id`, `dest_account_id`, `dest_is_merchant`, the 4 balances, `match_key`, `_page`, `_page_index` |
| `silver_transactions_unified` | One row per real transaction | `txn_id` (= `match_key`), `source_channel` (`BOTH`, `CORE_ONLY`, `API_ONLY`), `core_row_num` *nullable*, `api_txn_id` *nullable*, `txn_ts`, `txn_date`, `txn_type`, `amount`, `orig_account_id`, `dest_account_id`, `dest_is_merchant`, the 4 balances, `is_fraud` and `is_flagged_fraud` (*nullable*, null for `API_ONLY`), `expected_orig_balance_after`, `is_balance_evaluated`, `is_balance_exception` |
| `quarantine_core_transactions`, `quarantine_mortgage_applications`, `quarantine_api_transactions` | One row per failing source row | Conformed columns + `failed_rules`, `_batch_id`, `quarantined_at` (DDR-00) |

**HMDA code lists:** `loan_type` 1 Conventional · 2 FHA · 3 VA · 4 USDA RHS/FSA; `loan_purpose` 1 Home purchase · 2 Home improvement · 31 Refinancing · 32 Cash-out refinancing · 4 Other · 5 Not applicable; `action_taken` 1 Originated · 2 Approved, not accepted · 3 Denied · 4 Withdrawn · 5 Closed for incompleteness · 6 Purchased loan · 7 Preapproval denied · 8 Preapproval approved, not accepted; `preapproval` 1 Requested · 2 Not requested; `lien_status` 1 First · 2 Subordinate; `occupancy_type` 1 Principal · 2 Second · 3 Investment.

**API conformance.** `transactionType` upper-cased with `-` → `_`; cents ÷ 100 to `DECIMAL(18,2)`; `timestamp` parsed to `txn_ts`; `dest_is_merchant` = destination starts with `M`.

**Matching rule**
1. Dedup the API: keep the first-received copy of each `transactionId` (lowest `_page`, `_page_index`).
2. Natural key in both channels: `txn_ts`, `txn_type`, amount in cents (core: `CAST(amount * 100 AS BIGINT)`), `orig_account_id`, `dest_account_id`.
3. `occ` = `ROW_NUMBER()` over the natural key, ordered by `core_row_num` (core) or `_page`, `_page_index` (API).
4. `match_key` = sha2(natural key \| `occ`). Equal keys in both channels = one transaction; core values win when both exist.

**KPI-08 flags (computed here).** `expected_orig_balance_after` = before + amount for `CASH_IN`, before − amount otherwise. `is_balance_evaluated` = NOT (`orig_balance_before` = 0 AND `orig_balance_after` = 0). `is_balance_exception` = evaluated AND \|expected − `orig_balance_after`\| > 0.01.

**DQ rules**

| Rule | Check | Severity |
|---|---|---|
| DQ-C01 | `core_row_num` not null and unique | Error |
| DQ-C02 | `step` between 1 and 744 | Error |
| DQ-C03 | `txn_type` is one of the five values | Error |
| DQ-C04 | `amount` ≥ 0 | Error |
| DQ-C05 | `amount` > 0 | Warning |
| DQ-C06 | All four balances ≥ 0 | Error |
| DQ-C07 | `orig_account_id` ~ `^C[0-9]+$`; `dest_account_id` ~ `^[CM][0-9]+$` | Error |
| DQ-C08 | `isFraud`, `isFlaggedFraud` are `0` or `1` in Bronze | Error |
| DQ-C09 | `is_flagged_fraud` → `txn_type = 'TRANSFER'` | Warning |
| DQ-C10 | Every NOT NULL column casts to its type | Error |
| DQ-C11 | Bronze rows read = Silver + quarantined | Suite |
| DQ-H01 | `activity_year` = addendum year; `state_code` in addendum states | Error |
| DQ-H02 | `action_taken` 1–8; `loan_type` 1–4; `preapproval` 1–2 | Error |
| DQ-H03 | `loan_purpose`, `lien_status`, `occupancy_type` in their lists (else null) | Warning |
| DQ-H04 | `lei` not null, 20 characters | Error |
| DQ-H05 | `loan_amount` > 0 when `action_taken` = 1 | Warning |
| DQ-H06 | Rows identical on all source fields **excluding `hmda_row_num` and metadata** are counted, not removed | Warning |
| DQ-H07 | Every NOT NULL column casts to its type | Error |
| DQ-H08 | Bronze rows read = Silver + quarantined | Suite |
| DQ-A01 | `api_txn_id` not null and unique after dedup | Error |
| DQ-A02 | `txn_ts` in January 2024, on a whole hour | Error |
| DQ-A03 | `txn_type` maps to one of the five values | Error |
| DQ-A04 | All cents fields are integers ≥ 0 | Error |
| DQ-A05 | Bronze records = distinct + duplicates dropped, and distinct = Silver + quarantined | Suite |
| DQ-A06 | Matched pairs agree on all four balances | Warning |
| DQ-A07 | API split: 90,000 `BOTH` + 10,000 `API_ONLY`, differences explained by quarantine | Warning |
| DQ-A08 | Natural keys with `occ` > 1 counted and logged | Warning |
| DQ-U01 | `txn_id` unique in unified | Suite |
| DQ-U02 | Unified rows = 6,362,620; any difference fully explained by quarantined rows | Warning |
| DQ-U03 | Evaluated + not-evaluated rows = unified rows | Suite |

Balance mismatches are **not** a DQ failure; they're measured by KPI-08.

**Acceptance checks**
- G2-AC01 All four Silver tables match the column contracts (names, types, nullability, `_desc` columns).
- G2-AC02 Every rule above runs in GX on the `stg_*` DataFrame and writes to `ops_dq_results`.
- G2-AC03 For each Error rule, GX failure count = quarantine rows tagged with it.
- G2-AC04 Suite rules C11, H08, A05, U01, U03 pass.
- G2-AC05 Unified has 6,362,620 rows with 6,262,620 `CORE_ONLY`, 90,000 `BOTH`, 10,000 `API_ONLY` (or a documented quarantine explanation).
- G2-AC06 Re-running Silver on the same batch gives identical tables (row counts and a checksum).
- G2-AC07 A DQ report (notebook output or page) shows each rule, its count and an example failing row.

**Stretch hooks.** GX checkpoint run as a pipeline activity after every Silver load → *DQ implementation: Exceeds*. Incremental load for late arrivals: the mock serves `datasetVersion` v2 with rows 1–100,500 (a superset), and Silver `MERGE`s new `transactionId`s; the result must equal a full rebuild from the v2 batch, with 90,500 `BOTH` → *Transformation correctness: Exceeds*. Changed records are out of scope.
