"""SQLAlchemy relational models for Rupees Finance Tracker SaaS"""
from datetime import datetime, timezone
from db.database import db


def utcnow():
    return datetime.now(timezone.utc)


class SchemaMigration(db.Model):
    __tablename__ = 'schema_migrations'
    version = db.Column(db.String(64), primary_key=True)
    description = db.Column(db.String(255), nullable=False)
    applied_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)


class Role(db.Model):
    __tablename__ = 'roles'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(32), unique=True, nullable=False, index=True)
    description = db.Column(db.String(255), nullable=False, default='')


class SubscriptionPlan(db.Model):
    __tablename__ = 'subscription_plans'
    id = db.Column(db.String(32), primary_key=True)  # free, pro, premium
    name = db.Column(db.String(64), nullable=False)
    price_usd = db.Column(db.Integer, nullable=False, default=0)
    price_inr_paise = db.Column(db.Integer, nullable=False, default=0)
    billing_cycle = db.Column(db.String(16), nullable=False, default='monthly')
    description = db.Column(db.String(255), nullable=False, default='')
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)


class FeatureEntitlement(db.Model):
    __tablename__ = 'feature_entitlements'
    __table_args__ = (
        db.UniqueConstraint('plan_id', 'feature_key', name='uq_plan_feature'),
    )
    id = db.Column(db.Integer, primary_key=True)
    plan_id = db.Column(db.String(32), db.ForeignKey('subscription_plans.id', ondelete='CASCADE'), nullable=False, index=True)
    feature_key = db.Column(db.String(64), nullable=False, index=True)
    enabled = db.Column(db.Boolean, nullable=False, default=False)


class User(db.Model):
    __tablename__ = 'users'
    id = db.Column(db.Integer, primary_key=True)
    public_id = db.Column(db.String(32), unique=True, nullable=False, index=True)
    username = db.Column(db.String(64), unique=True, nullable=False, index=True)
    email = db.Column(db.String(255), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    auth_provider = db.Column(db.String(32), nullable=False, default='password')
    google_sub = db.Column(db.String(128), unique=True, nullable=True, index=True)
    needs_password_setup = db.Column(db.Boolean, nullable=False, default=False)
    email_verified = db.Column(db.Boolean, nullable=False, default=False)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    session_version = db.Column(db.Integer, nullable=False, default=1)
    failed_login_attempts = db.Column(db.Integer, nullable=False, default=0)
    locked_until = db.Column(db.DateTime(timezone=True), nullable=True)
    last_reauth_at = db.Column(db.DateTime(timezone=True), nullable=True)
    mfa_enabled = db.Column(db.Boolean, nullable=False, default=False)
    totp_secret_enc = db.Column(db.Text, nullable=True)
    role_id = db.Column(db.Integer, db.ForeignKey('roles.id'), nullable=False)
    plan_selection_completed = db.Column(db.Boolean, nullable=False, default=False)
    onboarding_completed = db.Column(db.Boolean, nullable=False, default=False)
    default_monthly_income = db.Column(db.Float, nullable=True)
    financial_goal = db.Column(db.String(255), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)
    last_login = db.Column(db.DateTime(timezone=True), nullable=True)

    role = db.relationship('Role')


class PasswordResetToken(db.Model):
    __tablename__ = 'password_reset_tokens'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    token_hash = db.Column(db.String(128), unique=True, nullable=False, index=True)
    expires_at = db.Column(db.DateTime(timezone=True), nullable=False)
    used_at = db.Column(db.DateTime(timezone=True), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)


class EmailOTPChallenge(db.Model):
    __tablename__ = 'email_otp_challenges'
    __table_args__ = (
        db.Index('ix_email_otp_lookup', 'email', 'purpose'),
    )
    id = db.Column(db.Integer, primary_key=True)
    challenge_uid = db.Column(db.String(64), unique=True, nullable=False, index=True)
    email = db.Column(db.String(255), nullable=False, index=True)
    purpose = db.Column(db.String(32), nullable=False)  # register, login, recovery
    otp_hash = db.Column(db.String(128), nullable=False)
    otp_salt = db.Column(db.String(64), nullable=False, default='')
    attempts = db.Column(db.Integer, nullable=False, default=0)
    max_attempts = db.Column(db.Integer, nullable=False, default=5)
    expires_at = db.Column(db.DateTime(timezone=True), nullable=False)
    consumed_at = db.Column(db.DateTime(timezone=True), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)


class UserSession(db.Model):
    __tablename__ = 'user_sessions'
    __table_args__ = (
        db.Index('ix_user_sessions_active', 'user_id', 'revoked_at', 'expires_at'),
    )
    id = db.Column(db.Integer, primary_key=True)
    session_uid = db.Column(db.String(64), unique=True, nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    refresh_token_hash = db.Column(db.String(128), unique=True, nullable=False, index=True)
    device_info = db.Column(db.String(255), nullable=False, default='')
    ip_address = db.Column(db.String(64), nullable=True)
    mfa_verified = db.Column(db.Boolean, nullable=False, default=False)
    remember_me = db.Column(db.Boolean, nullable=False, default=False)
    last_reauth_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)
    expires_at = db.Column(db.DateTime(timezone=True), nullable=False)
    revoked_at = db.Column(db.DateTime(timezone=True), nullable=True)
    last_seen_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)


