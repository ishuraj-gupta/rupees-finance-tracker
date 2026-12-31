"""Versioned schema migrations and non-destructive legacy JSON import"""
import json
import os
import re
import secrets
from datetime import datetime, timezone
from sqlalchemy import inspect, text
from db.database import db
from db.models import (
    Budget,
    FeatureEntitlement,
    Role,
    SchemaMigration,
    SubscriptionPlan,
    Transaction,
    User,
    UserSubscription,
)

FEATURE_MATRIX = {
    'free': {
        'income_tracking': True,
        'expense_tracking': True,
        'transaction_management': True,
        'financial_analytics': True,
        'financial_reports': True,
        'currency_converter': True,
        'loan_emi_calculator': True,
        'loan_affordability': True,
        'basic_budget_planning': True,
        'ai_daily_planner': False,
        'ai_weekly_planner': False,
        'ai_monthly_planner': False,
        'ai_financial_insights': False,
        'automatic_transaction_tracking': False,
        'bank_synchronization': False,
        'supported_card_synchronization': False,
    },
    'pro': {
        'income_tracking': True,
        'expense_tracking': True,
        'transaction_management': True,
        'financial_analytics': True,
        'financial_reports': True,
        'currency_converter': True,
        'loan_emi_calculator': True,
        'loan_affordability': True,
        'basic_budget_planning': True,
        'ai_daily_planner': True,
        'ai_weekly_planner': True,
        'ai_monthly_planner': True,
        'ai_financial_insights': True,
        'automatic_transaction_tracking': False,
        'bank_synchronization': False,
        'supported_card_synchronization': False,
    },
    'premium': {
        'income_tracking': True,
        'expense_tracking': True,
        'transaction_management': True,
        'financial_analytics': True,
        'financial_reports': True,
        'currency_converter': True,
        'loan_emi_calculator': True,
        'loan_affordability': True,
        'basic_budget_planning': True,
        'ai_daily_planner': True,
        'ai_weekly_planner': True,
        'ai_monthly_planner': True,
        'ai_financial_insights': True,
        'automatic_transaction_tracking': True,
        'bank_synchronization': True,
        'supported_card_synchronization': True,
    },
}

PLAN_CATALOG = [
    {
        'id': 'free',
        'name': 'Free',
        'price_usd': 0,
        'price_inr_paise': 0,
        'billing_cycle': 'monthly',
        'description': 'Personal financial management with full manual tracking, analytics, calculators, and budgeting.',
    },
    {
        'id': 'pro',
        'name': 'Pro AI Planner',
        'price_usd': 6,
        'price_inr_paise': 49900,
        'billing_cycle': 'monthly',
        'description': 'Intelligent AI-powered daily, weekly, and monthly budgeting and personalized financial insights.',
    },
    {
        'id': 'premium',
        'name': 'Premium Automation',
        'price_usd': 19,
        'price_inr_paise': 159900,
        'billing_cycle': 'monthly',
        'description': 'Automated financial management with RBI Account Aggregator connectivity and AI budgeting.',
    },
]


def _parse_iso_dt(value):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return None


def _migration_001_seed_roles_and_plans(app):
    """Create baseline roles, subscription plans, and feature entitlements."""
    for role_name, desc in [('user', 'Standard SaaS user'), ('admin', 'System administrator with unrestricted entitlements')]:
        if not Role.query.filter_by(name=role_name).first():
            db.session.add(Role(name=role_name, description=desc))
    db.session.flush()

    for plan_data in PLAN_CATALOG:
        plan = db.session.get(SubscriptionPlan, plan_data['id'])
        if not plan:
            db.session.add(SubscriptionPlan(**plan_data, is_active=True))
    db.session.flush()

    for plan_id, features in FEATURE_MATRIX.items():
        for feature_key, enabled in features.items():
            ent = FeatureEntitlement.query.filter_by(plan_id=plan_id, feature_key=feature_key).first()
            if not ent:
                db.session.add(FeatureEntitlement(plan_id=plan_id, feature_key=feature_key, enabled=enabled))
            else:
                ent.enabled = enabled
    db.session.commit()


