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
| **Key Vault Name & URL** | `kv-depath-2fee01e0` (`https://kv-depath-2fee01e0.vault.azure.net/`) | Globally unique (3–24 alphanumeric/hyphen chars); Azure RBAC enabled (`Key Vault Secrets User`) |
| **Key Vault Secret Name** | `paysim-api-key` | Stores the API key read by Fabric via `notebookutils.credentials.getSecret` (`S0-07`) |
| **Container Image Location** | `ghcr.io/jjaforrest/paysim-api:v1` | Public pull from GitHub Container Registry (no registry credentials required) |
| **Compute Hosting** | Azure Container App `ca-paysim-api` in environment `cae-paysim-mock` | Ingress enabled on port `8000`, external traffic allowed, `minReplicas=1`, `maxReplicas=1` |
| **Mock API Base URL** | `https://ca-paysim-api.kindsand-c066c1cc.eastus.azurecontainerapps.io` | Public HTTPS endpoint; `/health` (unauthenticated) and `/v1/meta` (`200` with `X-API-Key`, `401` without; gzip verified in `S0-07`) |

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
- **Git Integration Route:** Fabric Workspace (`Git folder: /notebooks`) -> Azure DevOps (`gate/g0-setup`) -> Azure Pipeline mirror (`azure-pipelines.yml`) -> GitHub (`jjaforrest/<repo>`, branch `gate/g0-setup`)
- **Fabric Environment Item:** `env-gx-core` (`notebooks/env-gx-core.Environment`)
- **Pinned Tool Versions (`S0-04` / `requirements.txt`):**
  - `great-expectations==1.25.0` (GX Core)
  - `<PINNED_FASTAPI_VERSION>` *(copy exact `fastapi==...` and `uvicorn==...` versions from `requirements.txt`)*
- **Committed Setup Notebooks:**
  - `notebooks/nb_git_sync_test.Notebook` (`S0-03`)
  - `notebooks/nb_gx_validation_test.Notebook` (`S0-04`)
  - `notebooks/nb_g0_api_smoke_test.Notebook` (`S0-07`)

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