"""Main routes for the application"""
from datetime import datetime, timezone
from flask import Blueprint, Response, current_app, jsonify, redirect, render_template, url_for
from core.finance_tracker import IndianFinanceTracker
from finance_app import get_site_base_url
from services.auth_service import AuthService

main_bp = Blueprint('main', __name__)
auth_service = AuthService()


@main_bp.route('/')
def index():
    """Public landing page eligible for search indexing"""
    is_authenticated = bool(auth_service.get_current_user())
    return render_template('index.html', is_authenticated=is_authenticated)


@main_bp.route('/login')
def login_page():
    """Login and registration page"""
    if auth_service.get_current_user():
        return redirect(url_for('main.dashboard'))
    return render_template('login.html')


@main_bp.route('/dashboard')
def dashboard():
    """Authenticated user dashboard"""
    if not auth_service.get_current_user():
        return redirect(url_for('main.login_page'))
    categories = IndianFinanceTracker.get_categories()
    return render_template('dashboard.html', categories=categories)


@main_bp.route('/robots.txt')
def robots_txt():
    """Robots directives excluding private and authenticated routes"""
    base_url = get_site_base_url(current_app.config)
    lines = [
        'User-agent: *',
        'Allow: /',
        'Disallow: /login',
        'Disallow: /dashboard',
        'Disallow: /api/',
        '',
        f'Sitemap: {base_url}/sitemap.xml',
    ]
    return Response('\n'.join(lines) + '\n', mimetype='text/plain; charset=utf-8')


@main_bp.route('/sitemap.xml')
def sitemap_xml():
    """XML Sitemap listing public indexable routes"""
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
        '</urlset>\n'
    )
    return Response(xml, mimetype='application/xml; charset=utf-8')


@main_bp.route('/health')
def health():
    """Health check endpoint for cloud load balancers"""
    return jsonify({'status': 'ok'})
