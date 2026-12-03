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

    app.secret_key = app.config.get('SECRET_KEY') or os.getenv('SECRET_KEY', 'rupees-finance-tracker-dev-secret-key')
    app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(days=7)

    # Trust reverse proxy headers (HTTPS, Host) in cloud hosting environments
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)

    CORS(app, supports_credentials=True)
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

    @app.after_request
    def apply_security_and_robots_headers(response):
        path = request.path or ''
        protected_paths = (
            '/login', '/register', '/forgot-password', '/pricing', '/select-plan',
            '/dashboard', '/transactions', '/analytics', '/budgets',
            '/ai-budget-planner', '/ai-planner', '/reports', '/calculators',
            '/loan-calculators', '/currency-converter', '/currency',
            '/automation', '/subscription', '/settings', '/onboarding', '/admin',
        )
        if path.startswith('/api/') or path in protected_paths:
            response.headers['X-Robots-Tag'] = 'noindex, nofollow'
        response.headers.setdefault('X-Content-Type-Options', 'nosniff')
        response.headers.setdefault('X-Frame-Options', 'SAMEORIGIN')
        response.headers.setdefault('Referrer-Policy', 'strict-origin-when-cross-origin')
        return response

    from api.router import api_bp
    app.register_blueprint(api_bp)

    from finance_app.main import main_bp
    app.register_blueprint(main_bp)

    return app
