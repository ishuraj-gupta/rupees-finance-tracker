# Rupees Finance Tracker — Comprehensive Local Audit & Remediation Report (Dec 2026)

**Execution Mode:** LOCAL ONLY — **NO `git push`**, **NO production deployment**, **NO production database modifications**.  
**Branch:** `audit/comprehensive-dec-2026` (branched locally from `main` at `09dfc60`).  
**Date:** 2026-12-26

---

## A. Executive Summary

- **Baseline Suite:** `41 passed in 30.41s` (`pip-audit`: `No known vulnerabilities found`).
- **Post-Remediation Suite:** `51 passed in 20.14s` (`0` failed, `0` skipped), `node --check static/js/dashboard.js` passed (`JS_SYNTAX_OK`).
- **Major Risks Identified & Remediated Locally:**
  1. Case-sensitive email uniqueness in SQLite & missing `IntegrityError` handling across concurrent registrations.
  2. Google OAuth account-linking hijacking risks (`email_verified` checking `is False` instead of `is not True`, `/userinfo` fallback bypassing `id_token` nonce, missing `google_sub` mismatch guard, and unverified pre-registered password survival).
  3. Cross-account offline cache and pending-transaction leakage (`rf_offline_snapshot_v1` and `rf_pending_transactions_v1` were global browser keys shared across accounts and not cleared on logout).
  4. `register_start` overwriting another pending user's email on username collision and deleting existing pending rows on OTP cooldown.
  5. Rate-limit & audit-log IP spoofing via leftmost `X-Forwarded-For` header instead of `ProxyFix`-resolved `request.remote_addr`.
  6. Production `SECRET_KEY` minimum strength check (`< 16` -> `< 32` chars) and missing `CRITICAL` warning when running production with ephemeral SQLite.
  7. PostgreSQL incompatibility (`DATETIME` vs `TIMESTAMP WITH TIME ZONE`) in migration `007`.
  8. Missing amount/currency checks on Razorpay `payment.captured` and Stripe `checkout.session.completed` webhooks.
  9. `/api/clear` misleading message (`"All data cleared"` when only transactions are deleted) and missing audit log.
  10. Raw exception messages returned to clients and non-finite inputs accepted before `to_decimal` in `ai_budget_service.py`.
  11. Synchronous import-time Argon2id dummy hash generation and redundant `db.create_all()` on warm boots slowing cold/warm startup.
- **Verdict:** **CONDITIONALLY READY** — All local code remediations and 51 automated tests pass, but external production requirements remain outside local scope (durable PostgreSQL via `DATABASE_URL` + `REDIS_URL` for multi-worker production, verifying the `ADMIN_EMAIL` typo `ishurajgupta618@gamil.com`, Render plan cold starts on `plan: free`, and payment/AI/AA/email provider keys).

---

## B. Complete Findings Register

