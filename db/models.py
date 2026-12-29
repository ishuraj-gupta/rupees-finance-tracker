"""SQLAlchemy relational models for Rupees Finance Tracker SaaS"""
import uuid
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
    promo_price_usd = db.Column(db.Integer, nullable=True)
    promo_price_inr_paise = db.Column(db.Integer, nullable=True)
    billing_cycle = db.Column(db.String(16), nullable=False, default='monthly')
    description = db.Column(db.String(255), nullable=False, default='')
    stripe_price_id = db.Column(db.String(128), nullable=True)
    razorpay_plan_id = db.Column(db.String(128), nullable=True)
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
    phone_number = db.Column(db.String(32), unique=True, nullable=True, index=True)
    phone_verified = db.Column(db.Boolean, nullable=False, default=False)
    account_status = db.Column(db.String(32), nullable=False, default='active')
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


class OTPChallenge(db.Model):
    __tablename__ = 'otp_challenges'
    __table_args__ = (
        db.Index('ix_otp_challenges_user_purpose', 'user_id', 'purpose'),
    )
    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=True, index=True)
    flow_token_hash = db.Column(db.String(64), nullable=False, index=True)
    purpose = db.Column(db.String(32), nullable=False, index=True)
    channel = db.Column(db.String(16), nullable=False)  # email | sms
    target_value = db.Column(db.String(255), nullable=False, index=True)
    otp_hash = db.Column(db.String(64), nullable=False)
    otp_salt = db.Column(db.String(32), nullable=False)
    attempts = db.Column(db.Integer, nullable=False, default=0)
    max_attempts = db.Column(db.Integer, nullable=False, default=5)
    resend_available_at = db.Column(db.DateTime(timezone=True), nullable=False)
    expires_at = db.Column(db.DateTime(timezone=True), nullable=False, index=True)
    consumed_at = db.Column(db.DateTime(timezone=True), nullable=True)
    invalidated_at = db.Column(db.DateTime(timezone=True), nullable=True)
    metadata_json = db.Column(db.Text, nullable=False, default='{}')
    ip_hash = db.Column(db.String(64), nullable=False, default='')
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
    discount_cents = db.Column(db.Integer, nullable=False, default=0)
    promo_code_id = db.Column(db.Integer, nullable=True, index=True)
    currency = db.Column(db.String(8), nullable=False, default='USD')
    status = db.Column(db.String(32), nullable=False, default='created', index=True)
    provider = db.Column(db.String(32), nullable=False)
    payment_method_category = db.Column(db.String(32), nullable=True)
    provider_order_id = db.Column(db.String(128), nullable=True, index=True)
    provider_payment_id = db.Column(db.String(128), unique=True, nullable=True)
    refunded_amount_cents = db.Column(db.Integer, nullable=False, default=0)
    refund_status = db.Column(db.String(32), nullable=False, default='none')
    provider_refund_id = db.Column(db.String(128), nullable=True)
    refunded_at = db.Column(db.DateTime(timezone=True), nullable=True)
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
        db.UniqueConstraint('user_id', 'client_request_id', name='uq_tx_user_client_req'),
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
    request_id = db.Column(db.String(64), nullable=True, index=True)
    reason = db.Column(db.String(255), nullable=True)
    previous_value_json = db.Column(db.Text, nullable=True)
    new_value_json = db.Column(db.Text, nullable=True)
    status = db.Column(db.String(32), nullable=False, default='success')
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False, index=True)


# =============================================================================
# Owner-Only Admin Control Center & Data-Retention Models (Migration 011)
# =============================================================================

