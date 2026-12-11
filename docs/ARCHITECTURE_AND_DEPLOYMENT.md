# Rupees Finance Tracker — Architecture, Migrations & Integrations Guide

## 1. Database & Safe Migrations (`db/`)
- **Models**: Defined in `db/models.py` (`users`, `roles`, `subscription_plans`, `feature_entitlements`, `user_subscriptions`, `payments`, `webhook_events`, `transactions`, `budgets`, `ai_budget_plans`, `financial_consents`, `financial_accounts`, `synced_transactions`, `sync_logs`, `audit_logs`, `password_reset_tokens`, `email_otp_challenges`, `schema_migrations`).
- **Default Storage**: Uses SQLite at `USER_DATA_DIR/rupees_finance.db` locally (with WAL mode) or `DATABASE_URL` (PostgreSQL with connection pooling recommended in production).
- **Versioned Migrations**: `db/migrations.py` runs idempotently at startup (`001`–`006`), importing legacy `users.json` and `user_data/*` files non-destructively without deleting source records.

## 1B. Authentication, Email OTP & Privacy Controls
- **Google Sign-In (OAuth 2.0)**: Set `GOOGLE_OAUTH_CLIENT_ID` and `GOOGLE_OAUTH_CLIENT_SECRET` with authorized redirect `https://<your-domain>/api/auth/google/callback`.
- **Email OTP Verification & Password Recovery**: Set `RESEND_API_KEY` (or `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM`). With `EMAIL_OTP_MODE=auto`, OTP verification activates automatically once credentials are present and fails closed (`503`) otherwise.
- **Data Privacy & Deletion**: Full user data export via `GET /api/privacy/export` and self-service deletion at `POST /api/account/delete` (supporting password or `DELETE` confirmation for Google OAuth accounts).

## 2. Subscription Plans & Entitlements
| Plan | Price | Key Entitlements |
| --- | --- | --- |
| Free | $0/month | Manual income/expense tracking (add/edit/delete), analytics, reports, JSON export, currency converter, loan EMI & affordability, basic monthly budgeting |
| Pro AI Planner | $6/month | All Free features + AI Daily, Weekly, and Monthly Budget Planner & personalized insights |
| Premium Automation | $19/month | All Free & Pro features + RBI Account Aggregator consent & automated transaction synchronization architecture |

All feature checks are enforced server-side via `services/entitlement_service.py` (`@require_feature`, `@require_admin`).

## 3. Payment Gateway Configuration
- **Razorpay (India)**: Set `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, and `RAZORPAY_WEBHOOK_SECRET`. Checkout creates orders via `/api/subscription/checkout`; `/api/subscription/verify-razorpay` verifies HMAC-SHA256 signatures; `/api/webhooks/razorpay` verifies `X-Razorpay-Signature` and enforces idempotency via `webhook_events`.
- **Stripe (International USD)**: Set `STRIPE_SECRET_KEY`, `STRIPE_PUBLISHABLE_KEY`, and `STRIPE_WEBHOOK_SECRET`. `/api/webhooks/stripe` verifies `Stripe-Signature` using `stripe.Webhook.construct_event`.

## 4. AI Budget Planner Configuration
- Set `AI_PROVIDER` (`gemini` or `openai`), `AI_MODEL`, and `GEMINI_API_KEY` or `OPENAI_API_KEY`.
- Strict scope: daily/weekly/monthly budgeting only (excludes loan/EMI management, never fabricates transactions, never modifies actual ledger transactions automatically).

## 5. RBI Account Aggregator (AA) Integration
- Implemented via `AAProviderBase` (`SetuAAProvider`, `FinvuAAProvider`) in `services/aa_integration_service.py`.
- Requires RBI-licensed NBFC-AA TSP / FIU onboarding (`AA_BASE_URL`, `AA_CLIENT_ID`, `AA_CLIENT_SECRET`).
- Tokens are encrypted with Fernet (`FIELD_ENCRYPTION_KEY` / `SECRET_KEY`). Requests containing `upi_pin`, `password`, `cvv`, or `otp` are rejected (`400`).

## 6. Administrator Configuration
- Default configured `ADMIN_EMAIL` is `ishurajgupta618@gamil.com` (preserved verbatim; verify spelling via `ADMIN_EMAIL` or `ADMIN_EMAILS` env vars before production deployment).
- Admin role grants unrestricted entitlement across all Free, Pro, Premium, and Admin features without purchasing a subscription.