def _migration_002_import_legacy_json(app):
    """Non-destructively import existing users.json and user_data/*.json records into SQL."""
    users_file = app.config.get('USERS_FILE', 'users.json')
    data_dir = app.config.get('USER_DATA_DIR', 'user_data')
    admin_email = (app.config.get('ADMIN_EMAIL') or '').strip().lower()

    user_role = Role.query.filter_by(name='user').first()
    admin_role = Role.query.filter_by(name='admin').first()

    if not os.path.exists(users_file):
        return

    try:
        with open(users_file, 'r', encoding='utf-8') as f:
            content = f.read().strip()
            raw_users = json.loads(content) if content else {}
    except Exception:
        raw_users = {}

    if not isinstance(raw_users, dict):
        return

    inserted_tx = False
    for username, udata in raw_users.items():
        if not isinstance(udata, dict):
            continue
        email = (udata.get('email') or f'{username}@local.invalid').strip().lower()
        existing = User.query.filter((User.username == username) | (User.email == email)).first()
        if not existing:
            is_admin = bool(admin_email and email == admin_email)
            user = User(
                public_id=udata.get('id') or secrets.token_hex(8),
                username=username,
                email=email,
                password_hash=udata.get('password', ''),
                role_id=admin_role.id if is_admin else user_role.id,
                plan_selection_completed=True,
                onboarding_completed=True,
                created_at=_parse_iso_dt(udata.get('created_at')) or datetime.now(timezone.utc),
                last_login=_parse_iso_dt(udata.get('last_login')),
            )
            db.session.add(user)
            db.session.flush()
        else:
            user = existing

        # Ensure a default Free subscription exists
        if not UserSubscription.query.filter_by(user_id=user.id).first():
            db.session.add(UserSubscription(
                subscription_id=f"sub_{secrets.token_hex(10)}",
                user_id=user.id,
                plan_id='free',
                status='active',
                billing_cycle='monthly',
                payment_status='free',
                payment_provider='none',
            ))

        safe_key = re.sub(r'[^A-Za-z0-9_.-]', '_', str(username))
        fin_file = os.path.join(data_dir, f'{safe_key}_finance.json')
        if os.path.exists(fin_file):
            try:
                with open(fin_file, 'r', encoding='utf-8') as f:
                    fin_data = json.loads(f.read().strip() or '{}')
                for tx in fin_data.get('transactions', []):
                    tx_id = tx.get('id')
                    if tx_id and db.session.get(Transaction, tx_id):
                        continue
                    date_val = str(tx.get('date') or datetime.now(timezone.utc).strftime('%Y-%m-%d'))[:10]
                    db.session.add(Transaction(
                        id=tx_id if isinstance(tx_id, int) else None,
                        user_id=user.id,
                        type=tx.get('type', 'expense'),
                        amount=float(tx.get('amount', 0)),
                        category=str(tx.get('category', 'Other Expenses')),
                        date=date_val,
                        description=str(tx.get('description', '')),
                        month=str(tx.get('month') or date_val[:7]),
                        year=str(tx.get('year') or date_val[:4]),
                        currency=str(tx.get('currency', 'INR')),
                        gst_amount=tx.get('gst_amount'),
                        gst_rate=tx.get('gst_rate'),
                        source='manual',
                    ))
                    inserted_tx = True
            except Exception:
                pass

        bud_file = os.path.join(data_dir, f'{safe_key}_budgets.json')
        if os.path.exists(bud_file):
            try:
                with open(bud_file, 'r', encoding='utf-8') as f:
                    bud_data = json.loads(f.read().strip() or '{}')
                for month_year, binfo in bud_data.items():
                    if Budget.query.filter_by(user_id=user.id, month_year=month_year).first():
                        continue
                    cats = binfo.get('categories', {})
                    db.session.add(Budget(
                        user_id=user.id,
                        month_year=month_year,
                        categories_json=json.dumps(cats),
                        total_budget=float(binfo.get('total_budget', sum(cats.values()))),
                    ))
            except Exception:
                pass

    db.session.commit()
    if inserted_tx and db.engine.dialect.name == 'postgresql':
        db.session.execute(text(
            "SELECT setval(pg_get_serial_sequence('transactions', 'id'), COALESCE((SELECT MAX(id) FROM transactions), 1), true)"
        ))
        db.session.commit()