class PlanPriceHistory(db.Model):
    __tablename__ = 'plan_price_history'
    id = db.Column(db.Integer, primary_key=True)
    plan_id = db.Column(db.String(32), db.ForeignKey('subscription_plans.id', ondelete='CASCADE'), nullable=False, index=True)
    previous_price_usd = db.Column(db.Integer, nullable=False, default=0)
    new_price_usd = db.Column(db.Integer, nullable=False, default=0)
    previous_price_inr_paise = db.Column(db.Integer, nullable=False, default=0)
    new_price_inr_paise = db.Column(db.Integer, nullable=False, default=0)
    billing_cycle = db.Column(db.String(16), nullable=False, default='monthly')
    currency = db.Column(db.String(16), nullable=False, default='USD/INR')
    effective_date = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)
    changed_by_email = db.Column(db.String(255), nullable=False)
    reason = db.Column(db.String(255), nullable=False, default='')
    provider_sync_status_json = db.Column(db.Text, nullable=False, default='{}')
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False, index=True)


class PromoCode(db.Model):
    __tablename__ = 'promo_codes'
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(64), unique=True, nullable=False, index=True)
    description = db.Column(db.String(255), nullable=False, default='')
    campaign_name = db.Column(db.String(128), nullable=False, default='')
    discount_type = db.Column(db.String(16), nullable=False, default='percent')  # percent | fixed
    discount_value = db.Column(db.Integer, nullable=False, default=0)  # pct (1-100) or minor units (cents/paise)
    currency = db.Column(db.String(8), nullable=False, default='INR')
    applicable_plans_json = db.Column(db.Text, nullable=False, default='["pro","premium"]')
    min_purchase_cents = db.Column(db.Integer, nullable=False, default=0)
    max_discount_cents = db.Column(db.Integer, nullable=True)
    starts_at = db.Column(db.DateTime(timezone=True), nullable=True)
    expires_at = db.Column(db.DateTime(timezone=True), nullable=True)
    max_redemptions = db.Column(db.Integer, nullable=True)
    per_user_limit = db.Column(db.Integer, nullable=False, default=1)
    one_time_use = db.Column(db.Boolean, nullable=False, default=False)
    allow_stacking = db.Column(db.Boolean, nullable=False, default=False)
    restricted_user_ids_json = db.Column(db.Text, nullable=False, default='[]')
    total_redemptions = db.Column(db.Integer, nullable=False, default=0)
    is_active = db.Column(db.Boolean, nullable=False, default=True, index=True)
    created_by_email = db.Column(db.String(255), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at = db.Column(db.DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class PromoRedemption(db.Model):
    __tablename__ = 'promo_redemptions'
    id = db.Column(db.Integer, primary_key=True)
    promo_code_id = db.Column(db.Integer, db.ForeignKey('promo_codes.id', ondelete='CASCADE'), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='SET NULL'), nullable=True, index=True)
    payment_uid = db.Column(db.String(64), nullable=True, index=True)
    plan_id = db.Column(db.String(32), nullable=False)
    currency = db.Column(db.String(8), nullable=False, default='INR')
    discount_amount_cents = db.Column(db.Integer, nullable=False, default=0)
    net_amount_cents = db.Column(db.Integer, nullable=False, default=0)
    redeemed_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False, index=True)


