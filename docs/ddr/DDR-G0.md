# DDR-G0 — Setup gate (environment, sources, mock API)

**Baseline version:** v2.0.2 · **Effective:** 2026-10-15 · **Owner:** Data Engineering path owners

> Baseline DDR, provided centrally. Copy into `docs/ddr/` unchanged; record your own choices in `docs/ddr/DDR-ADDENDUM.md`.

**Purpose.** Walk into Week 1 with every source reachable from Fabric, code flowing to Git and the addendum at v1.0. Effort 12–18 h, in the calendar week before Week 1; start the 60-day Fabric trial on day 1 of Setup.

**Outputs**

| Output | Contract |
|---|---|
| Fabric workspace + Lakehouse | Named `de-path-<name>`; reviewer added as Viewer (guest if cross-tenant) and able to open a test report. |
| Git | Workspace connected to the engineer's GitHub repo via Fabric Git integration; repo has `setup/`, `api/`, `notebooks/`, `docs/ddr/`. |
| Fabric Environment | GX Core pinned (same version as local), attached as the workspace default. |
| Core banking file | `Files/landing/core_banking/paysim_core.csv`: PaySim with a leading `core_row_num` (1-based data row in the original file) and data rows 90,001–100,000 removed → **6,352,620** rows. Built by `setup/prepare_sources.py`, which copies the other fields **as text, line by line** (no DataFrame round trip). |
| HMDA file | `Files/landing/hmda/hmda_<year>.csv` from the HMDA Data Browser: one activity year ≥ 2018, 3–5 states, 50,000–1,000,000 rows in total, with a leading `hmda_row_num`. If several state files are downloaded, concatenate them in alphabetical state order before numbering. The file is never re-downloaded, which is what keeps `hmda_row_num` stable. |
| Mock payment API | FastAPI app over PaySim data rows 1–100,000, hosted on Azure Container Apps (Consumption plan, min 0 / max 1 replicas), code in `api/`. Contract below. |
| Azure subscription | Pay-As-You-Go (a Free Trial subscription can't create App Service plans and is disabled after 30 days or when its credit runs out). Monthly subscription-scope budget with email alerts at ≥ 50% and ≥ 100% of actual cost and ≥ 100% of forecast cost; name and amount in the addendum. |
| Addendum v1.0 | Slices, row counts, API URL, fault settings, tool versions, assumptions. Tagged `addendum-v1.0`. |

**Mock API contract**

| Element | Rule |
|---|---|
| `GET /v1/transactions?page={n}&pageSize={k}` | `page` from 1; `pageSize` default 500, max 1,000; PaySim file order, stable. |
| Response | `{"data":[…],"page":n,"pageSize":k,"totalRecords":100000,"nextPage":n+1 or null}` |
| `GET /v1/meta` | `{"datasetVersion":"v1","totalRecords":100000,"contentHash":"<sha256>"}`; lets the client skip an unchanged pull. |
| Auth | `X-API-Key` header; missing or wrong → 401. |
| Rate limit | 60 requests/min per key → 429 with `Retry-After` (seconds). |
| Record fields | `transactionId` (UUID v5 of the row number, so stable), `timestamp` (ISO 8601 UTC from `step`), `transactionType` (`cash-in`, `cash-out`, `debit`, `payment`, `transfer`), `amountCents`, `originAccount`, `destinationAccount`, `originBalanceBeforeCents`, `originBalanceAfterCents`, `destinationBalanceBeforeCents`, `destinationBalanceAfterCents`. No fraud fields. |
| Money | Cents = PaySim decimal text × 100, rounded half-up with `Decimal`. |
| Fault injection (deterministic) | From a seed recorded in the addendum: 1–2% of pages fail with 500 on their **first** request only; at least 100 records from earlier pages are appended to later pages' `data`. Both depend only on (seed, page, pageSize), so a retry returns the same page and every full pull is identical. |
| Gzip | Enabled, to keep full pulls small and fast. |

**Acceptance checks**
- G0-AC01 Reviewer opens the workspace, the Lakehouse and a test report.
- G0-AC02 Both landing files present with the row counts above; prep script committed and re-runnable.
- G0-AC03 A call to the API shows a 200, a 401, a 429 with `Retry-After`, and an injected 500.
- G0-AC04 Notebook commits appear in GitHub through Fabric Git integration.
- G0-AC05 A notebook using the Environment imports GX at the pinned version.
- G0-AC06 Addendum v1.0 tagged; engineer explains the 8 KPI definitions (DDR-G3) in their own words.
- G0-AC07 The Azure subscription is Pay-As-You-Go and has a monthly budget with email alerts (actual 50% and 100%, forecast 100%).