def _migration_003_add_plan_selection_completed(app):
    """Safely add plan_selection_completed to existing users table (defaulting existing users to True)."""
    inspector = inspect(db.engine)
    cols = {c['name'] for c in inspector.get_columns('users')}
    if 'plan_selection_completed' not in cols:
        db.session.execute(text('ALTER TABLE users ADD COLUMN plan_selection_completed BOOLEAN NOT NULL DEFAULT TRUE'))
        db.session.commit()


def _migration_004_add_transaction_client_request_id(app):
    """Add idempotency key column on transactions for offline mobile sync deduplication."""
    inspector = inspect(db.engine)
    cols = {c['name'] for c in inspector.get_columns('transactions')}
    if 'client_request_id' not in cols:
        db.session.execute(text('ALTER TABLE transactions ADD COLUMN client_request_id VARCHAR(64)'))
        db.session.commit()


def _migration_005_add_user_oauth_fields(app):
    """Add Google OAuth identity columns to existing users table cleanly."""
    inspector = inspect(db.engine)
    cols = {c['name'] for c in inspector.get_columns('users')}
    if 'auth_provider' not in cols:
        db.session.execute(text("ALTER TABLE users ADD COLUMN auth_provider VARCHAR(32) NOT NULL DEFAULT 'password'"))
    if 'google_sub' not in cols:
        db.session.execute(text('ALTER TABLE users ADD COLUMN google_sub VARCHAR(128)'))
    db.session.execute(text('CREATE UNIQUE INDEX IF NOT EXISTS ix_users_google_sub ON users (google_sub)'))
    db.session.commit()


def _migration_006_add_email_otp_support(app):
    """Add email_verified column on existing users table (defaulting migrated accounts to True)."""
    inspector = inspect(db.engine)
    cols = {c['name'] for c in inspector.get_columns('users')}
    if 'email_verified' not in cols:
        db.session.execute(text('ALTER TABLE users ADD COLUMN email_verified BOOLEAN NOT NULL DEFAULT TRUE'))
        db.session.commit()


def _migration_007_zero_trust_security_upgrade(app):
    """Safely add zero-trust session_version, lockout, MFA, and salted OTP columns."""
    inspector = inspect(db.engine)
    user_cols = {c['name'] for c in inspector.get_columns('users')}
    if 'is_active' not in user_cols:
        db.session.execute(text('ALTER TABLE users ADD COLUMN is_active BOOLEAN NOT NULL DEFAULT TRUE'))
    if 'session_version' not in user_cols:
        db.session.execute(text('ALTER TABLE users ADD COLUMN session_version INTEGER NOT NULL DEFAULT 1'))
    if 'failed_login_attempts' not in user_cols:
        db.session.execute(text('ALTER TABLE users ADD COLUMN failed_login_attempts INTEGER NOT NULL DEFAULT 0'))
    dt_type = 'TIMESTAMP WITH TIME ZONE' if db.engine.dialect.name == 'postgresql' else 'DATETIME'
    if 'locked_until' not in user_cols:
        db.session.execute(text(f'ALTER TABLE users ADD COLUMN locked_until {dt_type}'))
    if 'last_reauth_at' not in user_cols:
        db.session.execute(text(f'ALTER TABLE users ADD COLUMN last_reauth_at {dt_type}'))
    if 'mfa_enabled' not in user_cols:
        db.session.execute(text('ALTER TABLE users ADD COLUMN mfa_enabled BOOLEAN NOT NULL DEFAULT FALSE'))
    if 'totp_secret_enc' not in user_cols:
        db.session.execute(text('ALTER TABLE users ADD COLUMN totp_secret_enc TEXT'))

    if 'email_otp_challenges' in inspector.get_table_names():
        otp_cols = {c['name'] for c in inspector.get_columns('email_otp_challenges')}
        if 'otp_salt' not in otp_cols:
            db.session.execute(text("ALTER TABLE email_otp_challenges ADD COLUMN otp_salt VARCHAR(64) NOT NULL DEFAULT ''"))
    db.session.commit()


