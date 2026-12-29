"""Configuration settings for Rupees Finance Tracker SaaS"""
import os
from datetime import timedelta


def _default_data_dir():
    return os.getenv('DATA_DIR', '.')


class Config:
    """Base configuration"""
    SECRET_KEY = os.getenv('SECRET_KEY', 'rupees-finance-tracker-dev-secret-key')
    FIELD_ENCRYPTION_KEY = os.getenv('FIELD_ENCRYPTION_KEY', '')
    PERMANENT_SESSION_LIFETIME = timedelta(days=7)
    MAX_CONTENT_LENGTH = int(os.getenv('MAX_CONTENT_LENGTH_BYTES', str(2 * 1024 * 1024)))

    DATA_DIR = _default_data_dir()
    USERS_FILE = os.getenv('USERS_FILE') or os.path.join(DATA_DIR, 'users.json')
    USER_DATA_DIR = os.getenv('USER_DATA_DIR') or os.path.join(DATA_DIR, 'user_data')
    DATABASE_URL = os.getenv('DATABASE_URL', '')

    SITE_URL = os.getenv('SITE_URL', '').rstrip('/')
    GOOGLE_SITE_VERIFICATION = os.getenv('GOOGLE_SITE_VERIFICATION', '').strip()

    # Strict single-owner identity configuration (override via Render/server environment)
    OWNER_EMAIL = os.getenv('OWNER_EMAIL', '').strip().lower()
    OWNER_USER_ID = os.getenv('OWNER_USER_ID', '').strip()
    ADMIN_EMAIL = (OWNER_EMAIL or os.getenv('ADMIN_EMAIL', 'ishurajgupta618@gmail.com')).strip().lower()
    ADMIN_EMAILS = ''  # Ignored: single-owner authorization only

    # Data retention configuration
    ADMIN_EXPORT_TTL_HOURS = int(os.getenv('ADMIN_EXPORT_TTL_HOURS', '24'))
    BACKUP_RETENTION_DAYS = int(os.getenv('BACKUP_RETENTION_DAYS', '35'))

    # Security flags & Environment
    ENVIRONMENT = os.getenv('ENVIRONMENT', os.getenv('FLASK_ENV', 'development')).strip().lower()
    REDIS_URL = os.getenv('REDIS_URL', '').strip()
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = 'Lax'
    SESSION_COOKIE_SECURE = (
        os.getenv('SESSION_COOKIE_SECURE', '').strip().lower() == 'true'
        or ENVIRONMENT == 'production'
    )
    CSRF_ENABLED = os.getenv('CSRF_ENABLED', 'true').lower() == 'true'
    RATE_LIMIT_ENABLED = os.getenv('RATE_LIMIT_ENABLED', 'true').lower() == 'true'
    CAPTCHA_ENABLED = os.getenv('CAPTCHA_ENABLED', 'true').lower() == 'true'
    TURNSTILE_SITE_KEY = os.getenv('TURNSTILE_SITE_KEY', '').strip()
    TURNSTILE_SECRET_KEY = os.getenv('TURNSTILE_SECRET_KEY', '').strip()
    ACCESS_TOKEN_TTL_MINUTES = int(os.getenv('ACCESS_TOKEN_TTL_MINUTES', '15'))
    REFRESH_TOKEN_TTL_DAYS = int(os.getenv('REFRESH_TOKEN_TTL_DAYS', '7'))
    REMEMBER_ME_TTL_DAYS = int(os.getenv('REMEMBER_ME_TTL_DAYS', '30'))

    # Google OAuth 2.0 + OIDC + PKCE ("Continue with Google")
    GOOGLE_OAUTH_CLIENT_ID = os.getenv('GOOGLE_OAUTH_CLIENT_ID', '').strip()
    GOOGLE_OAUTH_CLIENT_SECRET = os.getenv('GOOGLE_OAUTH_CLIENT_SECRET', '').strip()
    GOOGLE_REDIRECT_URI_ALLOWLIST = os.getenv('GOOGLE_REDIRECT_URI_ALLOWLIST', '').strip()

    # Email & SMS OTP Verification (auto-enforced when provider credentials are present)
    OTP_EXPIRY_SECONDS = int(os.getenv('OTP_EXPIRY_SECONDS', '600'))
    OTP_RESEND_COOLDOWN_SECONDS = int(os.getenv('OTP_RESEND_COOLDOWN_SECONDS', '60'))
    OTP_MAX_ATTEMPTS = int(os.getenv('OTP_MAX_ATTEMPTS', '5'))
    EMAIL_PROVIDER = os.getenv('EMAIL_PROVIDER', 'auto').strip().lower()
    EMAIL_OTP_MODE = os.getenv('EMAIL_OTP_MODE', 'auto').strip().lower()
    EMAIL_FROM_ADDRESS = (os.getenv('EMAIL_FROM_ADDRESS') or os.getenv('SMTP_FROM') or '').strip()
    BREVO_API_KEY = os.getenv('BREVO_API_KEY', '').strip()
    SENDGRID_API_KEY = os.getenv('SENDGRID_API_KEY', '').strip()
    SMTP_HOST = os.getenv('SMTP_HOST', '').strip()
    SMTP_PORT = int(os.getenv('SMTP_PORT', '587'))
    SMTP_USER = os.getenv('SMTP_USER', '').strip()
    SMTP_PASSWORD = os.getenv('SMTP_PASSWORD', '').strip()
    SMTP_FROM = EMAIL_FROM_ADDRESS or os.getenv('SMTP_FROM', '').strip()
    RESEND_API_KEY = os.getenv('RESEND_API_KEY', '').strip()
    SMS_PROVIDER = os.getenv('SMS_PROVIDER', 'disabled').strip().lower()
    MSG91_AUTH_KEY = os.getenv('MSG91_AUTH_KEY', '').strip()
    MSG91_TEMPLATE_ID = os.getenv('MSG91_TEMPLATE_ID', '').strip()
    TWILIO_ACCOUNT_SID = os.getenv('TWILIO_ACCOUNT_SID', '').strip()
    TWILIO_AUTH_TOKEN = os.getenv('TWILIO_AUTH_TOKEN', '').strip()
    TWILIO_FROM_NUMBER = os.getenv('TWILIO_FROM_NUMBER', '').strip()

    # AI Provider configuration (backend-only)
    AI_PROVIDER = os.getenv('AI_PROVIDER', 'gemini').strip().lower()
    AI_MODEL = os.getenv('AI_MODEL', 'gemini-3.5-flash-lite').strip()
    GEMINI_API_KEY = os.getenv('GEMINI_API_KEY', '').strip()
    OPENAI_API_KEY = os.getenv('OPENAI_API_KEY', '').strip()
    AI_TIMEOUT_SECONDS = float(os.getenv('AI_TIMEOUT_SECONDS', '20'))

    # Payment Gateway configuration (Razorpay & Stripe)
    RAZORPAY_KEY_ID = os.getenv('RAZORPAY_KEY_ID', '').strip()
    RAZORPAY_KEY_SECRET = os.getenv('RAZORPAY_KEY_SECRET', '').strip()
    RAZORPAY_WEBHOOK_SECRET = os.getenv('RAZORPAY_WEBHOOK_SECRET', '').strip()
    STRIPE_SECRET_KEY = os.getenv('STRIPE_SECRET_KEY', '').strip()
    STRIPE_PUBLISHABLE_KEY = os.getenv('STRIPE_PUBLISHABLE_KEY', '').strip()
    STRIPE_WEBHOOK_SECRET = os.getenv('STRIPE_WEBHOOK_SECRET', '').strip()

    # RBI Account Aggregator integration configuration
    AA_PROVIDER = os.getenv('AA_PROVIDER', 'setu_aa').strip().lower()
    AA_BASE_URL = os.getenv('AA_BASE_URL', '').strip()
    AA_CLIENT_ID = os.getenv('AA_CLIENT_ID', '').strip()
    AA_CLIENT_SECRET = os.getenv('AA_CLIENT_SECRET', '').strip()


class DevelopmentConfig(Config):
    DEBUG = True
    TESTING = False


class ProductionConfig(Config):
    DEBUG = False
    TESTING = False
    SESSION_COOKIE_SECURE = True


class TestingConfig(Config):
    DEBUG = False
    TESTING = True
    CSRF_ENABLED = False
    RATE_LIMIT_ENABLED = False