class MFARecoveryCode(db.Model):
    __tablename__ = 'mfa_recovery_codes'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    code_hash = db.Column(db.String(128), nullable=False, index=True)
    used_at = db.Column(db.DateTime(timezone=True), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)


class UserSubscription(db.Model):
    __tablename__ = 'user_subscriptions'
    id = db.Column(db.Integer, primary_key=True)
    subscription_id = db.Column(db.String(64), unique=True, nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    plan_id = db.Column(db.String(32), db.ForeignKey('subscription_plans.id'), nullable=False, index=True)
    status = db.Column(db.String(32), nullable=False, default='active', index=True)
    billing_cycle = db.Column(db.String(16), nullable=False, default='monthly')
    start_date = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)
    renewal_date = db.Column(db.DateTime(timezone=True), nullable=True)
    payment_status = db.Column(db.String(32), nullable=False, default='free')
    payment_provider = db.Column(db.String(32), nullable=False, default='none')
    provider_reference_id = db.Column(db.String(128), nullable=True, index=True)
    cancel_at_period_end = db.Column(db.Boolean, nullable=False, default=False)
    cancelled_at = db.Column(db.DateTime(timezone=True), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at = db.Column(db.DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    plan = db.relationship('SubscriptionPlan')
    user = db.relationship('User')


class Payment(db.Model):
    __tablename__ = 'payments'
    id = db.Column(db.Integer, primary_key=True)
    payment_uid = db.Column(db.String(64), unique=True, nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    subscription_id = db.Column(db.String(64), db.ForeignKey('user_subscriptions.subscription_id', ondelete='SET NULL'), nullable=True)
    plan_id = db.Column(db.String(32), db.ForeignKey('subscription_plans.id'), nullable=False)
    amount_cents = db.Column(db.Integer, nullable=False)
    currency = db.Column(db.String(8), nullable=False, default='USD')
    status = db.Column(db.String(32), nullable=False, default='created', index=True)
    provider = db.Column(db.String(32), nullable=False)
    provider_order_id = db.Column(db.String(128), nullable=True, index=True)
    provider_payment_id = db.Column(db.String(128), unique=True, nullable=True)
    invoice_number = db.Column(db.String(64), unique=True, nullable=False)
    failure_reason = db.Column(db.String(255), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at = db.Column(db.DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class WebhookEvent(db.Model):
    __tablename__ = 'webhook_events'
    __table_args__ = (
        db.UniqueConstraint('provider', 'event_id', name='uq_provider_event'),
    )
    id = db.Column(db.Integer, primary_key=True)
    provider = db.Column(db.String(32), nullable=False)
    event_id = db.Column(db.String(128), nullable=False)
    event_type = db.Column(db.String(64), nullable=False)
    payload_hash = db.Column(db.String(128), nullable=False)
    processed_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)


class Transaction(db.Model):
    __tablename__ = 'transactions'
    __table_args__ = (
        db.Index('ix_transactions_user_date', 'user_id', 'date'),
        db.Index('ix_transactions_user_month', 'user_id', 'month'),
    )
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    type = db.Column(db.String(16), nullable=False)  # income, expense
    amount = db.Column(db.Float, nullable=False)
    category = db.Column(db.String(64), nullable=False, index=True)
    date = db.Column(db.String(10), nullable=False, index=True)  # YYYY-MM-DD
    description = db.Column(db.String(500), nullable=False, default='')
    month = db.Column(db.String(7), nullable=False, index=True)  # YYYY-MM
    year = db.Column(db.String(4), nullable=False)
    currency = db.Column(db.String(8), nullable=False, default='INR')
    gst_amount = db.Column(db.Float, nullable=True)
    gst_rate = db.Column(db.Float, nullable=True)
    source = db.Column(db.String(32), nullable=False, default='manual')
    client_request_id = db.Column(db.String(64), nullable=True, index=True)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at = db.Column(db.DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class Budget(db.Model):
    __tablename__ = 'budgets'
    __table_args__ = (
        db.UniqueConstraint('user_id', 'month_year', name='uq_user_budget_month'),
    )
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    month_year = db.Column(db.String(7), nullable=False, index=True)
    categories_json = db.Column(db.Text, nullable=False)
    total_budget = db.Column(db.Float, nullable=False, default=0.0)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at = db.Column(db.DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class AIBudgetPlan(db.Model):
    __tablename__ = 'ai_budget_plans'
    id = db.Column(db.Integer, primary_key=True)
    plan_uid = db.Column(db.String(64), unique=True, nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    period_type = db.Column(db.String(16), nullable=False, default='monthly')  # daily, weekly, monthly
    month_year = db.Column(db.String(7), nullable=False)
    monthly_income = db.Column(db.Float, nullable=False)
    fixed_expenses = db.Column(db.Float, nullable=False, default=0.0)
    variable_expenses = db.Column(db.Float, nullable=False, default=0.0)
    savings_target_percent = db.Column(db.Float, nullable=False, default=20.0)
    financial_goals = db.Column(db.Text, nullable=False, default='')
    provider_name = db.Column(db.String(32), nullable=False)
    model_name = db.Column(db.String(64), nullable=False)
    plan_json = db.Column(db.Text, nullable=False)
    missing_data_notes = db.Column(db.Text, nullable=False, default='[]')
    applied_to_budget = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)


class FinancialConsent(db.Model):
    __tablename__ = 'financial_consents'
    id = db.Column(db.Integer, primary_key=True)
    consent_uid = db.Column(db.String(64), unique=True, nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    provider = db.Column(db.String(32), nullable=False)
    institution_name = db.Column(db.String(128), nullable=False)
    consent_handle = db.Column(db.String(128), nullable=False)
    status = db.Column(db.String(32), nullable=False, default='PENDING', index=True)
    purpose = db.Column(db.String(255), nullable=False, default='Personal Finance Aggregation')
    granted_at = db.Column(db.DateTime(timezone=True), nullable=True)
    expires_at = db.Column(db.DateTime(timezone=True), nullable=True)
    revoked_at = db.Column(db.DateTime(timezone=True), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)


class FinancialAccount(db.Model):
    __tablename__ = 'financial_accounts'
    id = db.Column(db.Integer, primary_key=True)
    account_uid = db.Column(db.String(64), unique=True, nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    consent_id = db.Column(db.Integer, db.ForeignKey('financial_consents.id', ondelete='SET NULL'), nullable=True)
    provider = db.Column(db.String(32), nullable=False)
    account_type = db.Column(db.String(32), nullable=False)  # bank, upi, debit_card, credit_card
    institution_name = db.Column(db.String(128), nullable=False)
    masked_account_number = db.Column(db.String(32), nullable=False)
    encrypted_token = db.Column(db.Text, nullable=True)
    status = db.Column(db.String(32), nullable=False, default='pending', index=True)
    last_synced_at = db.Column(db.DateTime(timezone=True), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)


class SyncedTransaction(db.Model):
    __tablename__ = 'synced_transactions'
    __table_args__ = (
        db.UniqueConstraint('user_id', 'dedup_hash', name='uq_user_synced_dedup'),
    )
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    account_id = db.Column(db.Integer, db.ForeignKey('financial_accounts.id', ondelete='CASCADE'), nullable=False, index=True)
    provider_tx_id = db.Column(db.String(128), nullable=False)
    dedup_hash = db.Column(db.String(128), nullable=False)
    tx_type = db.Column(db.String(16), nullable=False)
    amount = db.Column(db.Float, nullable=False)
    category = db.Column(db.String(64), nullable=False)
    tx_date = db.Column(db.String(10), nullable=False)
    description = db.Column(db.String(500), nullable=False, default='')
    status = db.Column(db.String(32), nullable=False, default='pending_review')
    linked_transaction_id = db.Column(db.Integer, db.ForeignKey('transactions.id', ondelete='SET NULL'), nullable=True)
    raw_summary_json = db.Column(db.Text, nullable=False, default='{}')
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)


class SyncLog(db.Model):
    __tablename__ = 'sync_logs'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    account_id = db.Column(db.Integer, db.ForeignKey('financial_accounts.id', ondelete='SET NULL'), nullable=True)
    provider = db.Column(db.String(32), nullable=False)
    status = db.Column(db.String(32), nullable=False)
    fetched_count = db.Column(db.Integer, nullable=False, default=0)
    imported_count = db.Column(db.Integer, nullable=False, default=0)
    duplicate_count = db.Column(db.Integer, nullable=False, default=0)
    message = db.Column(db.String(500), nullable=False, default='')
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)


class AuditLog(db.Model):
    __tablename__ = 'audit_logs'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='SET NULL'), nullable=True, index=True)
    actor_email = db.Column(db.String(255), nullable=True)
    action = db.Column(db.String(64), nullable=False, index=True)
    resource_type = db.Column(db.String(64), nullable=False, default='')
    resource_id = db.Column(db.String(64), nullable=False, default='')
    details_json = db.Column(db.Text, nullable=False, default='{}')
    ip_address = db.Column(db.String(64), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False, index=True)