def _migration_008_add_needs_password_setup(app):
    """Safely add needs_password_setup column on users table (existing users default to FALSE)."""
    inspector = inspect(db.engine)
    cols = {c['name'] for c in inspector.get_columns('users')}
    if 'needs_password_setup' not in cols:
        db.session.execute(text('ALTER TABLE users ADD COLUMN needs_password_setup BOOLEAN NOT NULL DEFAULT FALSE'))
        db.session.commit()


def _migration_009_unique_normalized_email_index(app):
    """Enforce DB-level case-insensitive unique email index without modifying existing duplicates."""
    dups = db.session.execute(text(
        'SELECT LOWER(TRIM(email)) AS norm_email, COUNT(*) AS cnt '
        'FROM users GROUP BY LOWER(TRIM(email)) HAVING COUNT(*) > 1'
    )).fetchall()
    if dups:
        app.logger.warning(
            'MIGRATION NOTICE: Found %d duplicate normalized email group(s); '
            'skipping automatic unique index creation to preserve existing records.',
            len(dups),
        )
        return
    # Normalize whitespace/case only where safe (no collisions)
    db.session.execute(text('UPDATE users SET email = LOWER(TRIM(email)) WHERE email != LOWER(TRIM(email))'))
    db.session.execute(text('CREATE UNIQUE INDEX IF NOT EXISTS uq_users_email_lower ON users (LOWER(email))'))
    db.session.commit()


def _migration_010_add_perf_indexes(app):
    """Add performance indexes for active session lookups and audit log sorting."""
    db.session.execute(text('CREATE INDEX IF NOT EXISTS ix_audit_logs_created_at ON audit_logs (created_at)'))
    db.session.execute(text('CREATE INDEX IF NOT EXISTS ix_user_sessions_active ON user_sessions (user_id, revoked_at, expires_at)'))
    db.session.commit()


