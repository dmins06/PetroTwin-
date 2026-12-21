# PetroTwin Staging Readiness Checklist (Model Artifact Distribution)

This guide prepares an isolated **Staging** environment for verifying **TiDB Cloud (`006`/`007`)**, **Cloudflare R2 Artifact Store**, and **Render Staging cold-start & rollback** without ever touching Production.

> **Hard Safety Rule**: Never source or reuse Production `.env`. All staging commands require `APP_ENV=staging`, `PETROTWIN_STAGING_CONFIRMED=true`, and **exact allowlists** (`PETROTWIN_STAGING_ALLOWED_DB_HOSTS`, `PETROTWIN_STAGING_ALLOWED_DB_NAMES`, `PETROTWIN_STAGING_ALLOWED_ARTIFACT_BUCKETS`, `PETROTWIN_STAGING_ALLOWED_R2_ACCOUNT_IDS`, `PETROTWIN_STAGING_ALLOWED_RENDER_HOSTS`) — substring matching alone is NEVER trusted.

---

## 1. Provisioning Checklist

### A. TiDB Cloud Staging
- [ ] Create an isolated database (`petrotwin_staging`) or dedicated TiDB Serverless staging cluster.
- [ ] Create a least-privilege staging SQL user scoped ONLY to `petrotwin_staging`.
- [ ] Confirm strict TLS (`PETROTWIN_DB_SSL=true`, `PETROTWIN_DB_SSL_CA=/etc/ssl/certs/ca-certificates.crt`).
- [ ] Set exact allowlists `PETROTWIN_STAGING_ALLOWED_DB_HOSTS` and `PETROTWIN_STAGING_ALLOWED_DB_NAMES`.

### B. Cloudflare R2 Staging
- [ ] Create a dedicated staging bucket (`petrotwin-models-staging`). Sharing the same Cloudflare account ID as Production is permitted **only** when using a separate staging bucket that is not the Production bucket and matches `PETROTWIN_STAGING_ALLOWED_ARTIFACT_BUCKETS` exactly.
- [ ] Create a **dedicated R2 API Token** with **Object Read & Write** permissions scoped **ONLY to `petrotwin-models-staging`** — **never** reuse a Production or account-wide token. *(Important: application code cannot inspect or verify R2 API token permissions; bucket-scoped token isolation must be enforced manually in Cloudflare R2.)*
- [ ] Set `PETROTWIN_ARTIFACT_ENDPOINT_URL=https://<account_id>.r2.cloudflarestorage.com` (HTTPS only) and `PETROTWIN_ARTIFACT_REGION=auto`.
- [ ] Set exact allowlists `PETROTWIN_STAGING_ALLOWED_ARTIFACT_BUCKETS` and `PETROTWIN_STAGING_ALLOWED_R2_ACCOUNT_IDS`.
- [ ] Confirm `PETROTWIN_ARTIFACT_PREFIX=models` (smoke test writes/deletes ONLY the exact object created in its current run under `models/_smoke_test/smoke-test-<run_token>/`).

### C. Render Staging Service
- [ ] Deploy a separate Staging web service from branch `feature/e2e-automation-completion` (`autoDeploy: false`, `require_human_approval: true` untouched).
- [ ] Configure Staging env vars (`PETROTWIN_DB_*` pointing to `petrotwin_staging`, `PETROTWIN_ARTIFACT_*` pointing to `petrotwin-models-staging`).
- [ ] Set `PETROTWIN_STAGING_API_URL` (HTTPS only) and exact host allowlist `PETROTWIN_STAGING_ALLOWED_RENDER_HOSTS`.

---

## 2. Isolated Staging Shell Setup (Never Read Production `.env`)

Copy [`.env.staging.example`](../.env.staging.example) to a private local file (e.g. `.env.staging`, kept untracked by git) or export variables directly in a dedicated staging shell:

```bash
set -a
source .env.staging
set +a
```

---

## 3. Verification Execution Order

```bash
# Step 1: Secret-free preflight guard (must exit 0 with overall_status=READY_FOR_STAGING_VERIFICATION)
PYTHONPATH=.:src /usr/bin/python3.13 -m petrotwin.monitoring.staging_guard

# Step 2: TiDB Staging migration dry-run & apply (runs independently without R2 credentials)
PYTHONPATH=.:src /usr/bin/python3.13 -m petrotwin.db.migrations --require-staging --dry-run
PYTHONPATH=.:src /usr/bin/python3.13 -m petrotwin.db.migrations --require-staging

# Step 3: Cloudflare R2 Staging smoke test (runs independently without DB credentials)
# Uploads, downloads, verifies SHA-256, and deletes ONLY under <prefix>/_smoke_test/
PYTHONPATH=.:src /usr/bin/python3.13 scripts/smoke_test_artifact_store.py

# Step 4: Render Staging cold-start health & readiness verification
curl -fsS "$PETROTWIN_STAGING_API_URL/health"
curl -fsS "$PETROTWIN_STAGING_API_URL/ready"
```
