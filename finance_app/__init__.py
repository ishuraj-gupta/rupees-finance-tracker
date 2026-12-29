"""Rupees Finance Tracker - Main Application Package"""
import os
import sys
from datetime import timedelta
from flask import Flask, request
from flask_cors import CORS
from werkzeug.middleware.proxy_fix import ProxyFix

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)


def get_site_base_url(app_config=None) -> str:
    """Resolve canonical base URL from SITE_URL env or current request."""
    cfg = app_config or {}
    configured = (cfg.get('SITE_URL') or '').strip().rstrip('/')
    if configured:
        return configured
    return request.url_root.rstrip('/')


def _allowed_cors_origins(app_config) -> list[str]:
    origins = {
        'https://localhost',
        'capacitor://localhost',
        'http://localhost',
        'http://localhost:5000',
        'http://127.0.0.1:5000',
    }
    site_url = (app_config.get('SITE_URL') or '').strip().rstrip('/')
    if site_url:
        origins.add(site_url)
    extra = (os.getenv('CORS_ORIGINS', '') or '').strip()
    for part in extra.split(','):
        if part.strip():
            origins.add(part.strip().rstrip('/'))
    return sorted(origins)


def _validate_production_guards(app):
    env = (app.config.get('ENVIRONMENT') or 'development').strip().lower()
    if env != 'production' or app.config.get('TESTING'):
        return
    if not app.config.get('CAPTCHA_ENABLED', True):
        raise RuntimeError('SECURITY GUARD: CAPTCHA_ENABLED must be true in production.')
    sec = str(app.config.get('SECRET_KEY') or '')
    if sec == 'rupees-finance-tracker-dev-secret-key' or len(sec) < 32:
        raise RuntimeError('SECURITY GUARD: A strong non-default SECRET_KEY (>=32 chars) is required in production.')
    raw_cors = (os.getenv('CORS_ORIGINS', '') or '').strip()
    if '*' in [p.strip() for p in raw_cors.split(',') if p.strip()]:
        raise RuntimeError('SECURITY GUARD: Wildcard CORS origin "*" is forbidden in production.')
    if not (app.config.get('FIELD_ENCRYPTION_KEY') or '').strip():
        app.logger.warning(
            'SECURITY NOTICE: FIELD_ENCRYPTION_KEY is not set; field encryption derives from SECRET_KEY.'
        )
    redis_url = (app.config.get('REDIS_URL') or '').strip()
    require_redis = os.getenv('REQUIRE_REDIS', '').strip().lower() == 'true'
    try:
        workers = int(os.getenv('WEB_CONCURRENCY', '1') or '1')
    except ValueError:
        workers = 1
    if not redis_url:
        if require_redis or workers > 1:
            raise RuntimeError(
                'SECURITY GUARD: REDIS_URL is required in multi-worker production deployments (or when REQUIRE_REDIS=true).'
            )
        app.logger.warning(
            'SECURITY NOTICE: REDIS_URL is not set; distributed security state uses process-local memory (single-worker only).'
        )


def create_app(test_config=None):
    """Application factory pattern"""
    app = Flask(
        __name__,
        template_folder=os.path.join(BASE_DIR, 'templates'),
        static_folder=os.path.join(BASE_DIR, 'static'),
    )

    from finance_app.config import Config
    app.config.from_object(Config)
    if test_config:
        app.config.update(test_config)

    _validate_production_guards(app)

    app.secret_key = app.config.get('SECRET_KEY') or os.getenv('SECRET_KEY', 'rupees-finance-tracker-dev-secret-key')
    app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(days=7)

    # Trust reverse proxy headers (HTTPS, Host) in cloud hosting environments
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)

    CORS(app, origins=_allowed_cors_origins(app.config), supports_credentials=True)
    os.makedirs(app.config['USER_DATA_DIR'], exist_ok=True)

    # Initialize SQLAlchemy database & run safe migrations
    from db.database import init_db
    init_db(app)

    @app.context_processor
    def inject_global_context():
        from core.security import get_or_create_csrf_token
        return {
            'site_base_url': get_site_base_url(app.config),
            'google_site_verification': app.config.get('GOOGLE_SITE_VERIFICATION', ''),
            'csrf_token_value': get_or_create_csrf_token(),
        }

    @app.before_request
    def init_request_observability():
        from core.observability import start_request_trace
        start_request_trace()

    @app.after_request
    def apply_security_and_robots_headers(response):
        path = request.path or ''
        protected_paths = (
            '/login', '/register', '/forgot-password', '/set-password', '/pricing', '/select-plan',
            '/dashboard', '/transactions', '/analytics', '/budgets',
            '/ai-budget-planner', '/ai-planner', '/reports', '/calculators',
            '/loan-calculators', '/currency-converter', '/currency',
            '/automation', '/subscription', '/settings', '/onboarding', '/admin',
        )
        if path.startswith('/api/') or path in protected_paths:
            response.headers['X-Robots-Tag'] = 'noindex, nofollow'
            response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate'
            response.headers['Vary'] = 'Cookie, Authorization'
        response.headers.setdefault('X-Content-Type-Options', 'nosniff')
        response.headers.setdefault('X-Frame-Options', 'DENY')
        response.headers.setdefault('X-Permitted-Cross-Domain-Policies', 'none')
        if path.startswith('/api/'):
            response.headers.setdefault('Cross-Origin-Resource-Policy', 'same-origin')
        response.headers.setdefault('Referrer-Policy', 'strict-origin-when-cross-origin')
        response.headers.setdefault('Permissions-Policy', 'camera=(), microphone=(), geolocation=()')
        response.headers.setdefault('Cross-Origin-Opener-Policy', 'same-origin-allow-popups')
        response.headers.setdefault(
            'Content-Security-Policy',
            "default-src 'self'; "
            "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://challenges.cloudflare.com https://checkout.razorpay.com; "
            "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
            "font-src 'self' https://fonts.gstatic.com data:; "
            "img-src 'self' data: blob: https:; "
            "connect-src 'self' https://api.razorpay.com https://challenges.cloudflare.com; "
            "frame-src 'self' https://challenges.cloudflare.com https://api.razorpay.com https://checkout.stripe.com; "
            "object-src 'none'; base-uri 'self'; frame-ancestors 'none';",
        )
        if app.config.get('SESSION_COOKIE_SECURE') or request.is_secure:
            response.headers.setdefault('Strict-Transport-Security', 'max-age=31536000; includeSubDomains')
        from core.observability import finish_request_trace
        return finish_request_trace(response)

    from core.security import CacheUnavailableError
    from flask import jsonify

    @app.errorhandler(CacheUnavailableError)
    def handle_cache_unavailable(err):
        return jsonify({'success': False, 'error': str(err), 'code': 'SECURITY_CACHE_UNAVAILABLE'}), 503

    @app.errorhandler(413)
    def handle_payload_too_large(err):
        if (request.path or '').startswith('/api/'):
            return jsonify({'success': False, 'error': 'Request payload too large.', 'code': 'PAYLOAD_TOO_LARGE'}), 413
        return 'Payload Too Large', 413

    @app.errorhandler(500)
    def handle_internal_error(err):
        if (request.path or '').startswith('/api/'):
            return jsonify({'success': False, 'error': 'Internal server error', 'code': 'INTERNAL_ERROR'}), 500
        return 'Internal Server Error', 500

    from api.router import api_bp
    app.register_blueprint(api_bp)

    from finance_app.main import main_bp
    app.register_blueprint(main_bp)

    return app