DEFAULT_RETENTION_POLICIES = [
    ('aggregated_analytics', 'Aggregated Non-Identifying Analytics', None, None, False, 'retain',
     'Retain indefinitely only when individual re-identification is not reasonably possible.'),
    ('raw_analytics_events', 'Raw Analytics Events', 90, 7, False, 'delete',
     'Delete or aggregate raw section/error analytics events after 90 days.'),
    ('auth_security_events', 'Login & Auth Security Events', 180, 30, False, 'delete',
     'Retain necessary security metadata without passwords or tokens for 180 days.'),
    ('failed_login_rate_limits', 'Failed Login & Rate-Limit Events', 180, 30, False, 'delete',
     'Minimize IP and device metadata; prune after 180 days.'),
    ('admin_audit_logs', 'Admin Audit Logs', 730, 365, True, 'retain',
     'Tamper-resistant audit trail retained 2 years unless extended by legal hold.'),
    ('support_access_records', 'Exceptional Support-Access Records', 730, 365, True, 'retain',
     'Retain reason, scope, owner, and accessed record refs for 2 years.'),
    ('campaign_performance_events', 'Campaign Performance Events', 365, 30, False, 'aggregate',
     'Retain campaign-level events 12 months; keep non-identifying totals longer.'),
    ('expired_promo_codes', 'Expired/Exhausted Promo Codes', 730, 365, True, 'retain',
     'Preserve promo redemption and accounting history for 2 years.'),
    ('user_operational_data', 'User Account Operational Data', None, None, False, 'anonymize',
     'Retained while account is active; deleted or anonymized upon account closure.'),
    ('subscription_records', 'Subscription Records', 2555, 365, True, 'retain',
     'Preserve billing and entitlement history as legally/contractually required.'),
    ('payment_tax_records', 'Payment & Tax Accounting Records', 2920, 2555, True, 'retain',
     'Preserve anonymized accounting evidence for applicable statutory tax period (~8 yrs INR review).'),
    ('temporary_admin_exports', 'Temporary Admin Exports (CSV/PDF)', 1, 1, False, 'delete',
     'Expire and delete private export files automatically after 24 hours.'),
    ('temporary_support_grants', 'Temporary Support-Access Permissions', 1, 1, False, 'expire',
     'Hard maximum 30-minute read-only grant; automatically revoked on expiry.'),
    ('diagnostic_logs', 'Application Diagnostic Logs', 30, 7, False, 'delete',
     'Redact sensitive data and rotate logs every 30 days.'),
    ('backups', 'Encrypted Rolling Backups', 35, 7, False, 'expire',
     'Target 35-day rolling retention; never delete sole remaining recoverable backup.'),
]


def _migration_011_owner_admin_and_retention(app):
    """Add additive columns for owner admin control center, promos, refunds, audit correlation & retention."""
    inspector = inspect(db.engine)
    dt_type = 'TIMESTAMP WITH TIME ZONE' if db.engine.dialect.name == 'postgresql' else 'DATETIME'

    if 'subscription_plans' in inspector.get_table_names():
        cols = {c['name'] for c in inspector.get_columns('subscription_plans')}
        if 'promo_price_usd' not in cols:
            db.session.execute(text('ALTER TABLE subscription_plans ADD COLUMN promo_price_usd INTEGER'))
        if 'promo_price_inr_paise' not in cols:
            db.session.execute(text('ALTER TABLE subscription_plans ADD COLUMN promo_price_inr_paise INTEGER'))
        if 'stripe_price_id' not in cols:
            db.session.execute(text('ALTER TABLE subscription_plans ADD COLUMN stripe_price_id VARCHAR(128)'))
        if 'razorpay_plan_id' not in cols:
            db.session.execute(text('ALTER TABLE subscription_plans ADD COLUMN razorpay_plan_id VARCHAR(128)'))

    if 'payments' in inspector.get_table_names():
        cols = {c['name'] for c in inspector.get_columns('payments')}
        if 'discount_cents' not in cols:
            db.session.execute(text('ALTER TABLE payments ADD COLUMN discount_cents INTEGER NOT NULL DEFAULT 0'))
        if 'promo_code_id' not in cols:
            db.session.execute(text('ALTER TABLE payments ADD COLUMN promo_code_id INTEGER'))
        if 'payment_method_category' not in cols:
            db.session.execute(text('ALTER TABLE payments ADD COLUMN payment_method_category VARCHAR(32)'))
        if 'refunded_amount_cents' not in cols:
            db.session.execute(text('ALTER TABLE payments ADD COLUMN refunded_amount_cents INTEGER NOT NULL DEFAULT 0'))
        if 'refund_status' not in cols:
            db.session.execute(text("ALTER TABLE payments ADD COLUMN refund_status VARCHAR(32) NOT NULL DEFAULT 'none'"))
        if 'provider_refund_id' not in cols:
            db.session.execute(text('ALTER TABLE payments ADD COLUMN provider_refund_id VARCHAR(128)'))
        if 'refunded_at' not in cols:
            db.session.execute(text(f'ALTER TABLE payments ADD COLUMN refunded_at {dt_type}'))

    if 'audit_logs' in inspector.get_table_names():
        cols = {c['name'] for c in inspector.get_columns('audit_logs')}
        if 'request_id' not in cols:
            db.session.execute(text('ALTER TABLE audit_logs ADD COLUMN request_id VARCHAR(64)'))
        if 'reason' not in cols:
            db.session.execute(text('ALTER TABLE audit_logs ADD COLUMN reason VARCHAR(255)'))
        if 'previous_value_json' not in cols:
            db.session.execute(text('ALTER TABLE audit_logs ADD COLUMN previous_value_json TEXT'))
        if 'new_value_json' not in cols:
            db.session.execute(text('ALTER TABLE audit_logs ADD COLUMN new_value_json TEXT'))
        if 'status' not in cols:
            db.session.execute(text("ALTER TABLE audit_logs ADD COLUMN status VARCHAR(32) NOT NULL DEFAULT 'success'"))

    db.session.commit()
    db.create_all()

    from db.models import RetentionPolicy
    for cat, label, days, min_days, floor, mode, desc in DEFAULT_RETENTION_POLICIES:
        if not RetentionPolicy.query.filter_by(category=cat).first():
            db.session.add(RetentionPolicy(
                category=cat,
                label=label,
                retention_days=days,
                min_retention_days=min_days,
                is_statutory_floor=floor,
                handling_mode=mode,
                description=desc,
            ))
    db.session.commit()


