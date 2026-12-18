# Project DDR Addendum

- **Status:** Ready for Peer Review & `addendum-v1.0` Tag
- **DDR Reference:** G0-AC06; GA-AC01..AC05; Baseline DDRs → Addendum minimum contents
- **Dependencies:** S0-04, S0-06, S0-07, SA-14

---

## 1. Version & Change Log

| Version | Date | Author | Summary of Changes |
| :--- | :--- | :--- | :--- |
| `0.1` | `2026-11-25` | `jjackson` | Initial Azure subscription, Key Vault, and Mock API fault injection configuration (`SA-14`). |
| `1.0` | `2026-12-02` | `jjackson` | Added Fabric trial start date, Git mirroring extension (`EXT-01`), pinned tool versions (`S0-04`), PaySim/HMDA slices & SHA-256 hashes (`S0-05`/`S0-06`), smoke-test verification (`S0-07`), extra fields, baseline change requests, and 8 KPI definitions (`addendum-v1.0`). |

---

## 2. Azure Subscription & Governance (`SA-03` / `SA-14`)

| Parameter | Value / Configuration | Rebuild / CLI Verification Notes |
| :--- | :--- | :--- |
| **Subscription Name & ID** | `Azure subscription 1` (`b307d683-cb3a-4e18-80e4-5aaaefb1e0ae`) | Verify via `az account show --query "{name:name, id:id}"` *(confirm offer type, e.g., Pay-As-You-Go / Azure for Students)* |
| **Tenant ID** | `0af27ce5-e003-471b-aad2-f5a75a618fe6` | Primary Entra ID tenant hosting the subscription |
| **Budget Name** | `MonthlyBudget1` | Scoped to the resource group below |
| **Budget Amount & Period** | `$5.00 USD / Monthly` | Alert thresholds configured at `50%`, `100%` actual spend, and `100%` forecast spend |
| **Primary Region** | `eastus` | Supports Azure Container Apps and Key Vault SKUs |
| **Resource Group** | `rg-de-path-engineer` | `az group create -n rg-de-path-engineer -l eastus` |

---

## 3. Security & Compute Infrastructure (`SA-11` / `SA-12` / `SA-14`)

| Parameter | Value / Configuration | Rebuild / CLI Verification Notes |
| :--- | :--- | :--- |
| **Key Vault Name & URL** | `kv-de-path-2fee01e0` (`https://kv-de-path-2fee01e0.vault.azure.net/`) | Globally unique (3–24 alphanumeric/hyphen chars); Azure RBAC enabled (`Key Vault Secrets User`) |
| **Key Vault Secret Name** | `paysim-api-key` | Stores the API key read by Fabric via `notebookutils.credentials.getSecret` (`S0-07`) |
| **Container Image Location** | `ghcr.io/jjaforrest/paysim-api:v1` | Public pull from GitHub Container Registry (no registry credentials required) |
| **Compute Hosting** | Azure Container App `ca-paysim-api` in environment `cae-paysim-mock` | Ingress enabled on port `8000`, external traffic allowed, `minReplicas=1`, `maxReplicas=1` |
| **Mock API Base URL** | `API_BASE_URL = "https://ca-paysim-api.orangemoss-4827bdde.eastus.azurecontainerapps.io"` | Public HTTPS endpoint; `/health` (unauthenticated) and `/v1/meta` (`200` with `X-API-Key`, `401` without; gzip verified in `S0-07`) |

---

## 4. Mock API Determinism & Fault Injection (`SA-06`..`SA-14`)

| Setting | Source (Env Var / Code) | Configured Value | Behavior & Rebuild Notes |
| :--- | :--- | :--- | :--- |
| **PRNG Seed** | `FAULT_SEED` env var (matches `DEFAULT_SEED` in `api/faults.py:9`) | `42` | Fixed integer seed for SHA-256 unit hashing (`f"{seed}:{page}:{page_size}:{salt}"`) |
| **HTTP 500 Error Rate** | `error_rate` default in `FaultInjector` (`api/faults.py:62`) | `0.015` (`1.5%`) | Enforced within `0.01–0.02`; fails with HTTP `500` (`injected_fault`) on the **first** valid request per `(seed, page, pageSize)` since startup, then returns `200` on retry (**3** faulty pages at `pageSize=500`: `[13, 171, 178]`) |
| **Repeated Records** | `repeat_count` default in `FaultInjector` (`api/faults.py:63`) | `120` records | Enforced `>= 100`; deterministic duplicate records copied from strictly earlier pages and appended to later pages (page 1 carries none) |
| **UUID v5 Namespace** | `TRANSACTION_NAMESPACE` constant (`api/main.py:38`) | `7f3b9c2a-4d1e-4b8a-9c6f-2e5d8a1b4c7f` | Hardcoded namespace UUID; `transactionId` = `uuid5(TRANSACTION_NAMESPACE, str(row_number))` (1-indexed, no zero-padding) |
| **Rate Limit Window** | `RateLimiter` default (`api/faults.py:24`) | `60` req / `60.0s` sliding window | Per-API-key in-memory sliding window (`deque` of `time.monotonic()` timestamps); returns HTTP `429` (`rate_limited`) with `Retry-After` header |
| **API Key (`MOCK_API_KEY`)** | `MOCK_API_KEY` env var (`api/main.py:31`) -> `secretRef: paysim-api-key` | Key Vault secret `paysim-api-key` | Validated via `X-API-Key` header before rate limit and fault checks (code falls back to `"dev-processor-key"` if env var is unset) |