class AnnouncementCampaign(db.Model):
    __tablename__ = 'announcement_campaigns'
    id = db.Column(db.Integer, primary_key=True)
    campaign_uid = db.Column(db.String(64), unique=True, nullable=False, index=True)
    title = db.Column(db.String(160), nullable=False)
    body = db.Column(db.Text, nullable=False, default='')
    campaign_type = db.Column(db.String(32), nullable=False, default='announcement')  # announcement | banner
    image_url = db.Column(db.String(500), nullable=True)
    cta_label = db.Column(db.String(80), nullable=True)
    cta_url = db.Column(db.String(500), nullable=True)
    promo_code_id = db.Column(db.Integer, db.ForeignKey('promo_codes.id', ondelete='SET NULL'), nullable=True)
    target_segment = db.Column(db.String(64), nullable=False, default='all')  # all | free | pro | premium | new_users
    status = db.Column(db.String(32), nullable=False, default='draft', index=True)  # draft | scheduled | published | unpublished
    starts_at = db.Column(db.DateTime(timezone=True), nullable=True)
    ends_at = db.Column(db.DateTime(timezone=True), nullable=True)
    impressions = db.Column(db.Integer, nullable=False, default=0)
    clicks = db.Column(db.Integer, nullable=False, default=0)
    created_by_email = db.Column(db.String(255), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at = db.Column(db.DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class SupportAccessGrant(db.Model):
    __tablename__ = 'support_access_grants'
    id = db.Column(db.Integer, primary_key=True)
    grant_uid = db.Column(db.String(64), unique=True, nullable=False, index=True)
    owner_user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
    owner_email = db.Column(db.String(255), nullable=False)
    target_user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='SET NULL'), nullable=True, index=True)
    target_public_id = db.Column(db.String(32), nullable=False, index=True)
    reason = db.Column(db.String(500), nullable=False)
    scope = db.Column(db.String(64), nullable=False, default='account_summary')  # account_summary | subscription_billing
    granted_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)
    expires_at = db.Column(db.DateTime(timezone=True), nullable=False, index=True)
    revoked_at = db.Column(db.DateTime(timezone=True), nullable=True)
    closed_note = db.Column(db.String(500), nullable=True)
    accessed_records_json = db.Column(db.Text, nullable=False, default='[]')
    status = db.Column(db.String(32), nullable=False, default='active', index=True)  # active | expired | closed


class RetentionPolicy(db.Model):
    __tablename__ = 'retention_policies'
    id = db.Column(db.Integer, primary_key=True)
    category = db.Column(db.String(64), unique=True, nullable=False, index=True)
    label = db.Column(db.String(128), nullable=False)
    retention_days = db.Column(db.Integer, nullable=True)  # None = indefinite or statutory
    min_retention_days = db.Column(db.Integer, nullable=True)
    is_statutory_floor = db.Column(db.Boolean, nullable=False, default=False)
    handling_mode = db.Column(db.String(32), nullable=False, default='delete')  # delete | anonymize | expire | retain | aggregate
    description = db.Column(db.String(500), nullable=False, default='')
    updated_by_email = db.Column(db.String(255), nullable=True)
    updated_at = db.Column(db.DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class LegalHold(db.Model):
    __tablename__ = 'legal_holds'
    id = db.Column(db.Integer, primary_key=True)
    hold_uid = db.Column(db.String(64), unique=True, nullable=False, index=True)
    category = db.Column(db.String(64), nullable=False, index=True)
    record_ref = db.Column(db.String(128), nullable=True)  # Optional specific record id; None = whole category hold
    reason = db.Column(db.String(500), nullable=False)
    responsible_owner = db.Column(db.String(255), nullable=False)
    review_date = db.Column(db.String(10), nullable=True)
    release_condition = db.Column(db.String(255), nullable=False, default='')
    status = db.Column(db.String(32), nullable=False, default='active', index=True)  # active | released
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)
    released_at = db.Column(db.DateTime(timezone=True), nullable=True)


class AdminExportArtifact(db.Model):
    __tablename__ = 'admin_exports'
    id = db.Column(db.Integer, primary_key=True)
    export_uid = db.Column(db.String(64), unique=True, nullable=False, index=True)
    report_type = db.Column(db.String(64), nullable=False)
    file_format = db.Column(db.String(16), nullable=False)  # csv | pdf
    file_path = db.Column(db.String(500), nullable=False)
    row_count = db.Column(db.Integer, nullable=False, default=0)
    size_bytes = db.Column(db.Integer, nullable=False, default=0)
    created_by_email = db.Column(db.String(255), nullable=False)
    download_count = db.Column(db.Integer, nullable=False, default=0)
    expires_at = db.Column(db.DateTime(timezone=True), nullable=False, index=True)
    deleted_at = db.Column(db.DateTime(timezone=True), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)


class RetentionCleanupRun(db.Model):
    __tablename__ = 'retention_cleanup_runs'
    id = db.Column(db.Integer, primary_key=True)
    run_uid = db.Column(db.String(64), unique=True, nullable=False, index=True)
    triggered_by = db.Column(db.String(255), nullable=False, default='scheduled')
    status = db.Column(db.String(32), nullable=False, default='completed')  # completed | partial | failed
    summary_json = db.Column(db.Text, nullable=False, default='{}')
    error_message = db.Column(db.String(500), nullable=True)
    started_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False, index=True)
    completed_at = db.Column(db.DateTime(timezone=True), nullable=True)