def _migration_012_tx_idempotency(app):
    """Add unique (user_id, client_request_id) index safely when no conflicting duplicates exist."""
    inspector = inspect(db.engine)
    if 'transactions' not in inspector.get_table_names():
        return
    dup_row = db.session.execute(text(
        'SELECT user_id, client_request_id, COUNT(*) AS cnt FROM transactions '
        'WHERE client_request_id IS NOT NULL GROUP BY user_id, client_request_id HAVING COUNT(*) > 1 LIMIT 1'
    )).first()
    if dup_row:
        app.logger.warning(
            'MIGRATION 012: Skipped unique index uq_tx_user_client_req because pre-existing duplicates exist; '
            'resolve duplicates manually before re-enforcing constraint.'
        )
        return
    db.session.execute(text(
        'CREATE UNIQUE INDEX IF NOT EXISTS uq_tx_user_client_req '
        'ON transactions (user_id, client_request_id)'
    ))
    db.session.commit()


def _migration_013_otp_challenges_and_phone(app):
    """Add phone_number, phone_verified, account_status on users and create otp_challenges table."""
    inspector = inspect(db.engine)
    if 'users' in inspector.get_table_names():
        cols = {c['name'] for c in inspector.get_columns('users')}
        if 'phone_number' not in cols:
            db.session.execute(text('ALTER TABLE users ADD COLUMN phone_number VARCHAR(32)'))
        if 'phone_verified' not in cols:
            db.session.execute(text('ALTER TABLE users ADD COLUMN phone_verified BOOLEAN NOT NULL DEFAULT FALSE'))
        if 'account_status' not in cols:
            db.session.execute(text("ALTER TABLE users ADD COLUMN account_status VARCHAR(32) NOT NULL DEFAULT 'active'"))
        db.session.execute(text(
            'CREATE UNIQUE INDEX IF NOT EXISTS ix_users_phone_number_unique '
            'ON users (phone_number) WHERE phone_number IS NOT NULL'
        ))
    db.session.commit()
    db.create_all()


def _migration_014_savings_goals_and_iou_ledger(app):
    """Create Savings Goals and IOU Ledger tables and idempotency indexes."""
    db.create_all()
    db.session.execute(text(
        'CREATE UNIQUE INDEX IF NOT EXISTS ix_savings_entry_client_req '
        'ON savings_goal_entries (user_id, client_request_id) '
        'WHERE client_request_id IS NOT NULL'
    ))
    db.session.execute(text(
        'CREATE UNIQUE INDEX IF NOT EXISTS ix_iou_repayment_client_req '
        'ON iou_repayments (iou_id, client_request_id) '
        'WHERE client_request_id IS NOT NULL'
    ))
    db.session.commit()


