# BACKUP AND DISASTER RECOVERY PLAN — RUPEES FINANCE TRACKER

**Date:** 2026-12-28  
**Scope:** Application Database, Statutory Accounting Records, Retention Policies, Legal Holds, and Recovery Procedures

---

## 1. Current Storage & Persistence Baseline

- **Local / Development:** SQLite (`user_data/rupees_finance.db`) in WAL mode (`PRAGMA foreign_keys=ON`, `busy_timeout=5000`).
- **Production Requirement:** Render's Free Web Service filesystem is **ephemeral** (wiped on every redeploy/restart). Production **must** use managed PostgreSQL via `DATABASE_URL` with automated daily snapshots.
- **Built-in Retention & Governance (`services/retention_service.py`, `db/models.py`):**
  - `RetentionPolicy`, `LegalHold`, `BackupRecord`, `AdminExportArtifact`, `DeletedAccountTombstone`, `RetainedAccountingRecord`, `RetentionCleanupRun`.
  - Default retention targets:
    - Raw analytics events: **90 days**
    - Admin audit logs / security history: **730 days (2 years)**
    - Temporary admin exports: **24 hours**
    - Temporary support-access grants: **max 30 minutes**
    - Rolling backups: **35 days** (`BACKUP_RETENTION_DAYS=35`)
  - **Sole-Backup Protection:** Retention cleanup refuses to expire/delete the last remaining active backup.
  - **Deletion Tombstones:** Account deletions record `DeletedAccountTombstone` (`public_id`, `email_hash`) and anonymize statutory payment records into `RetainedAccountingRecord` so restoring an older backup can re-apply user deletion requests without losing tax/accounting compliance.

---

## 2. Backup Strategy (Managed PostgreSQL)

1. **Automated Daily Snapshots:** Enable Render PostgreSQL daily automated backups (retained ≥35 days) plus point-in-time recovery (PITR) if on a paid PostgreSQL tier.
2. **Encrypted Off-Site Logical Dumps (Weekly / Pre-Migration):**
   ```bash
   pg_dump "$DATABASE_URL" --format=custom --no-owner --no-acl -f "rupees_backup_$(date -u +%Y%m%dT%H%M%SZ).dump"
   sha256sum rupees_backup_*.dump > rupees_backup.sha256
   ```
   - Encrypt backup artifacts at rest (AES-256 / GPG / cloud KMS) before storing off-host.
   - Register backup metadata in `/admin` → **Retention & Backups** (`POST /api/admin/retention/backups`) so the 35-day lifecycle and sole-backup protection are tracked.
3. **Never Commit Backups to Git:** Keep all `.dump`, `.sql`, and `.db` files strictly outside version control.

---

## 3. SQLite → PostgreSQL Migration Plan (Pre-Production Cutover)

1. **Freeze & Backup:** Announce brief maintenance window; back up existing SQLite DB (`sqlite3 rupees_finance.db ".backup 'pre_pg_backup.db'"`) and verify SHA-256 checksum.
2. **Staging Dry-Run:**
   - Provision staging PostgreSQL instance.
   - Boot app once with `DATABASE_URL=<staging_pg_url>` so `run_migrations(app)` creates schema up to `012_tx_idempotency_and_integrity`.
   - Load data preserving primary keys and reset PostgreSQL `SERIAL` sequences (`setval(pg_get_serial_sequence(...), MAX(id))`).
3. **Data Integrity Verification:**
   - Compare row counts per table (`users`, `transactions`, `budgets`, `user_subscriptions`, `payments`, `audit_logs`).
   - Verify per-user `SUM(amount)` for income and expenses matches source SQLite DB to the paisa.
4. **Cutover & Rollback:**
   - Set `DATABASE_URL` in Render Environment and redeploy.
   - Verify `/health` (`{"database":"connected","status":"ok"}`) and spot-check login + dashboard totals.
   - Retain `pre_pg_backup.db` for 35 days as an immutable rollback snapshot.

---

## 4. Disaster Recovery (DR) Objectives & Restoration Runbook

| Metric | Target |
|---|---|
| **RPO (Recovery Point Objective)** | ≤ 24 hours (daily PostgreSQL snapshot; ≤ 5 minutes with PITR) |
| **RTO (Recovery Time Objective)** | ≤ 60 minutes (restore DB + redeploy Render service) |

### Restoration Steps
1. **Contain Incident:** If active corruption or compromise is suspected, place a **Legal Hold** in `/admin` (`POST /api/admin/retention/legal-holds`) to freeze retention cleanup jobs, and rotate compromised secrets (`SECRET_KEY`, `FIELD_ENCRYPTION_KEY`, provider API keys).
2. **Restore Database to Isolated Target:**
   ```bash
   pg_restore --clean --if-exists --no-owner --no-acl -d "$NEW_DATABASE_URL" rupees_backup_<timestamp>.dump
   ```
3. **Verify Schema & Reapply Deletions:**
   - Run app startup (`run_migrations`) against restored DB to ensure schema parity (`012_tx_idempotency_and_integrity`).
   - Check `DeletedAccountTombstone` records and verify any accounts deleted *after* the backup timestamp are re-purged (`POST /api/admin/retention/cleanup` / tombstones check) so deleted users are never resurrected by a restore.
4. **Switch Traffic & Verify:**
   - Point `DATABASE_URL` to the restored PostgreSQL instance, redeploy Render service, and confirm `/health`, authentication, and sample ledger totals.
5. **Quarterly DR Drill:** Test full `pg_restore` into a temporary staging database at least once per quarter and log results in `RetentionCleanupRun` / ops log.
