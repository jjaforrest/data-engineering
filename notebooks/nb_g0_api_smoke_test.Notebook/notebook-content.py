# Fabric notebook source

# METADATA ********************

# META {
# META   "kernel_info": {
# META     "name": "synapse_pyspark"
# META   },
# META   "dependencies": {}
# META }

# CELL ********************

# Call GET /v1/meta without key (401 Response + Gzip Check)

req_unauth = urllib.request.Request(
    meta_url,
    headers={
        "Accept-Encoding": "gzip",
        "Accept": "application/json",
    },
    method="GET",
)

try:
    with urllib.request.urlopen(req_unauth, timeout=60) as resp:
        raise AssertionError(f"Expected 401 Unauthorized, but got HTTP {resp.status}")
except urllib.error.HTTPError as err:
    status_401 = err.code
    headers_401 = dict(err.headers.items())
    err_encoding = headers_401.get("Content-Encoding", "")
    print(f"Unauthenticated GET /v1/meta -> HTTP {status_401}")
    print(f"Content-Encoding header: {err_encoding!r}")
    assert status_401 == 401, f"Expected 401, got {status_401}"

# METADATA ********************

# META {
# META   "language": "python",
# META   "language_group": "synapse_pyspark"
# META }

# CELL ********************

# Call GET /v1/meta with key (200 Response + Cold Start > 60s + Gzip Check)

meta_url = f"{API_BASE_URL.rstrip('/')}/v1/meta"

req_auth = urllib.request.Request(
    meta_url,
    headers={
        "X-API-Key": api_key,
        "Accept-Encoding": "gzip",
        "Accept": "application/json",
    },
    method="GET",
)

# First request uses timeout >= 60s to absorb Container App / App Service cold start
with urllib.request.urlopen(req_auth, timeout=90) as resp:
    status_200 = resp.status
    content_encoding = resp.headers.get("Content-Encoding", "")
    raw_bytes = resp.read()

print(f"Authenticated GET /v1/meta -> HTTP {status_200}")
print(f"Content-Encoding header: {content_encoding!r}")
print(f"Compressed payload size: {len(raw_bytes)} bytes")

assert status_200 == 200, f"Expected 200, got {status_200}"
assert "gzip" in content_encoding.lower(), f"Expected gzip Content-Encoding, got {content_encoding!r}"

# METADATA ********************

# META {
# META   "language": "python",
# META   "language_group": "synapse_pyspark"
# META }

# CELL ********************

# Configure and Retrieve Secret Key Vault

import urllib.request
import urllib.error
import json

# Values found in Addendum
KEY_VAULT_URL = "https://kv-de-path-2fee01e0.vault.azure.net/"
SECRET_NAME = "paysim-api-key"
API_BASE_URL = "https://ca-paysim-api.orangemoss-4827bdde.eastus.azurecontainerapps.io"

# Fetch secret securely via Fabric notebookutils (never print or log `api_key`)
api_key = notebookutils.credentials.getSecret(KEY_VAULT_URL, SECRET_NAME)

assert isinstance(api_key, str) and len(api_key.strip()) > 0, "Secret retrieved is empty!"
print("Secret retrieved successfully (length:", len(api_key), "chars — value redacted).")


# METADATA ********************

# META {
# META   "language": "python",
# META   "language_group": "synapse_pyspark"
# META }