---

## 5. Fabric Environment, Trial & Freshness (`S0-02` / `S0-03` / `S0-04`)

- **Fabric Trial Start Date:** `2026-11-26` (60-day trial; expires `2027-01-25`)
- **Workspace Name:** `de-path-workspace-jjackson`
- **Lakehouse Name:** `lakehouse_main`
- **Freshness Threshold:** `24 hours` (default baseline per `DDR-G0`)
- **Git Integration Route:** Fabric Workspace (`Git folder: /notebooks`) -> Azure DevOps (`gate/g0-setup`) -> Azure Pipeline mirror (`azure-pipelines.yml`) -> GitHub (`jjaforrest/data-engineering`, branch `gate/g0-setup`)
- **Fabric Environment Item:** `env-gx-core` (`notebooks/env-gx-core.Environment`)
- **Pinned Tool Versions (`S0-04` / `requirements.txt`):**
  - `great-expectations==1.25.0` (GX Core)
  - `<PINNED_FASTAPI_VERSION>` *(copy exact `fastapi==...` and `uvicorn==...` versions from `requirements.txt`)*
- **Committed Setup Notebooks:**
  - `notebooks/nb_git_sync_test.Notebook` (`S0-03`)
  - `notebooks/nb_gx_validation_test.Notebook` (`S0-04`)
  - `notebooks/nb_g0_api_smoke_test.Notebook` (`S0-07`)
- **Full Page Summary:**
```
--- Full Pull Summary (pageSize=500) ---
Pages pulled      : 200
Total items pulled: 123,880
500 retries logged: 3 (pages: [13, 171, 178])
429 waits logged  : 3 (pages: [59, 119, 178])
PASS [G1-AC06]: Confirmed 500 backoff retries and 429 Retry-After waits logged.
```

---

## 6. Source Data Slices, Row Counts & SHA-256 Hashes (`S0-05` / `S0-06`)

### 6.1 PaySim Core Banking CSV (`S0-05`)
- **Raw Source File:** `paysim.csv` (kept outside Git; `6,362,620` raw data rows)
- **Raw Source SHA-256:** `16910f90577b0d981bf8ff289714510bb89bc71bff7d3f220f024e287e4eea6b`
- **Preparation Command:**
  ```bash
  python setup/prepare_sources.py core \
    --src ~/dev/projects/data-engineering/api/data/paysim.csv \
    --out ~/dev/projects/data-engineering/api/data/landing/core_banking
    ```

## 7. Extra Fields, Extensions (`EXT-nn`) & Baseline Change Requests

### 7.1 Extra Fields Added Beyond Baseline Schema
- `bronze_core_banking` / `bronze_hmda` / `bronze_api_transactions`:
  - `batch_id` (`STRING`): Unique identifier linking every raw record to `ops_batches`.
  - `source_file` (`STRING`): Exact landing filename or API endpoint path.
  - `ingested_at` (`TIMESTAMP`): UTC commit timestamp of the ingestion batch.
- *(List any additional columns added during Azure/API build in SA-06..SA-14, or state `None` if strictly baseline).*

### 7.2 Extensions (`EXT-nn`)
- `EXT-01` — **Azure DevOps to GitHub Git Mirroring Pipeline (`S0-03`):** Because direct GitHub integration is disabled at the corporate Fabric tenant level, Fabric syncs to Azure Repos (`gate/g0-setup`), and an Azure Pipeline automatically mirrors all commits to GitHub.
- *(Add `EXT-02`, etc. if you built any optional extensions, or state `No additional EXT-nn extensions beyond EXT-01`.)*

