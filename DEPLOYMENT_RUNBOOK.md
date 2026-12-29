# DEPLOYMENT RUNBOOK — RUPEES FINANCE TRACKER

**Target Platform:** Render Web Service (`srv-dc827rh7lnhs738mnam0`)  
**Repository:** `https://github.com/ishuraj-gupta/rupees-finance-tracker.git` (`main`)  
**Runtime Config:** `render.yaml` (`gunicorn --bind 0.0.0.0:$PORT --workers 1 --threads 8 main:app`, health check `/health`)

---

## 1. Pre-Deployment Verification (Local)

Run before every commit/push:

```powershell
# 1. Run full automated test suite
python -m pytest -v

# 2. Check Python & JS syntax on modified files
python -m py_compile main.py finance_app/__init__.py finance_app/main.py finance_app/config.py
node --check static/js/dashboard.js

# 3. Run dependency vulnerability audit (matches GitHub Actions CI)
python -m pip_audit -r requirements.txt --desc --ignore-vuln CVE-2026-137940

# 4. Verify git status only stages intended source/test/doc files
git status --short
```

*(Never commit `.env`, `*.db`, `users.json`, `user_data/`, or local marketing deliverables.)*

---

## 2. Environment Variables Reference (Render Dashboard → Environment)

### Required for Production
| Variable | Purpose |
|---|---|
| `ENVIRONMENT` | `production` (set in `render.yaml`; activates strict security guards & `Secure` cookies) |
| `SECRET_KEY` | ≥32-char random secret for JWTs, Flask sessions, CSRF, and HMAC digests |
| `SESSION_COOKIE_SECURE` | `true` |
| `DATABASE_URL` | Managed PostgreSQL connection string (`postgresql://...`) for durable persistence |
| `SITE_URL` | `https://rupees-finance-tracker.onrender.com` |
| `OWNER_EMAIL` | Single owner email authorized for `/admin` |
| `OWNER_USER_ID` | Optional `public_id` pinning for `/admin` |
| `FIELD_ENCRYPTION_KEY` | Dedicated secret for Fernet encryption of TOTP MFA secrets & AA tokens |

### Required When Scaling (`WEB_CONCURRENCY > 1`)
| Variable | Purpose |
|---|---|
| `REDIS_URL` | Shared Redis for single-use CAPTCHA replay protection, rate limiting, OAuth state, and `setup_token` |

### Integration Credentials (Enable Features as Needed)
- **Google OAuth:** `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`, `GOOGLE_REDIRECT_URI_ALLOWLIST`
- **Email OTP:** `EMAIL_PROVIDER` (`resend` \| `sendgrid` \| `smtp`), `EMAIL_FROM_ADDRESS`, plus `RESEND_API_KEY` / `SENDGRID_API_KEY` / `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`
- **Payments:** `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET`, `STRIPE_SECRET_KEY`, `STRIPE_PUBLISHABLE_KEY`, `STRIPE_WEBHOOK_SECRET`, `GOOGLE_PLAY_SERVICE_ACCOUNT_JSON`
- **AI Planner:** `AI_PROVIDER` (`gemini` \| `openai`), `AI_MODEL`, `GEMINI_API_KEY` / `OPENAI_API_KEY`

---

## 3. Standard Deployment Procedure

1. **Commit & Push to `main`:**
   ```powershell
   git add <intended-files>
   git commit -m "<clear commit message>"
   git -c http.sslBackend=openssl push origin main
   ```
   *(On Windows PowerShell, use `-c http.sslBackend=openssl` if `schannel` hits `SEC_E_UNTRUSTED_ROOT`; never set `http.sslVerify=false`.)*
2. **Verify GitHub Actions CI:**
   - Open `https://github.com/ishuraj-gupta/rupees-finance-tracker/actions` and confirm **Security & CI Pipeline** passes.
3. **Trigger & Monitor Render Deploy:**
   - Open `https://dashboard.render.com/web/srv-dc827rh7lnhs738mnam0/deploys`.
   - Click **Manual Deploy → Deploy latest commit** if Render did not auto-start a build for the pushed SHA.
   - Wait until the deploy logs report `Deploy succeeded` and status turns **Live**.
   - Startup automatically runs `init_db(app)` → `run_migrations(app)` idempotently up to migration `012_tx_idempotency_and_integrity`.

---

## 4. Post-Deployment Smoke Checks

1. `GET https://rupees-finance-tracker.onrender.com/health` → HTTP `200`, `{"database":"connected","status":"ok"}`.
2. `GET https://rupees-finance-tracker.onrender.com/login` → HTTP `200`, `0` console errors, CAPTCHA SVG loads cleanly.
3. `GET https://rupees-finance-tracker.onrender.com/set-password` (logged out) → `302` redirect to `/login`.
4. `GET https://rupees-finance-tracker.onrender.com/admin` (logged out / non-owner) → redirect to `/login` or HTTP `403`.

---

## 5. Rollback Procedure

1. **Code Rollback (Fastest):** In Render Dashboard → **Deploys**, locate the previous known-good **Live** deploy (e.g. `dep-dcp755lckfvc73at5bl0`) and click **Rollback to this deploy** (or `git revert <bad-sha>` and redeploy).
2. **Database Migration Rollback (Only if schema issue):** Review `db/migrations.py` (`downgrade_last_migration()` only rolls back migration marker; take a fresh DB snapshot before any schema alteration).
