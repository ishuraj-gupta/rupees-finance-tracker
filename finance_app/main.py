"""Main page routes, centralized route protection, and SEO endpoints"""
from datetime import datetime, timezone
from flask import Blueprint, Response, current_app, jsonify, redirect, render_template, url_for

from core.finance_tracker import IndianFinanceTracker
from finance_app import get_site_base_url
from services.auth_service import AuthService
from services.email_service import is_email_delivery_configured
from services.entitlement_service import EntitlementService
from services.payment_service import PaymentService
from services.subscription_service import SubscriptionService

main_bp = Blueprint('main', __name__)
auth_service = AuthService()


PAGE_TITLES = {
    'overview': 'Overview',
    'transactions': 'Transactions',
    'analytics': 'Analytics',
    'budgets': 'Budgets',
    'ai-planner': 'AI Budget Planner',
    'reports': 'Financial Reports',
    'calculators': 'Loan Calculators',
    'currency': 'Currency Converter',
    'automation': 'Automation',
    'savings-goals': 'Savings Goals',
    'iou-ledger': 'Lending & Borrowing',
    'subscription': 'Subscription & Billing',
    'settings': 'Settings',
    'admin': 'Admin Console',
}


def _needs_google_password_setup(user) -> bool:
    return bool(user and (user.auth_provider or 'password') == 'google' and bool(user.needs_password_setup))


def _render_protected_dashboard(view_name: str, required_feature: str | None = None,
                               required_plan: str | None = None, admin_only: bool = False):
    user = auth_service.get_current_user_model()
    if not user:
        return redirect(url_for('main.login_page'))
    if _needs_google_password_setup(user):
        return redirect(url_for('main.set_password_page'))

    is_admin = EntitlementService.is_admin_user(user)
    if not user.plan_selection_completed and not is_admin:
        return redirect(url_for('main.pricing_page'))

    if admin_only and not is_admin:
        return render_template(
            'upgrade_required.html',
            title='Administrator Access Required',
            message='This page is restricted to authorized system administrators.',
            required_plan='Admin',
            back_url='/dashboard',
        ), 403

    if required_feature and not EntitlementService.has_feature(user, required_feature):
        plan_label = 'Premium Automation ($19/month)' if required_plan == 'premium' else 'Pro AI Planner ($6/month)'
        return render_template(
            'upgrade_required.html',
            title=f'{plan_label} Required',
            message=f'Your current subscription does not include this feature. Upgrade to {plan_label} to unlock it.',
            required_plan=plan_label,
            back_url='/pricing',
        ), 403

    categories = IndianFinanceTracker.get_categories()
    ent = EntitlementService.resolve_user_entitlements(user)
    plans = SubscriptionService.list_plans()
    return render_template(
        'dashboard.html',
        categories=categories,
        entitlements=ent,
        plans=plans,
        initial_view=view_name,
        page_title=PAGE_TITLES.get(view_name, 'Workspace'),
    )


def _login_template_context(is_home: bool = False, auth_tab: str = 'login') -> dict:
    plans = SubscriptionService.list_plans()
    google_ready = bool(
        current_app.config.get('GOOGLE_OAUTH_CLIENT_ID')
        and current_app.config.get('GOOGLE_OAUTH_CLIENT_SECRET')
    )
    return {
        'plans': plans,
        'is_home': is_home,
        'auth_tab': auth_tab,
        'google_oauth_configured': google_ready,
        'captcha_enabled': bool(current_app.config.get('CAPTCHA_ENABLED', True)),
        'turnstile_site_key': current_app.config.get('TURNSTILE_SITE_KEY', ''),
        'email_otp_configured': is_email_delivery_configured(),
        'email_otp_required': auth_service.is_email_otp_required(),
    }


@main_bp.route('/')
def index():
    """First screen: authentication page for visitors; redirects authenticated users by subscription state."""
    user = auth_service.get_current_user_model()
    if user:
        if _needs_google_password_setup(user):
            return redirect(url_for('main.set_password_page'))
        if not user.plan_selection_completed and not EntitlementService.is_admin_user(user):
            return redirect(url_for('main.pricing_page'))
        return redirect(url_for('main.dashboard'))
    return render_template('login.html', **_login_template_context(is_home=True, auth_tab='login'))


@main_bp.route('/login')
def login_page():
    user = auth_service.get_current_user_model()
    if user:
        if _needs_google_password_setup(user):
            return redirect(url_for('main.set_password_page'))
        if not user.plan_selection_completed and not EntitlementService.is_admin_user(user):
            return redirect(url_for('main.pricing_page'))
        return redirect(url_for('main.dashboard'))
    return render_template('login.html', **_login_template_context(is_home=False, auth_tab='login'))