| ID | Severity | Affected File(s) | Root Cause / Evidence | Fix Implemented | Verification |
| --- | --- | --- | --- | --- | --- |
| FIND-001 | High | `db/migrations.py`, `services/auth_service.py`, `api/auth.py` | SQLite `UNIQUE` on `users.email` is case-sensitive; exact `filter_by(email=...)` used; no `IntegrityError` handling for races. | Added `normalize_email()`, `func.lower(User.email)` lookups, `IntegrityError` -> HTTP `409 EMAIL_EXISTS`, and non-destructive migration `009_unique_normalized_email_index` (skips & warns if duplicates exist). | `test_unique_normalized_email_across_case_whitespace_and_db_index`, `test_migration_009_preserves_existing_duplicate_emails_without_deleting` — **PASS** |
| FIND-002 | High | `api/auth.py`, `services/auth_service.py` | `email_verified is False` allowed missing/`None`; `/userinfo` fallback bypassed `id_token` nonce; different `google_sub` with same email could log in; pre-registered unverified password remained active. | Require `id_token` and `email_verified is True`; block mismatched `google_sub` (`GOOGLE_ACCOUNT_MISMATCH`); rotate password hash & bump `session_version` when claiming an unverified/inactive account, logging `GOOGLE_CLAIMED_UNVERIFIED_ACCOUNT`. | `test_google_oauth_strict_verification_linking_and_hijack_defense` — **PASS** |
| FIND-003 | High | `static/js/dashboard.js` | Global `rf_offline_snapshot_v1` and `rf_pending_transactions_v1` keys could leak cached data or flush pending transactions across different users; logout did not clear cached snapshot. | Namespaced storage per user (`rf_offline_snapshot_v2_${uid}`, `rf_pending_transactions_v2_${uid}`), stamped `owner_user_id`, purged legacy `rf_offline_snapshot_v1`, and cleared active user's read snapshot on logout. | `test_offline_storage_is_user_namespaced_in_dashboard_js`, `node --check static/js/dashboard.js` — **PASS** |
| FIND-004 | High | `services/auth_service.py` | `register_start` matched `existing_email or existing_uname`, allowing username collision to overwrite another pending user's email, and deleted existing pending rows on OTP cooldown (`429`). | Separated email and username conflict checks (`409`); tracked `created_new` so existing pending records are preserved on cooldown/send failure. | `test_register_start_preserves_pending_account_on_cooldown_and_collision` — **PASS** |
| FIND-005 | High | `core/security.py`, `core/audit.py`, `services/auth_service.py` | Reading `X-Forwarded-For.split(',')[0]` lets clients spoof leftmost IP to bypass rate limits and falsify audit log IPs behind `ProxyFix(x_for=1)`. | Switched IP extraction to `ProxyFix`-resolved `request.remote_addr`. | `test_rate_limit_ignores_spoofed_xff_header` — **PASS** |
| FIND-006 | High | `finance_app/__init__.py`, `db/database.py` | Production guard allowed 16-char `SECRET_KEY`; SQLite fallback in production emitted no warning about ephemeral Render storage. | Strengthened `SECRET_KEY` minimum to `>= 32` chars; logged `CRITICAL` warning when production runs on SQLite without `DATABASE_URL`. | `test_production_secret_key_length_and_sqlite_warning` — **PASS** |
| FIND-007 | Medium | `db/migrations.py` | Migration `007` used SQLite-only `DATETIME` DDL in `ALTER TABLE`, incompatible with PostgreSQL upgrades from `006`. | Made DDL dialect-aware (`TIMESTAMP WITH TIME ZONE` on PostgreSQL, `DATETIME` on SQLite). | Code review & migration tests — **PASS** |
| FIND-008 | Medium | `services/payment_service.py` | Razorpay `payment.captured` and Stripe `checkout.session.completed` webhooks did not validate amount/currency against stored `Payment`; raw exceptions returned to clients. | Added strict amount/currency checks with `PAYMENT_AMOUNT_MISMATCH` / `PAYMENT_CURRENCY_MISMATCH` audit logs; sanitized client error messages. | `test_webhook_rejects_amount_and_currency_mismatch` — **PASS** |
| FIND-009 | Medium | `services/transaction_service.py` | `/api/clear` deleted only `Transaction` rows while returning `"All data cleared"` without audit logging; raw `str(e)` returned on save failure. | Updated message to explicitly state budgets/AI plans/settings are preserved, added `deleted_transactions` count and `TRANSACTIONS_CLEARED` audit log, and sanitized DB errors. | `test_clear_endpoint_scoped_preserves_budgets_and_logs_audit` — **PASS** |
| FIND-010 | Medium | `services/ai_budget_service.py`, `api/admin.py` | `generate_plan` parsed floats before `to_decimal`; raw exceptions returned; `api_admin_set_subscription` lacked `@require_recent_auth(15)`; `api_admin_audit_logs` ignored `limit`. | Validated inputs via `to_decimal`, sanitized AI provider error text, added `@require_recent_auth(15)` to subscription override, and bounded `limit` `[1, 200]` on audit logs. | Full pytest suite — **PASS** |
| FIND-011 | Medium | `core/security.py`, `db/migrations.py` | Import-time `ARGON2_HASHER.hash(...)` added CPU/RAM cost on every boot; `db.create_all()` ran on every warm boot. | Lazily initialized `DUMMY_ARGON2_HASH` behind a lock; skipped `db.create_all()` when all migrations are already recorded in `schema_migrations`. | Local benchmark: warm `create_app` `40.58 ms` — **PASS** |
| FIND-012 | High (Open — External/Config) | `finance_app/config.py:25`, `render.yaml` | Default `ADMIN_EMAIL` has typo `ishurajgupta618@gamil.com` (preserved verbatim so existing tests/behavior aren't altered silently). `render.yaml` uses `plan: free` without managed PostgreSQL (`DATABASE_URL`) or `REDIS_URL`. | Documented only (no live infrastructure or unapproved config changes made). | **PENDING USER ACTION** |

---

## C. Files Changed

- **Modified:** `api/admin.py`, `api/auth.py`, `core/audit.py`, `core/security.py`, `db/database.py`, `db/migrations.py`, `finance_app/__init__.py`, `services/ai_budget_service.py`, `services/auth_service.py`, `services/payment_service.py`, `services/transaction_service.py`, `static/js/dashboard.js` (`12 files, +277/-88 lines`).
- **Created:** `tests/test_audit_remediation.py`, `docs/AUDIT_REPORT_DEC_2026.md`.

---

## D. Database & Persistence Report

- **Read-only local DB inspection:**
  - `user_data/rupees_finance.db`: `1` user, `0` duplicate normalized emails, `0` non-normalized emails, `1` transaction, migrations `001`–`007` applied (`008` & `009` apply automatically on startup).
  - `./rupees_finance.db` (stale root DB): `1` user, `1` transaction, legacy migration marker `001_saas_schema` (left untouched).
- **Persistence & Backup Verification:** Verified transactions & budgets survive logout, re-login, and full Flask app restart; verified online SQLite backup API + `PRAGMA integrity_check == 'ok'` on an isolated temp copy (`test_persistence_across_logout_restart_and_isolated_backup_restore`).
- **Production Persistence Risk:** `render.yaml` specifies `plan: free` with no `databases:` block and no persistent disk. If `DATABASE_URL` is not configured in Render environment variables, Render's ephemeral filesystem resets SQLite on redeploy.

---

## E. Security & Payment Report

- **Zero-trust auth preserved:** Argon2id (`time_cost=3, memory_cost=65536, parallelism=4`), 5-char single-use SVG CAPTCHA, PKCE S256 + nonce Google OAuth, HttpOnly/SameSite/Secure cookies + CSRF double-submit, refresh-token rotation + replay revocation, Admin TOTP MFA, OTP-verified email change, and Google registration initial password setup (`/set-password` strictly 5 criteria, no trimming, single-use atomic flag).
- **Dependency scan:** `pip_audit -r requirements.txt --desc` reported `No known vulnerabilities found`.
- **Secret scan:** `git grep` across tracked files found no hardcoded API keys (`AIza`, `sk_live_`, `rzp_live_`, `GOCSPX-`, `re_`, `SG.`).
- **Payments:** Webhook HMAC signature verification, idempotency (`webhook_events`), refund/cancellation handlers, and newly added amount/currency mismatch checks verified locally.

---

## F. Local Startup & Concurrency Measurements

Run locally in an isolated temporary SQLite environment (NOT against production):

| Metric | Measurement |
| --- | --- |
| Module import time | `348.75 ms` |
| Cold `create_app()` (new DB + migrations `001`–`009`) | `754.75 ms` |
| Warm `create_app()` (existing DB, migrations skipped) | `40.58 ms` |
| `GET /health` (100 reqs, 20 threads) | `640.4 rps`, `0` errors, `p50=3.43ms`, `p95=70.35ms`, `p99=90.80ms` |
| `GET /` (100 reqs, 20 threads) | `379.6 rps`, `0` errors, `p50=29.67ms`, `p95=151.07ms`, `p99=157.11ms` |
| `GET /health` (300 reqs, 20 threads) | `1477.1 rps`, `0` errors, `p50=4.79ms`, `p95=34.59ms`, `p99=128.92ms` |

> Note: Render Free tier services spin down after inactivity; cold-start wake-up screens are an infrastructure characteristic of `plan: free` that application code cannot eliminate. Always-on performance requires upgrading Render's plan (not performed here).

---

## G. Test Results Summary

| Command | Result |
| --- | --- |
| `python -m pytest -v` (baseline) | `41 passed in 30.41s` |
| `python -m pytest -v` (post-remediation) | `51 passed in 20.14s` (`0` failed, `0` skipped) |
| `python -m pip_audit -r requirements.txt --desc` | `No known vulnerabilities found` |
| `node --check static/js/dashboard.js` | `JS_SYNTAX_OK` |

---

## H. Remaining External / Operational Items (Not Modified Locally)

1. Confirm live Render `DATABASE_URL` points to managed PostgreSQL (not ephemeral SQLite).
2. Confirm `ADMIN_EMAIL` spelling (`ishurajgupta618@gamil.com` vs `gmail.com`) via Render env vars.
3. Configure `FIELD_ENCRYPTION_KEY` (dedicated 32-byte key separate from `SECRET_KEY`) and `REDIS_URL` before scaling above 1 worker.
4. Keep `SECRET_KEY` `>= 32` chars in Render production env vars (new startup guard enforces this).
5. Full multi-user browser E2E, Android runtime device testing, and 100–10,000 VU staging load testing require a live staging environment (not run against production).
6. Note that `db/models.py` still uses `db.Float` for some legacy monetary columns (`transactions.amount`, `budgets.total_budget`), though all calculations use `decimal.Decimal` (`ROUND_HALF_UP`). Migrating column types to `Numeric(18, 2)` is deferred as a controlled PostgreSQL migration task.
7. **Git/Deployment confirmation:** All changes remain **local only** on branch `audit/comprehensive-dec-2026`. No `git push` and no Render deployment were performed.
