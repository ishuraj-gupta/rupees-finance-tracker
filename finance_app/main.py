"""Main page routes, SEO endpoints, and authenticated SaaS views"""
from datetime import datetime, timezone
from flask import Blueprint, Response, current_app, jsonify, redirect, render_template, url_for

from core.finance_tracker import IndianFinanceTracker
from finance_app import get_site_base_url
from services.auth_service import AuthService
from services.entitlement_service import EntitlementService
from services.subscription_service import SubscriptionService

main_bp = Blueprint('main', __name__)
auth_service = AuthService()


@main_bp.route('/')
def index():
    """Entry route: authenticated users go to dashboard/onboarding; visitors see Auth + Plan Overview."""
    user = auth_service.get_current_user_model()
    if user:
        if not user.onboarding_completed:
            return redirect(url_for('main.onboarding'))
        return redirect(url_for('main.dashboard'))
    plans = SubscriptionService.list_plans()
    return render_template('login.html', plans=plans, is_home=True)


@main_bp.route('/login')
def login_page():
    """Authentication page (Sign in, Register, Forgot password)."""
    user = auth_service.get_current_user_model()
    if user:
        return redirect(url_for('main.dashboard'))
    plans = SubscriptionService.list_plans()
    return render_template('login.html', plans=plans, is_home=False)


@main_bp.route('/pricing')
def pricing_page():
    """Dedicated SaaS pricing & feature comparison page."""
    user = auth_service.get_current_user_model()
    ent = EntitlementService.resolve_user_entitlements(user) if user else None
    plans = SubscriptionService.list_plans()
    return render_template('pricing.html', plans=plans, entitlements=ent, is_authenticated=bool(user))


@main_bp.route('/onboarding')
def onboarding():
    """Lightweight first-time welcome and quick-start setup."""
    user = auth_service.get_current_user_model()
    if not user:
        return redirect(url_for('main.login_page'))
    ent = EntitlementService.resolve_user_entitlements(user)
    return render_template('onboarding.html', user=user, entitlements=ent)


@main_bp.route('/dashboard')
def dashboard():
    """Authenticated SaaS application shell."""
    user = auth_service.get_current_user_model()
    if not user:
        return redirect(url_for('main.login_page'))
    categories = IndianFinanceTracker.get_categories()
    ent = EntitlementService.resolve_user_entitlements(user)
    plans = SubscriptionService.list_plans()
    return render_template(
        'dashboard.html',
        categories=categories,
        entitlements=ent,
        plans=plans,
        initial_view='overview',
    )


@main_bp.route('/ai-planner')
def ai_planner_page():
    """Direct route to AI Budget Planner view inside dashboard shell."""
    user = auth_service.get_current_user_model()
    if not user:
        return redirect(url_for('main.login_page'))
    categories = IndianFinanceTracker.get_categories()
    ent = EntitlementService.resolve_user_entitlements(user)
    plans = SubscriptionService.list_plans()
    return render_template(
        'dashboard.html',
        categories=categories,
        entitlements=ent,
        plans=plans,
        initial_view='ai-planner',
    )


@main_bp.route('/admin')
def admin_page():
    """Administrator dashboard route (strictly backend RBAC enforced)."""
    user = auth_service.get_current_user_model()
    if not user:
        return redirect(url_for('main.login_page'))
    if not EntitlementService.is_admin_user(user):
        return redirect(url_for('main.dashboard'))
    categories = IndianFinanceTracker.get_categories()
    ent = EntitlementService.resolve_user_entitlements(user)
    plans = SubscriptionService.list_plans()
    return render_template(
        'dashboard.html',
        categories=categories,
        entitlements=ent,
        plans=plans,
        initial_view='admin',
    )


@main_bp.route('/robots.txt')
def robots_txt():
    """Crawler directives excluding private and authenticated routes."""
    base_url = get_site_base_url(current_app.config)
    lines = [
        'User-agent: *',
        'Allow: /',
        'Allow: /pricing',
        'Disallow: /login',
        'Disallow: /dashboard',
        'Disallow: /onboarding',
        'Disallow: /admin',
        'Disallow: /ai-planner',
        'Disallow: /api/',
        '',
        f'Sitemap: {base_url}/sitemap.xml',
    ]
    return Response('\n'.join(lines) + '\n', mimetype='text/plain; charset=utf-8')


@main_bp.route('/sitemap.xml')
def sitemap_xml():
    """XML Sitemap listing public indexable routes."""
    base_url = get_site_base_url(current_app.config)
    today = datetime.now(timezone.utc).strftime('%Y-%m-%d')
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        '  <url>\n'
        f'    <loc>{base_url}/</loc>\n'
        f'    <lastmod>{today}</lastmod>\n'
        '    <changefreq>weekly</changefreq>\n'
        '    <priority>1.0</priority>\n'
        '  </url>\n'
        '  <url>\n'
        f'    <loc>{base_url}/pricing</loc>\n'
        f'    <lastmod>{today}</lastmod>\n'
        '    <changefreq>weekly</changefreq>\n'
        '    <priority>0.8</priority>\n'
        '  </url>\n'
        '</urlset>\n'
    )
    return Response(xml, mimetype='application/xml; charset=utf-8')


@main_bp.route('/health')
def health():
    """Health check endpoint verifying database connectivity."""
    from sqlalchemy import text
    from db.database import db
    db.session.execute(text('SELECT 1'))
    return jsonify({'status': 'ok', 'database': 'connected'})