@main_bp.route('/register')
def register_page():
    user = auth_service.get_current_user_model()
    if user:
        if _needs_google_password_setup(user):
            return redirect(url_for('main.set_password_page'))
        if not user.plan_selection_completed and not EntitlementService.is_admin_user(user):
            return redirect(url_for('main.pricing_page'))
        return redirect(url_for('main.dashboard'))
    return render_template('login.html', **_login_template_context(is_home=False, auth_tab='register'))


@main_bp.route('/forgot-password')
def forgot_password_page():
    user = auth_service.get_current_user_model()
    if user:
        if _needs_google_password_setup(user):
            return redirect(url_for('main.set_password_page'))
        return redirect(url_for('main.dashboard'))
    return render_template('login.html', **_login_template_context(is_home=False, auth_tab='login'))


@main_bp.route('/set-password')
def set_password_page():
    """Post-Google-registration initial password setup page (eligible new Google users only)."""
    user = auth_service.get_current_user_model()
    if not user:
        return redirect(url_for('main.login_page'))
    if not _needs_google_password_setup(user):
        if not user.plan_selection_completed and not EntitlementService.is_admin_user(user):
            return redirect(url_for('main.pricing_page'))
        return redirect(url_for('main.dashboard'))
    setup_token = auth_service.issue_google_password_setup_token(user)
    return render_template('set_password.html', user=user, setup_token=setup_token)


@main_bp.route('/pricing')
@main_bp.route('/select-plan')
def pricing_page():
    """Second screen: Authenticated subscription selection and plan management."""
    user = auth_service.get_current_user_model()
    if not user:
        return redirect(url_for('main.login_page'))
    if _needs_google_password_setup(user):
        return redirect(url_for('main.set_password_page'))
    ent = EntitlementService.resolve_user_entitlements(user)
    plans = SubscriptionService.list_plans()
    gateways = PaymentService.gateway_status()
    return render_template(
        'pricing.html',
        plans=plans,
        entitlements=ent,
        gateways=gateways,
        is_authenticated=True,
        is_initial_selection=(not ent['plan_selection_completed']),
    )


@main_bp.route('/onboarding')
def onboarding():
    user = auth_service.get_current_user_model()
    if not user:
        return redirect(url_for('main.login_page'))
    if _needs_google_password_setup(user):
        return redirect(url_for('main.set_password_page'))
    if not user.plan_selection_completed and not EntitlementService.is_admin_user(user):
        return redirect(url_for('main.pricing_page'))
    ent = EntitlementService.resolve_user_entitlements(user)
    return render_template('onboarding.html', user=user, entitlements=ent)


@main_bp.route('/dashboard')
def dashboard():
    return _render_protected_dashboard('overview')


@main_bp.route('/transactions')
def transactions_page():
    return _render_protected_dashboard('transactions', required_feature='transaction_management', required_plan='free')


@main_bp.route('/analytics')
def analytics_page():
    return _render_protected_dashboard('analytics', required_feature='financial_analytics', required_plan='free')


@main_bp.route('/budgets')
def budgets_page():
    return _render_protected_dashboard('budgets', required_feature='basic_budget_planning', required_plan='free')


@main_bp.route('/ai-budget-planner')
@main_bp.route('/ai-planner')
def ai_planner_page():
    return _render_protected_dashboard('ai-planner', required_feature='ai_monthly_planner', required_plan='pro')


@main_bp.route('/reports')
def reports_page():
    return _render_protected_dashboard('reports', required_feature='financial_analytics', required_plan='free')


@main_bp.route('/calculators')
@main_bp.route('/loan-calculators')
def calculators_page():
    return _render_protected_dashboard('calculators')


@main_bp.route('/currency-converter')
@main_bp.route('/currency')
def currency_page():
    return _render_protected_dashboard('currency')


@main_bp.route('/automation')
def automation_page():
    return _render_protected_dashboard('automation', required_feature='automatic_transaction_tracking', required_plan='premium')


@main_bp.route('/savings-goals')
def savings_goals_page():
    return _render_protected_dashboard('savings-goals')


@main_bp.route('/iou-ledger')
def iou_ledger_page():
    return _render_protected_dashboard('iou-ledger')


@main_bp.route('/iou/verify/<token>', methods=['GET', 'POST'])
def iou_public_verify_page(token):
    from flask import request
    from services.iou_service import IOUService
    if request.method == 'POST':
        choice = (request.form.get('choice') or '').strip().lower()
        res, status = IOUService.submit_verification_response(token, choice)
        return render_template('iou_verify.html', token=token, result=res, ctx={'valid': False}), (200 if status < 400 else status)
    ctx, status = IOUService.get_verification_context(token)
    return render_template('iou_verify.html', token=token, ctx=ctx, result=None), (200 if status == 200 else status)


@main_bp.route('/iou/opt-out/<token>', methods=['GET'])
def iou_opt_out_page(token):
    from services.iou_service import IOUService
    res, status = IOUService.opt_out_recipient(token)
    return render_template('iou_verify.html', token=token, ctx={'valid': False}, result=res, opted_out=True), (200 if status == 200 else status)


