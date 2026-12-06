"""Authentication, Google OAuth, CAPTCHA, password reset, onboarding, and profile API endpoints"""
import hmac
import secrets
from urllib.parse import urlencode

import httpx
from flask import Blueprint, current_app, jsonify, redirect, request, session, url_for

from core.security import (
    csrf_protect,
    generate_captcha_challenge,
    rate_limit,
    verify_captcha_challenge,
)
from finance_app import get_site_base_url
from services.auth_service import AuthService
from services.entitlement_service import get_authenticated_user, require_auth

auth_bp = Blueprint('auth', __name__)
auth_service = AuthService()


@auth_bp.route('/auth/captcha', methods=['GET'])
@rate_limit(60, 60, 'captcha')
def api_get_captcha():
    if not current_app.config.get('CAPTCHA_ENABLED', True):
        return jsonify({'enabled': False, 'mode': 'disabled'})
    return jsonify({'enabled': True, **generate_captcha_challenge()})


@auth_bp.route('/register', methods=['POST'])
@rate_limit(20, 60, 'register')
def api_register():
    data = request.get_json(silent=True) or {}
    ok_captcha, captcha_err = verify_captcha_challenge(data)
    if not ok_captcha:
        return jsonify({'success': False, 'error': captcha_err, 'code': 'CAPTCHA_FAILED'}), 400

    username = data.get('username')
    email = data.get('email')
    password = data.get('password')

    if not username or not email or not password:
        return jsonify({'success': False, 'error': 'All fields are required'}), 400

    result = auth_service.register(username, email, password)
    return jsonify(result), (200 if result.get('success') else 400)


@auth_bp.route('/login', methods=['POST'])
@rate_limit(30, 60, 'login')
def api_login():
    data = request.get_json(silent=True) or {}
    ok_captcha, captcha_err = verify_captcha_challenge(data)
    if not ok_captcha:
        return jsonify({'success': False, 'error': captcha_err, 'code': 'CAPTCHA_FAILED'}), 400

    username = data.get('username') or data.get('identifier')
    password = data.get('password')

    if not username or not password:
        return jsonify({'success': False, 'error': 'Username and password are required'}), 400

    result = auth_service.login(username, password)
    return jsonify(result), (200 if result.get('success') else 401)


def _google_redirect_uri() -> str:
    configured_base = (current_app.config.get('SITE_URL') or '').strip().rstrip('/')
    if configured_base:
        return f"{configured_base}/api/auth/google/callback"
    return url_for('.api_google_callback', _external=True)


@auth_bp.route('/auth/google/status', methods=['GET'])
def api_google_status():
    configured = bool(
        current_app.config.get('GOOGLE_OAUTH_CLIENT_ID')
        and current_app.config.get('GOOGLE_OAUTH_CLIENT_SECRET')
    )
    return jsonify({'configured': configured})


@auth_bp.route('/auth/google/login', methods=['GET'])
@rate_limit(30, 60, 'google_oauth')
def api_google_login():
    client_id = current_app.config.get('GOOGLE_OAUTH_CLIENT_ID', '')
    client_secret = current_app.config.get('GOOGLE_OAUTH_CLIENT_SECRET', '')
    if not client_id or not client_secret:
        if 'application/json' in (request.headers.get('Accept') or ''):
            return jsonify({
                'success': False,
                'code': 'GOOGLE_OAUTH_NOT_CONFIGURED',
                'error': 'Google Sign-In is not configured on the server yet.',
            }), 503
        return redirect('/login?auth_error=google_not_configured')

    state = secrets.token_urlsafe(24)
    session['google_oauth_state'] = state
    params = {
        'client_id': client_id,
        'redirect_uri': _google_redirect_uri(),
        'response_type': 'code',
        'scope': 'openid email profile',
        'state': state,
        'prompt': 'select_account',
    }
    return redirect('https://accounts.google.com/o/oauth2/v2/auth?' + urlencode(params))