class AdminPreference(db.Model):
    __tablename__ = 'admin_preferences'
    id = db.Column(db.Integer, primary_key=True)
    owner_user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), unique=True, nullable=False)
    default_date_range = db.Column(db.String(16), nullable=False, default='30d')
    export_format = db.Column(db.String(16), nullable=False, default='csv')
    security_notifications = db.Column(db.Boolean, nullable=False, default=True)
    activity_alerts = db.Column(db.Boolean, nullable=False, default=True)
    widgets_json = db.Column(db.Text, nullable=False, default='["users","subscriptions","revenue","security"]')
    updated_at = db.Column(db.DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class AnalyticsEvent(db.Model):
    __tablename__ = 'analytics_events'
    __table_args__ = (
        db.Index('ix_analytics_event_lookup', 'event_type', 'created_at'),
    )
    id = db.Column(db.Integer, primary_key=True)
    event_type = db.Column(db.String(64), nullable=False, index=True)
    section = db.Column(db.String(64), nullable=False, default='')
    user_id = db.Column(db.Integer, nullable=True, index=True)  # Privacy-minimized: numeric ID only, no email/name
    status_code = db.Column(db.Integer, nullable=True)
    duration_ms = db.Column(db.Float, nullable=True)
    metadata_json = db.Column(db.Text, nullable=False, default='{}')
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False, index=True)


class RetainedAccountingRecord(db.Model):
    __tablename__ = 'retained_accounting_records'
    id = db.Column(db.Integer, primary_key=True)
    payment_uid = db.Column(db.String(64), unique=True, nullable=False, index=True)
    anonymized_account_ref = db.Column(db.String(64), nullable=False, index=True)
    plan_id = db.Column(db.String(32), nullable=False)
    amount_cents = db.Column(db.Integer, nullable=False)
    discount_cents = db.Column(db.Integer, nullable=False, default=0)
    refunded_amount_cents = db.Column(db.Integer, nullable=False, default=0)
    currency = db.Column(db.String(8), nullable=False)
    status = db.Column(db.String(32), nullable=False)
    provider = db.Column(db.String(32), nullable=False)
    provider_payment_id = db.Column(db.String(128), nullable=True)
    invoice_number = db.Column(db.String(64), nullable=False)
    original_payment_at = db.Column(db.DateTime(timezone=True), nullable=True)
    retained_reason = db.Column(db.String(128), nullable=False, default='statutory_tax_accounting')
    archived_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)


class DeletedAccountTombstone(db.Model):
    __tablename__ = 'deleted_account_tombstones'
    id = db.Column(db.Integer, primary_key=True)
    public_id = db.Column(db.String(32), unique=True, nullable=False, index=True)
    email_hash = db.Column(db.String(64), nullable=False, index=True)
    deleted_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False, index=True)
    reapplied_after_restore_at = db.Column(db.DateTime(timezone=True), nullable=True)


class BackupRecord(db.Model):
    __tablename__ = 'backup_records'
    id = db.Column(db.Integer, primary_key=True)
    backup_uid = db.Column(db.String(64), unique=True, nullable=False, index=True)
    storage_location = db.Column(db.String(255), nullable=False, default='managed_provider')
    encrypted = db.Column(db.Boolean, nullable=False, default=True)
    size_bytes = db.Column(db.Integer, nullable=False, default=0)
    status = db.Column(db.String(32), nullable=False, default='active', index=True)  # active | expired | deleted | restored
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False, index=True)
    expires_at = db.Column(db.DateTime(timezone=True), nullable=False, index=True)
    restored_at = db.Column(db.DateTime(timezone=True), nullable=True)
    deleted_at = db.Column(db.DateTime(timezone=True), nullable=True)