@main_bp.route('/subscription')
def subscription_page():
    return _render_protected_dashboard('subscription')


@main_bp.route('/settings')
def settings_page():
    return _render_protected_dashboard('settings')


@main_bp.route('/admin')
def admin_page():
    """Dedicated private owner-only control center (zero markup exposed to ordinary users)."""
    from flask import g, session
    user = auth_service.get_current_user_model()
    if not user:
        return redirect(url_for('main.login_page'))
    if not EntitlementService.is_admin_user(user):
        return render_template(
            'upgrade_required.html',
            title='Access Denied',
            message='You do not have permission to access this resource.',
            required_plan='Restricted',
            back_url='/dashboard',
        ), 403
    if user.mfa_enabled:
        sess = getattr(g, 'current_session', None)
        claims = getattr(g, 'auth_claims', None) or {}
        mfa_ok = bool(claims.get('mfa')) or bool(sess and sess.mfa_verified) or bool(session.get('mfa_verified'))
        if not mfa_ok:
            return render_template(
                'upgrade_required.html',
                title='MFA Verification Required',
                message='Complete TOTP multi-factor authentication to enter the control center.',
                required_plan='MFA',
                back_url='/dashboard',
            ), 403
    return render_template('admin_control_center.html', owner=user)


@main_bp.route('/robots.txt')
def robots_txt():
    base_url = get_site_base_url(current_app.config)
    lines = [
        'User-agent: *',
        'Allow: /',
        'Allow: /privacy-policy',
        'Allow: /account-deletion',
        'Disallow: /login',
        'Disallow: /register',
        'Disallow: /forgot-password',
        'Disallow: /pricing',
        'Disallow: /select-plan',
        'Disallow: /dashboard',
        'Disallow: /transactions',
        'Disallow: /analytics',
        'Disallow: /budgets',
        'Disallow: /ai-budget-planner',
        'Disallow: /ai-planner',
        'Disallow: /reports',
        'Disallow: /calculators',
        'Disallow: /currency-converter',
        'Disallow: /automation',
        'Disallow: /subscription',
        'Disallow: /settings',
        'Disallow: /onboarding',
        'Disallow: /admin',
        'Disallow: /api/',
        '',
        f'Sitemap: {base_url}/sitemap.xml',
    ]
    return Response('\n'.join(lines) + '\n', mimetype='text/plain; charset=utf-8')


@main_bp.route('/privacy-policy')
def privacy_policy():
    return render_template('privacy_policy.html')


@main_bp.route('/account-deletion')
def account_deletion():
    return render_template('account_deletion.html')


@main_bp.route('/.well-known/assetlinks.json')
def android_asset_links():
    """Android App Links verification manifest for com.istaron.rupeesfinance."""
    import os
    raw = os.getenv('ANDROID_APP_LINKS_SHA256', '').strip()
    fingerprints = [fp.strip() for fp in raw.split(',') if fp.strip()]
    if not fingerprints:
        return jsonify([]), 200
    return jsonify([{
        'relation': ['delegate_permission/common.handle_all_urls'],
        'target': {
            'namespace': 'android_app',
            'package_name': os.getenv('GOOGLE_PLAY_PACKAGE_NAME', 'com.istaron.rupeesfinance'),
            'sha256_cert_fingerprints': fingerprints,
        },
    }]), 200


@main_bp.route('/sitemap.xml')
def sitemap_xml():
    import html
    base_url = html.escape(get_site_base_url(current_app.config), quote=True)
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
        f'    <loc>{base_url}/privacy-policy</loc>\n'
        f'    <lastmod>{today}</lastmod>\n'
        '    <changefreq>monthly</changefreq>\n'
        '    <priority>0.5</priority>\n'
        '  </url>\n'
        '  <url>\n'
        f'    <loc>{base_url}/account-deletion</loc>\n'
        f'    <lastmod>{today}</lastmod>\n'
        '    <changefreq>monthly</changefreq>\n'
        '    <priority>0.5</priority>\n'
        '  </url>\n'
        '</urlset>\n'
    )
    return Response(xml, mimetype='application/xml; charset=utf-8')


@main_bp.route('/favicon.ico')
def favicon():
    import os
    png_path = os.path.join(current_app.static_folder, 'img', 'favicon.png')
    with open(png_path, 'rb') as f:
        data = f.read()
    resp = Response(data, mimetype='image/png')
    resp.headers['Cache-Control'] = 'public, max-age=86400'
    return resp


@main_bp.route('/health')
def health():
    from sqlalchemy import text
    from db.database import db
    try:
        db.session.execute(text('SELECT 1'))
        try:
            from core.security import cache_set_nx
            from services.iou_service import IOUService
            if not current_app.config.get('TESTING') and cache_set_nx('iou_rem_tick', '1', 300):
                IOUService.process_due_reminders()
        except Exception:
            pass
        return jsonify({'status': 'ok'}), 200
    except Exception:
        return jsonify({'status': 'degraded'}), 503
