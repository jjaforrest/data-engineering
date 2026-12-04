# DDR-G5 — Week 5: Operate, export & capstone

**Baseline version:** v2.0.2 · **Effective:** 2026-10-15 · **Owner:** Data Engineering path owners

> Baseline DDR, provided centrally. Copy into `docs/ddr/` unchanged; record your own choices in `docs/ddr/DDR-ADDENDUM.md`.

**Purpose.** Show the pipeline can be run, watched and handed over: monitoring at every layer, KPIs exported to an external consumer over REST, a clean rebuild from Git and a stakeholder demo. Effort 20–25 h. Inputs: G1–G4.

**Monitoring checks** (results to `ops_dq_results`, `gate` = `G5`)

| Check | Rule | Severity |
|---|---|---|
| MON-01 Freshness | Hours since each source's latest `SUCCEEDED` batch ≤ the threshold in the addendum (default 24 h). PaySim data is static, so freshness measures the pipeline, not the data. | Warning |
| MON-02 Bronze → Silver | Silver + quarantine = Bronze rows read, per source (re-asserts C11, H08, A05) | Error |
| MON-03 Silver → Gold | `ops_reconciliation` checks from G3 all passed in the latest run | Error |
| MON-04 DQ trend | Each Warning rule's failure count unchanged from the previous run on the same batch | Warning |
| MON-05 Export | Every exported day has a `201` or `200` in `ops_export_log` | Error |

**KPI export** (extends the mock API)

| Element | Rule |
|---|---|
| `POST /v1/kpi-reports` | Body: `{"kpiId":"KPI-04" or "KPI-07","reportDate":"2024-01-dd","rows":[{dimension values, txnCount, amountCents}]}` |
| Idempotency | `Idempotency-Key` header = sha2(kpiId \| reportDate \| body hash). First call → 201; same key and body → 200 with the stored result; same key, different body → 409. Stored results survive restarts and scale-to-zero, so keep them outside the container (e.g. Azure Table Storage). |
| Client | Same auth, 429 and retry handling as G1. Logs every call to `ops_export_log` (`kpi_id`, `report_date`, `idempotency_key`, `status_code`, `attempts`, `sent_at`). |

**Outputs.** Monitoring notebook and checks; a **Monitoring** page in `rpt_bank_kpis` over the `ops_` tables (the one place to look); the export notebook and API endpoint; `docs/architecture.md` (components, data flow, lineage source → Bronze → Silver → Gold → report); `docs/runbook.md` (run order and "if this check fails, do X" for each MON check); capstone presentation.

**Acceptance checks**
- G5-AC01 All five MON checks run and show on the Monitoring page.
- G5-AC02 62 KPI reports (31 days × 2 KPIs) exported; a second export run produces only 200s and no duplicates on the API side.
- G5-AC03 Following `docs/runbook.md`, a fresh run rebuilds Bronze through the report with no code or data edits (triggering stages by hand is fine).
- G5-AC04 KPI-04 to KPI-08 values after the rebuild equal those before it.
- G5-AC05 Architecture doc and runbook are enough for a reviewer to explain the flow.
- G5-AC06 Capstone demo given to a stakeholder audience, with "why not differently?" answered for each gate.

**Stretch hooks.** One scheduled pipeline from ingestion to model refresh and export → *End-to-end integrity: Exceeds*. Fabric Activator alert (email or Teams) on any Error check → *Monitoring coverage: Exceeds*.