@auth_bp.route('/auth/google/callback', methods=['GET'])
def api_google_callback():
    if request.args.get('error'):
        return redirect('/login?auth_error=google_cancelled')

    expected_state = session.pop('google_oauth_state', None)
    provided_state = request.args.get('state', '')
    code = request.args.get('code', '')
    if not expected_state or not provided_state or not hmac.compare_digest(str(expected_state), str(provided_state)):
        return redirect('/login?auth_error=google_state_invalid')
    if not code:
        return redirect('/login?auth_error=google_code_missing')

    client_id = current_app.config.get('GOOGLE_OAUTH_CLIENT_ID', '')
    client_secret = current_app.config.get('GOOGLE_OAUTH_CLIENT_SECRET', '')
    if not client_id or not client_secret:
        return redirect('/login?auth_error=google_not_configured')

    try:
        token_resp = httpx.post(
            'https://oauth2.googleapis.com/token',
            data={
                'code': code,
                'client_id': client_id,
                'client_secret': client_secret,
                'redirect_uri': _google_redirect_uri(),
                'grant_type': 'authorization_code',
            },
            timeout=15.0,
        )
        token_json = token_resp.json() or {}
        access_token = token_json.get('access_token')
        if token_resp.status_code >= 400 or not access_token:
            return redirect('/login?auth_error=google_token_failed')

        user_resp = httpx.get(
            'https://openidconnect.googleapis.com/v1/userinfo',
            headers={'Authorization': f'Bearer {access_token}'},
            timeout=15.0,
        )
        profile = user_resp.json() or {}
        if user_resp.status_code >= 400 or not profile.get('email') or not profile.get('sub'):
            return redirect('/login?auth_error=google_profile_failed')
        if profile.get('email_verified') is False:
            return redirect('/login?auth_error=google_email_unverified')

        result = auth_service.login_or_register_google_user(
            google_sub=str(profile['sub']),
            email=str(profile['email']),
            full_name=str(profile.get('name', '')),
        )
        if not result.get('success'):
            return redirect('/login?auth_error=google_login_failed')
        return redirect(result.get('redirect_url') or '/dashboard')
    except Exception:
        return redirect('/login?auth_error=google_network_error')


@auth_bp.route('/logout', methods=['POST'])
@csrf_protect
def api_logout():
    return jsonify(auth_service.logout())


@auth_bp.route('/user', methods=['GET'])
@auth_bp.route('/auth/me', methods=['GET'])
def api_get_user():
    user = auth_service.get_current_user()
    if not user:
        return jsonify({'success': False, 'error': 'Not authenticated'}), 401
    return jsonify(user)


@auth_bp.route('/auth/forgot-password', methods=['POST'])
@rate_limit(10, 60, 'forgot_pw')
def api_forgot_password():
    data = request.get_json(silent=True) or {}
    result = auth_service.request_password_reset(data.get('email', ''))
    return jsonify(result), (200 if result.get('success') else 400)


@auth_bp.route('/auth/reset-password', methods=['POST'])
@rate_limit(10, 60, 'reset_pw')
def api_reset_password():
    data = request.get_json(silent=True) or {}
    result = auth_service.reset_password(data.get('token', ''), data.get('new_password', ''))
    return jsonify(result), (200 if result.get('success') else 400)


@auth_bp.route('/profile', methods=['PUT'])
@require_auth
@csrf_protect
def api_update_profile():
    user = get_authenticated_user()
    data = request.get_json(silent=True) or {}
    result = auth_service.update_profile(user, data)
    return jsonify(result), (200 if result.get('success') else 400)


@auth_bp.route('/profile/password', methods=['POST'])
@require_auth
@csrf_protect
def api_change_password():
    user = get_authenticated_user()
    data = request.get_json(silent=True) or {}
    result = auth_service.change_password(
        user,
        data.get('current_password', ''),
        data.get('new_password', ''),
    )
    return jsonify(result), (200 if result.get('success') else 400)


@auth_bp.route('/onboarding', methods=['POST'])
@require_auth
@csrf_protect
def api_complete_onboarding():
    user = get_authenticated_user()
    data = request.get_json(silent=True) or {}
    payload = {
        'onboarding_completed': True,
        'financial_goal': data.get('financial_goal', ''),
    }
    if data.get('default_monthly_income') not in (None, ''):
        payload['default_monthly_income'] = data.get('default_monthly_income')
    result = auth_service.update_profile(user, payload)
    return jsonify(result), (200 if result.get('success') else 400)


@auth_bp.route('/account/delete', methods=['POST'])
@require_auth
@csrf_protect
def api_delete_account():
    user = get_authenticated_user()
    data = request.get_json(silent=True) or {}
    result = auth_service.delete_account(user, data.get('password', ''))
    return jsonify(result), (200 if result.get('success') else 400)
