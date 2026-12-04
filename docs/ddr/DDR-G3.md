# DDR-G3 — Week 3: KPI modeling & Gold

**Baseline version:** v2.0.2 · **Effective:** 2026-10-15 · **Owner:** Data Engineering path owners

> Baseline DDR, provided centrally. Copy into `docs/ddr/` unchanged; record your own choices in `docs/ddr/DDR-ADDENDUM.md`.

**Purpose.** Model Silver into a star schema that stores the additive parts of all 8 KPIs, at a grain fine enough for every slicer the KPIs name, and prove the numbers trace back to Silver. Effort 25–30 h. Inputs: G2 Silver tables.

**Storage rule.** Gold stores counts and sums (or row-level facts where a median needs them), never ratios or medians. Ratios are computed at query time; a zero denominator gives null, never 0. `COUNT_IF(c)` means rows where c is TRUE, not SQL `COUNT(expr)`. Ratios are reported as percentages to 2 decimal places.

**Outputs**

| Table | Grain | Contents |
|---|---|---|
| `gold_dim_date` | Day | January 2024 days, day of week |
| `gold_dim_txn_type` | Transaction type | Code, description |
| `gold_dim_channel` | Source channel | `BOTH`, `CORE_ONLY`, `API_ONLY` |
| `gold_dim_geography` | State × county | State code, county FIPS (nullable → "Unknown" member) |
| `gold_dim_loan_type`, `gold_dim_loan_purpose`, `gold_dim_action_taken` | Code | Code, description |
| `gold_dim_lender` | LEI | LEI |
| `gold_fact_mortgage_application` | One row per application | Dimension keys, `activity_year`, `is_decided`, `is_originated`, `is_denied`, `loan_amount` |
| `gold_fact_core_txn_daily` | Date × type | `txn_count`, `amount_sum`, `fraud_count`, `fraud_amount_sum`, `flagged_count`, `fraud_and_flagged_count` |
| `gold_fact_unified_txn_daily` | Date × type × channel | `txn_count`, `amount_sum`, `balance_evaluated_count`, `balance_exception_count`, `balance_not_evaluated_count` |
| `ops_reconciliation` | One row per check per run | `check_id`, `expected`, `actual`, `passed`, `run_ts` |

**KPI definitions**

| KPI | Business question | Formula (from Gold components) | Report at | Notes |
|---|---|---|---|---|
| KPI-01 Origination rate | Share of decided applications that became loans | `is_originated` count ÷ `is_decided` count | Year × state × loan type; sliceable by loan purpose, county | Decided = `action_taken` 1, 2, 3 |
| KPI-02 Denial rate | How often we deny, by loan type | `is_denied` count ÷ `is_decided` count | Year × loan type; sliceable by state, loan purpose | Preapprovals (7, 8) out of scope |
| KPI-03 Median originated loan amount | Typical loan size by state | MEDIAN(`loan_amount`) where originated, non-null; mean as secondary | Year × state; sliceable by loan type | $10k band midpoints; no trimming |
| KPI-04 Daily core volume | What moves through core banking each day | `txn_count`, `amount_sum` | Date × type | Core channel; zero amounts included |
| KPI-05 Fraud rate | How much activity is fraud | Count rate `fraud_count` ÷ `txn_count`; value rate `fraud_amount_sum` ÷ `amount_sum` | Date × type + January total | Core channel only |
| KPI-06 Flag detection rate | How much fraud the existing flag catches | `fraud_and_flagged_count` ÷ `fraud_count`; precision `fraud_and_flagged_count` ÷ `flagged_count` | Date × type + January total | 16 flagged rows in PaySim, all `TRANSFER`; blank precision is the finding |
| KPI-07 Unified daily volume | What moves each day across both channels, counted once | `txn_count`, `amount_sum` | Date × channel × type | From unified |
| KPI-08 Balance exception rate | How often originator balances don't add up | `balance_exception_count` ÷ `balance_evaluated_count`; not-evaluated count shown separately | Date × type × channel | Flags from DDR-G2 |

**Acceptance checks**
- G3-AC01 All Gold tables exist with the grains above; facts join to every dimension with no orphan keys.
- G3-AC02 KPI-04 January totals = `silver_core_transactions` row count and amount sum.
- G3-AC03 KPI-07 January totals = `silver_transactions_unified` row count and amount sum.
- G3-AC04 Each of the 8 KPIs, computed from Gold, matches the same KPI computed directly from Silver for at least one documented cell.
- G3-AC05 Reconciliation results are written to `ops_reconciliation` on every Gold run.
- G3-AC06 Star-schema diagram committed; addendum versioned with a change log entry for anything the data taught.
- G3-AC07 Re-running Gold gives identical tables.

**Stretch hooks.** SCD Type 2 on `gold_dim_lender`, shown with a simulated attribute change → *Model design: Exceeds*. A derived KPI released as `EXT-nn` with its Gold impact → *DDR quality & fidelity: Exceeds*. Automated Silver-vs-Gold reconciliation for all 8 KPIs → *Correctness: Exceeds*.

**Program option.** Path owners may publish baseline v2.1 at the start of Week 3 (one tightened KPI filter, 1–2 h of rework) to practise requirement change.