def _migration_017_business_workspace(app):
    inspector = inspect(db.engine)
    if 'transactions' in inspector.get_table_names():
        cols = {c['name'] for c in inspector.get_columns('transactions')}
        if 'workspace_type' not in cols:
            db.session.execute(text("ALTER TABLE transactions ADD COLUMN workspace_type VARCHAR(16) NOT NULL DEFAULT 'personal'"))
    db.create_all()


MIGRATIONS = [
    ('001_seed_roles_and_plans', 'Seed roles, Free/Pro/Premium plans, and feature entitlements', _migration_001_seed_roles_and_plans),
    ('002_import_legacy_json', 'Non-destructive import of legacy users.json and user_data JSON files', _migration_002_import_legacy_json),
    ('003_add_plan_selection_completed', 'Add plan_selection_completed flag to users table safely', _migration_003_add_plan_selection_completed),
    ('004_add_transaction_client_request_id', 'Add client_request_id column for offline transaction idempotency', _migration_004_add_transaction_client_request_id),
    ('005_add_user_oauth_fields', 'Add auth_provider and google_sub columns to users table', _migration_005_add_user_oauth_fields),
    ('006_add_email_otp_support', 'Add email_verified flag and email_otp_challenges schema support', _migration_006_add_email_otp_support),
    ('007_zero_trust_security_upgrade', 'Add zero-trust Argon2id/MFA/session_version/lockout/OTP-salt columns', _migration_007_zero_trust_security_upgrade),
    ('008_add_needs_password_setup', 'Add needs_password_setup flag for new Google registrations', _migration_008_add_needs_password_setup),
    ('009_unique_normalized_email_index', 'Enforce case-insensitive unique normalized email index safely', _migration_009_unique_normalized_email_index),
    ('010_add_perf_indexes', 'Add indexes on audit_logs.created_at and user_sessions active lookup', _migration_010_add_perf_indexes),
    ('011_owner_admin_and_retention', 'Add owner-only admin control center, promo, refund, campaign & retention tables/columns', _migration_011_owner_admin_and_retention),
    ('012_tx_idempotency_and_integrity', 'Add unique (user_id, client_request_id) index for atomic transaction deduplication', _migration_012_tx_idempotency),
    ('013_otp_challenges_and_phone', 'Add phone verification columns and otp_challenges table', _migration_013_otp_challenges_and_phone),
    ('014_savings_goals_and_iou_ledger', 'Add Savings Goals and IOU Ledger tables and idempotency indexes', _migration_014_savings_goals_and_iou_ledger),
    ('015_recurring_transactions', 'Add recurring_transactions table for scheduled auto-posting', lambda app: db.create_all()),
    ('016_admin_email_grants', 'Add admin_email_grants table for email-based admin and free all-access grants', lambda app: db.create_all()),
    ('017_business_workspace_and_profile', 'Add workspace_type to transactions and business_profiles table', _migration_017_business_workspace),
]


def run_migrations(app):
    """Create tables if missing and apply pending versioned migrations idempotently."""
    inspector = inspect(db.engine)
    if 'schema_migrations' in inspector.get_table_names():
        applied = {r[0] for r in db.session.execute(text('SELECT version FROM schema_migrations')).fetchall()}
        if all(version in applied for version, _, _ in MIGRATIONS):
            return
    else:
        applied = set()

    db.create_all()
    for version, description, fn in MIGRATIONS:
        if version not in applied:
            fn(app)
            db.session.add(SchemaMigration(version=version, description=description))
            db.session.commit()


def downgrade_last_migration():
    """Reversible migration marker rollback for controlled administrative use."""
    last = SchemaMigration.query.order_by(SchemaMigration.applied_at.desc()).first()
    if not last:
        return None
    version = last.version
    db.session.delete(last)
    db.session.commit()
    return version