### 7.3 Baseline Change Requests
- `None` — All baseline DDR-00 through DDR-G5 requirements are implemented without deviation. *(Or document any approved deviation here).*

---

## 8. Assumptions & Open Questions
### Assumptions
1. **Immutable Raw Inputs:** Raw HMDA state CSVs and the raw PaySim CSV remain frozen outside Git and are never re-downloaded, preserving deterministic row numbering (`hmda_row_num`, `core_row_num`) and SHA-256 hashes.
2. **Cold-Start Latency:** The Azure-hosted Mock API may scale to zero when idle; Fabric ingestion clients must enforce a first-request timeout of $\ge 60\text{ s}$ (verified at `90 s` in `nb_g0_api_smoke_test`).
3. **No `VACUUM` During Path:** Delta `VACUUM` is intentionally omitted on all project tables so historical table versions remain intact for time-travel verification (`G1-AC04`).

### Open Questions

---

## 9. The 8 Project KPIs in One Line Each (`DDR-G3`)

1. **KPI-01 (Origination rate):** The percentage of decided mortgage applications (`action_taken` 1, 2, or 3) that resulted in an originated loan.
2. **KPI-02 (Denial rate):** The percentage of decided mortgage applications (excluding preapprovals) that were denied, broken down by loan type.
3. **KPI-03 (Median originated loan amount):** The typical (median, with mean as secondary) dollar size of originated loans by year and state, calculated from un-trimmed $10k band midpoints.
4. **KPI-04 (Daily core volume):** The total daily transaction count and dollar sum (including zero-dollar rows) moving through the core banking channel by transaction type.
5. **KPI-05 (Fraud rate):** The share of core banking transactions—both by transaction count and total dollar value—that represent confirmed fraud.
6. **KPI-06 (Flag detection rate):** Recall (`fraud_and_flagged_count` ÷ `fraud_count`) and precision (`fraud_and_flagged_count` ÷ `flagged_count`) measuring how effectively the existing system flag catches actual fraud in core banking.
7. **KPI-07 (Unified daily volume):** The deduplicated daily transaction count and dollar sum across both core banking and API channels so overlapping transactions are counted only once.
8. **KPI-08 (Balance exception rate):** The percentage of balance-evaluated unified transactions whose originator balances do not reconcile, reported alongside the count of unevaluated transactions.

## 10. Week 1 Bronze Ingestion Parameters (`Gate G1`)
- **Bronze Batch Row Counts (`pl_ingest_bronze`):**
  - `bronze_core_transactions` (`CORE_BANKING`): `6,352,620` rows per batch (SHA-256 `ab488574bed74b4db1443d1d66868e5380f9d11077073af187c57272717cc3b4`)
  - `bronze_mortgage_applications` (`HMDA`): `81,435` rows per batch (SHA-256 `408b509e6f90c1a82686b780477b52482cfca9410b62afb2dacd74ecb1fa27d4`)
  - `bronze_api_transactions` (`PAYMENT_API`): `123,880` rows per batch (`100,000` base records + `23,880` deterministic repeats; `contentHash` `6be9da5370fb60f6cc96928f8028fdc4488dbc372c28b7c78a717a1a29293913`)
- **API Client Pagination & Repeat Count (`S1-05` / `S1-06`):**
  - **Live Endpoint:** `https://ca-paysim-api.orangemoss-4827bdde.eastus.azurecontainerapps.io/v1/transactions`
  - **Fixed `pageSize`:** `500` (`200` pages total: `page_1.json` .. `page_200.json`)
  - **Injected Repeat Count at `pageSize=500`:** `23,880` repeated records (`123,880` total landed rows vs. `100,000` `totalRecords` reported in `/v1/meta`)
  - **Timeouts & Retries:** First request `(10.0s, 90.0s)` cold-start timeout; steady-state `(10.0s, 30.0s)`; max `5` attempts per page with exponential backoff on HTTP `500`/timeouts/connection errors, `Retry-After` sleep on HTTP `429`, and immediate fail-fast (`0` retries) on HTTP `401`.
- **`_raw_payload` Serialisation (`S1-06`):**
  - Each JSON object inside a page's `data` array is serialised deterministically using `json.dumps(record, separators=(",", ":"), ensure_ascii=False)` (compact delimiters, source dictionary key order preserved, UTF-8 characters unescaped).
- **API Key Secret Store Location (`S1-05` / `G1-AC06`):**
  - Read dynamically at runtime via `notebookutils.credentials.getSecret("https://kv-de-path-2fee01e0.vault.azure.net/", "paysim-api-key")` and passed in the `X-API-Key` header; never stored in code, notebook outputs, or Git.
