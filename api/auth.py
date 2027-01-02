"""Authentication, PKCE OIDC Google OAuth, Single-Use CAPTCHA, Email OTP, Sessions & TOTP MFA API endpoints"""
import base64
import hashlib
import json
import secrets
from urllib.parse import urlencode

import httpx
import jwt
from flask import Blueprint, current_app, jsonify, make_response, redirect, request, url_for

from core.observability import traced_span
from core.resilience import get_breaker, resilient_call
from core.security import (
    clear_auth_cookies,
    cache_pop,
    cache_set,
    csrf_protect,
    generate_captcha_challenge,
    get_json_dict,
    rate_limit,
    set_auth_cookies,
    verify_captcha_challenge,
)
from services.auth_service import AuthService
from services.email_service import is_email_delivery_configured
from services.entitlement_service import (
    get_authenticated_user,
    require_auth,
    require_recent_auth,
)

auth_bp = Blueprint('auth', __name__)
auth_service = AuthService()

GOOGLE_JWKS_URL = 'https://www.googleapis.com/oauth2/v3/certs'
_jwks_client = None


def _get_google_jwks_client():
    global _jwks_client
    if _jwks_client is None:
        _jwks_client = jwt.PyJWKClient(GOOGLE_JWKS_URL)
    return _jwks_client


def _attach_tokens_and_respond(result: dict, status: int = 200):
    tokens = result.pop('_tokens', None)
    resp = make_response(jsonify(result), status)
    if tokens and status < 400 and result.get('success'):
        set_auth_cookies(
            resp,
            access_token=tokens['access_token'],
            refresh_token=tokens['refresh_token'],
            csrf_token=tokens['csrf_token'],
            max_age_days=tokens.get('cookie_days', 7),
        )
    return resp


def _verify_google_id_token(id_token: str, client_id: str, expected_nonce: str) -> dict:
    """Cryptographically verify Google OIDC id_token RS256 signature, aud, iss, exp, and nonce."""
    signing_key = _get_google_jwks_client().get_signing_key_from_jwt(id_token)
    claims = jwt.decode(
        id_token,
        signing_key.key,
        algorithms=['RS256'],
        audience=client_id,
        issuer=['https://accounts.google.com', 'accounts.google.com'],
        options={'require': ['exp', 'iat', 'sub', 'aud', 'iss']},
    )
    if expected_nonce and claims.get('nonce') != expected_nonce:
        raise ValueError('Google OIDC nonce mismatch.')
    return claims


def _google_redirect_uri() -> str:
    configured_base = (current_app.config.get('SITE_URL') or '').strip().rstrip('/')
    if configured_base:
        candidate = f"{configured_base}/api/auth/google/callback"
    else:
        candidate = url_for('.api_google_callback', _external=True)
        if candidate.startswith('http://') and not ('localhost' in candidate or '127.0.0.1' in candidate):
            candidate = 'https://' + candidate[len('http://'):]

    allow_raw = (current_app.config.get('GOOGLE_REDIRECT_URI_ALLOWLIST') or '').strip()
    if allow_raw:
        allowed = {u.strip().rstrip('/') for u in allow_raw.split(',') if u.strip()}
        if candidate.rstrip('/') not in allowed:
            raise ValueError('Redirect URI is not in GOOGLE_REDIRECT_URI_ALLOWLIST.')
    return candidate


# =============================================================================
# 1. Built-in 5-Char SVG CAPTCHA
# =============================================================================

@auth_bp.route('/auth/captcha', methods=['GET'])
@rate_limit(60, 60, 'captcha')
def api_get_captcha():
    if not current_app.config.get('CAPTCHA_ENABLED', True):
        return jsonify({'enabled': False, 'mode': 'disabled'})
    return jsonify({'enabled': True, **generate_captcha_challenge()})


# =============================================================================
# 2. Email OTP & Pending Registration Flow
# =============================================================================

@auth_bp.route('/auth/otp/status', methods=['GET'])
def api_otp_status():
    return jsonify({
        'configured': is_email_delivery_configured(),
        'required': auth_service.is_email_otp_required(),
    })


@auth_bp.route('/auth/otp/send', methods=['POST'])
@auth_bp.route('/auth/otp/resend', methods=['POST'])
@rate_limit(10, 60, 'otp_send')
def api_send_otp():
    data = get_json_dict()
    if str(data.get('website_url', '')).strip():
        return jsonify({'success': False, 'error': 'Automated submission blocked.', 'code': 'CAPTCHA_FAILED'}), 400
    if data.get('flow_token'):
        payload, status = auth_service.resend_flow_otp(str(data.get('flow_token') or ''))
        return jsonify(payload), status
    identifier = data.get('email') or data.get('identifier') or data.get('username') or ''
    purpose = str(data.get('purpose') or 'login').strip().lower()
    if purpose not in ('register', 'login', 'recovery'):
        return jsonify({'success': False, 'error': 'Invalid OTP purpose.'}), 400
    payload, status = auth_service.send_email_otp(identifier, purpose=purpose, allow_inactive_user=(purpose == 'register'))
    return jsonify(payload), status


@auth_bp.route('/auth/otp/login', methods=['POST'])
@rate_limit(20, 60, 'otp_login')
def api_login_with_otp():
    data = get_json_dict()
    ok_captcha, captcha_err = verify_captcha_challenge(data)
    if not ok_captcha:
        return jsonify({'success': False, 'error': captcha_err, 'code': 'CAPTCHA_FAILED'}), 400
    identifier = data.get('email') or data.get('identifier') or data.get('username') or ''
    otp_code = data.get('otp_code') or ''
    result = auth_service.login_with_email_otp(identifier, otp_code)
    return _attach_tokens_and_respond(result, 200 if result.get('success') else 401)


@auth_bp.route('/auth/register/start', methods=['POST'])
@rate_limit(15, 60, 'register_start')
def api_register_start():
    data = get_json_dict()
    ok_captcha, captcha_err = verify_captcha_challenge(data)
    if not ok_captcha:
        return jsonify({'success': False, 'error': captcha_err, 'code': 'CAPTCHA_FAILED'}), 400
    payload, status = auth_service.register_start(
        username=data.get('username', ''),
        email=data.get('email', ''),
        password=data.get('password', ''),
        phone_number=data.get('phone_number', ''),
    )
    return jsonify(payload), status


@auth_bp.route('/auth/register/verify-email', methods=['POST'])
@rate_limit(15, 60, 'register_verify')
def api_register_verify_email():
    data = get_json_dict()
    payload, status = auth_service.register_verify_email_challenge(
        challenge_id=str(data.get('challenge_id') or ''),
        flow_token=str(data.get('flow_token') or ''),
        otp=str(data.get('otp') or data.get('otp_code') or ''),
    )
    return _attach_tokens_and_respond(payload, status)


@auth_bp.route('/auth/register/verify-phone', methods=['POST'])
@rate_limit(15, 60, 'register_verify')
def api_register_verify_phone():
    data = get_json_dict()
    payload, status = auth_service.register_verify_phone_challenge(
        challenge_id=str(data.get('challenge_id') or ''),
        flow_token=str(data.get('flow_token') or ''),
        otp=str(data.get('otp') or data.get('otp_code') or ''),
    )
    return _attach_tokens_and_respond(payload, status)


@auth_bp.route('/auth/register/verify-otp', methods=['POST'])
@rate_limit(15, 60, 'register_verify')
def api_register_verify_otp():
    data = get_json_dict()
    if data.get('flow_token') and data.get('challenge_id'):
        payload, status = auth_service.register_verify_email_challenge(
            challenge_id=str(data.get('challenge_id') or ''),
            flow_token=str(data.get('flow_token') or ''),
            otp=str(data.get('otp') or data.get('otp_code') or ''),
        )
        return _attach_tokens_and_respond(payload, status)
    payload, status = auth_service.register_verify_otp(
        email=data.get('email', ''),
        otp_code=data.get('otp_code', ''),
    )
    return _attach_tokens_and_respond(payload, status)


@auth_bp.route('/auth/login/email', methods=['POST'])
@rate_limit(20, 60, 'login_email_2fa')
def api_login_email_2fa():
    data = get_json_dict()
    ok_captcha, captcha_err = verify_captcha_challenge(data)
    if not ok_captcha:
        return jsonify({'success': False, 'error': captcha_err, 'code': 'CAPTCHA_FAILED'}), 400
    payload, status = auth_service.start_password_2fa_login(
        identifier=data.get('email') or data.get('identifier') or data.get('username') or '',
        password=data.get('password', ''),
        channel='email',
        remember_me=bool(data.get('remember_me', False)),
    )
    return jsonify(payload), status


@auth_bp.route('/auth/login/phone', methods=['POST'])
@rate_limit(20, 60, 'login_phone_2fa')
def api_login_phone_2fa():
    data = get_json_dict()
    ok_captcha, captcha_err = verify_captcha_challenge(data)
    if not ok_captcha:
        return jsonify({'success': False, 'error': captcha_err, 'code': 'CAPTCHA_FAILED'}), 400
    payload, status = auth_service.start_password_2fa_login(
        identifier=data.get('phone_number') or data.get('phone') or data.get('identifier') or '',
        password=data.get('password', ''),
        channel='sms',
        remember_me=bool(data.get('remember_me', False)),
    )
    return jsonify(payload), status


@auth_bp.route('/auth/login/verify-otp', methods=['POST'])
@rate_limit(20, 60, 'login_verify_2fa')
def api_login_verify_otp():
    data = get_json_dict()
    payload, status = auth_service.verify_login_2fa_challenge(
        challenge_id=str(data.get('challenge_id') or ''),
        flow_token=str(data.get('flow_token') or ''),
        otp=str(data.get('otp') or data.get('otp_code') or ''),
    )
    return _attach_tokens_and_respond(payload, status)


@auth_bp.route('/register', methods=['POST'])
@rate_limit(20, 60, 'register')
def api_register():
    data = get_json_dict()
    ok_captcha, captcha_err = verify_captcha_challenge(data)
    if not ok_captcha:
        return jsonify({'success': False, 'error': captcha_err, 'code': 'CAPTCHA_FAILED'}), 400

    username = data.get('username')
    email = data.get('email')
    password = data.get('password')

    if not username or not email or not password:
        return jsonify({'success': False, 'error': 'All fields are required'}), 400

    otp_code = str(data.get('otp_code') or '').strip()
    email_verified = False
    if auth_service.is_email_otp_required() or otp_code:
        if not otp_code:
            return jsonify({
                'success': False,
                'code': 'OTP_REQUIRED',
                'error': 'Verify your email with the 6-digit OTP code before creating your account.',
            }), 400
        ok_otp, otp_err, _ = auth_service.verify_email_otp(email, otp_code, purpose='register')
        if not ok_otp:
            return jsonify({'success': False, 'code': 'OTP_INVALID', 'error': otp_err}), 400
        email_verified = True

    result = auth_service.register(username, email, password, email_verified=email_verified)
    status = 200 if result.get('success') else (409 if result.get('code') == 'EMAIL_EXISTS' else 400)
    return _attach_tokens_and_respond(result, status)


@auth_bp.route('/login', methods=['POST'])
@rate_limit(30, 60, 'login')
def api_login():
    data = get_json_dict()
    ok_captcha, captcha_err = verify_captcha_challenge(data)
    if not ok_captcha:
        return jsonify({'success': False, 'error': captcha_err, 'code': 'CAPTCHA_FAILED'}), 400

    username = data.get('username') or data.get('identifier')
    password = data.get('password')
    remember_me = bool(data.get('remember_me', False))

    if not username or not password:
        return jsonify({'success': False, 'error': 'Username and password are required'}), 400

    otp_code = str(data.get('otp_code') or '').strip()
    if auth_service.is_email_otp_required() or otp_code:
        if not otp_code:
            return jsonify({
                'success': False,
                'code': 'OTP_REQUIRED',
                'error': 'Enter the 6-digit Email OTP verification code.',
            }), 400
        ok_otp, otp_err, _ = auth_service.verify_email_otp(username, otp_code, purpose='login')
        if not ok_otp:
            return jsonify({'success': False, 'code': 'OTP_INVALID', 'error': otp_err}), 401

    result = auth_service.login(username, password, remember_me=remember_me)
    status = 200 if result.get('success') else (423 if result.get('code') == 'ACCOUNT_LOCKED' else 401)
    return _attach_tokens_and_respond(result, status)


# =============================================================================
# 3. Google Sign-In (OAuth 2.0 + OIDC + PKCE S256)
# =============================================================================

@auth_bp.route('/auth/google/status', methods=['GET'])
def api_google_status():
    configured = bool(
        current_app.config.get('GOOGLE_OAUTH_CLIENT_ID')
        and current_app.config.get('GOOGLE_OAUTH_CLIENT_SECRET')
    )
    return jsonify({'configured': configured})


@auth_bp.route('/auth/google/login', methods=['GET'])
@auth_bp.route('/auth/google/start', methods=['GET'])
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

    try:
        redirect_uri = _google_redirect_uri()
    except ValueError:
        return jsonify({'success': False, 'error': 'Disallowed redirect URI', 'code': 'GOOGLE_REDIRECT_FORBIDDEN'}), 400

    state = secrets.token_urlsafe(24)
    nonce = secrets.token_urlsafe(24)
    code_verifier = secrets.token_urlsafe(48)
    challenge_digest = hashlib.sha256(code_verifier.encode('ascii')).digest()
    code_challenge = base64.urlsafe_b64encode(challenge_digest).rstrip(b'=').decode('ascii')

    intent = (request.args.get('intent') or 'login').strip().lower()
    if intent not in ('login', 'register'):
        intent = 'login'
    client_mode = 'android' if (request.args.get('client') or '').strip().lower() == 'android' else 'web'

    cache_set(
        f'g_oauth:{state}',
        json.dumps({
            'nonce': nonce,
            'code_verifier': code_verifier,
            'redirect_uri': redirect_uri,
            'intent': intent,
            'client': client_mode,
        }),
        ttl_seconds=600,
    )

    params = {
        'client_id': client_id,
        'redirect_uri': redirect_uri,
        'response_type': 'code',
        'scope': 'openid email profile',
        'state': state,
        'nonce': nonce,
        'code_challenge': code_challenge,
        'code_challenge_method': 'S256',
        'prompt': 'select_account',
    }
    return redirect('https://accounts.google.com/o/oauth2/v2/auth?' + urlencode(params))


@auth_bp.route('/auth/google/callback', methods=['GET'])
def api_google_callback():
    if request.args.get('error'):
        return redirect('/login?auth_error=google_cancelled')

    provided_state = request.args.get('state', '')
    code = request.args.get('code', '')
    raw_oauth = cache_pop(f'g_oauth:{provided_state}') if provided_state else None
    if not raw_oauth:
        return redirect('/login?auth_error=google_state_invalid')
    if not code:
        return redirect('/login?auth_error=google_code_missing')

    oauth_ctx = json.loads(raw_oauth)
    is_android = oauth_ctx.get('client') == 'android'

    def _err_redirect(err_code: str):
        if is_android:
            return redirect(f'rupeesfinance://auth/callback?error={err_code}')
        return redirect(f'/login?auth_error={err_code}')

    client_id = current_app.config.get('GOOGLE_OAUTH_CLIENT_ID', '')
    client_secret = current_app.config.get('GOOGLE_OAUTH_CLIENT_SECRET', '')
    if not client_id or not client_secret:
        return _err_redirect('google_not_configured')

    try:
        breaker = get_breaker('google_oauth', failure_threshold=5, recovery_timeout=30.0)
        with traced_span('google_oauth.token_exchange'):
            token_resp = resilient_call(
                breaker,
                lambda: httpx.post(
                    'https://oauth2.googleapis.com/token',
                    data={
                        'code': code,
                        'client_id': client_id,
                        'client_secret': client_secret,
                        'redirect_uri': oauth_ctx['redirect_uri'],
                        'code_verifier': oauth_ctx['code_verifier'],
                        'grant_type': 'authorization_code',
                    },
                    timeout=15.0,
                ),
                idempotent=False,
            )
        token_json = token_resp.json() or {}
        access_token = token_json.get('access_token')
        id_token_jwt = token_json.get('id_token')
        if token_resp.status_code >= 400 or (not access_token and not id_token_jwt):
            return _err_redirect('google_token_failed')

        profile = {}
        if not id_token_jwt:
            return _err_redirect('google_token_failed')
        try:
            profile = _verify_google_id_token(id_token_jwt, client_id, oauth_ctx['nonce'])
        except Exception:
            return _err_redirect('google_token_failed')

        if not profile.get('email') or not profile.get('sub'):
            return _err_redirect('google_profile_failed')
        if profile.get('email_verified') is not True:
            return _err_redirect('google_email_unverified')

        result = auth_service.login_or_register_google_user(
            google_sub=str(profile['sub']),
            email=str(profile['email']),
            full_name=str(profile.get('name', '')),
            intent=str(oauth_ctx.get('intent', 'login')),
        )
        if not result.get('success'):
            code = result.get('code')
            if code == 'GOOGLE_ACCOUNT_MISMATCH':
                err_code = 'google_account_mismatch'
            elif code == 'ACCOUNT_SUSPENDED':
                err_code = 'google_account_suspended'
            else:
                err_code = 'google_login_failed'
            return _err_redirect(err_code)

        if is_android:
            mob_code = secrets.token_urlsafe(32)
            cache_set(f'g_mob:{mob_code}', json.dumps(result), ttl_seconds=60)
            return redirect(f'rupeesfinance://auth/callback?code={mob_code}')

        tokens = result.pop('_tokens', None)
        resp = make_response(redirect(result.get('redirect_url') or '/dashboard'))
        if tokens:
            set_auth_cookies(resp, tokens['access_token'], tokens['refresh_token'], tokens['csrf_token'], tokens['cookie_days'])
        return resp
    except Exception:
        return _err_redirect('google_network_error')


@auth_bp.route('/auth/google/mobile-exchange', methods=['POST'])
@rate_limit(20, 60, 'google_mobile_exch')
def api_google_mobile_exchange():
    data = get_json_dict()
    mob_code = str(data.get('code') or '').strip()
    if not mob_code or len(mob_code) > 128:
        return jsonify({'success': False, 'error': 'Invalid mobile OAuth exchange code.'}), 400
    raw = cache_pop(f'g_mob:{mob_code}')
    if not raw:
        return jsonify({'success': False, 'error': 'Google sign-in session expired. Please try again.'}), 401
    try:
        result = json.loads(raw)
    except ValueError:
        return jsonify({'success': False, 'error': 'Corrupted sign-in payload.'}), 400
    return _attach_tokens_and_respond(result, 200)


# =============================================================================
# 4. Session Refresh, Logout, Active Sessions, Reauth & Admin TOTP MFA
# =============================================================================

@auth_bp.route('/auth/refresh', methods=['POST'])
@rate_limit(30, 60, 'refresh')
@csrf_protect
def api_refresh():
    data = get_json_dict()
    raw_rt = data.get('refresh_token') or request.cookies.get('rf_refresh_token') or ''
    payload, status = auth_service.refresh_session(raw_rt)
    if status >= 400:
        resp = make_response(jsonify(payload), status)
        clear_auth_cookies(resp)
        return resp
    return _attach_tokens_and_respond(payload, status)


@auth_bp.route('/logout', methods=['POST'])
@csrf_protect
def api_logout():
    resp = make_response(jsonify(auth_service.logout()), 200)
    clear_auth_cookies(resp)
    return resp


@auth_bp.route('/auth/logout-all', methods=['POST'])
@require_auth
@csrf_protect
def api_logout_all():
    user = get_authenticated_user()
    resp = make_response(jsonify(auth_service.logout_all(user)), 200)
    clear_auth_cookies(resp)
    return resp


@auth_bp.route('/auth/sessions', methods=['GET'])
@require_auth
def api_list_sessions():
    user = get_authenticated_user()
    return jsonify({'success': True, 'sessions': auth_service.list_sessions(user)})


@auth_bp.route('/auth/sessions/<session_uid>/revoke', methods=['POST'])
@require_auth
@csrf_protect
def api_revoke_session(session_uid):
    user = get_authenticated_user()
    payload, status = auth_service.revoke_session(user, session_uid)
    return jsonify(payload), status


@auth_bp.route('/auth/reauthenticate', methods=['POST'])
@require_auth
@rate_limit(10, 60, 'reauth')
@csrf_protect
def api_reauthenticate():
    user = get_authenticated_user()
    data = get_json_dict()
    payload, status = auth_service.reauthenticate(
        user,
        password=data.get('password', ''),
        totp_code=data.get('totp_code', ''),
    )
    if status >= 400 and payload.get('code') == 'ACCOUNT_LOCKED':
        resp = make_response(jsonify(payload), status)
        clear_auth_cookies(resp)
        return resp
    return jsonify(payload), status


@auth_bp.route('/auth/mfa/totp/enroll', methods=['POST'])
@require_recent_auth(15)
@csrf_protect
def api_mfa_enroll_start():
    user = get_authenticated_user()
    payload, status = auth_service.mfa_enroll_start(user)
    return jsonify(payload), status


@auth_bp.route('/auth/mfa/totp/verify-enroll', methods=['POST'])
@require_recent_auth(15)
@csrf_protect
def api_mfa_enroll_verify():
    user = get_authenticated_user()
    data = get_json_dict()
    payload, status = auth_service.mfa_enroll_verify(user, data.get('code', ''))
    return jsonify(payload), status


@auth_bp.route('/auth/mfa/totp/challenge', methods=['POST'])
@require_auth
@rate_limit(10, 60, 'mfa_challenge')
@csrf_protect
def api_mfa_challenge():
    user = get_authenticated_user()
    data = get_json_dict()
    payload, status = auth_service.mfa_challenge(user, data.get('code', ''))
    return _attach_tokens_and_respond(payload, status)


# =============================================================================
# 5. User Profile, Recovery, Privacy Export & Account Deletion
# =============================================================================

@auth_bp.route('/user', methods=['GET'])
@auth_bp.route('/auth/me', methods=['GET'])
@auth_bp.route('/users/me', methods=['GET'])
def api_get_user():
    user = auth_service.get_current_user()
    if not user:
        return jsonify({'success': False, 'error': 'Not authenticated'}), 401
    return jsonify(user)


@auth_bp.route('/auth/recovery/request', methods=['POST'])
@rate_limit(10, 60, 'recovery_req')
def api_recovery_request():
    data = get_json_dict()
    if current_app.config.get('CAPTCHA_ENABLED', True):
        ok_cap, cap_err = verify_captcha_challenge(data)
        if not ok_cap:
            return jsonify({'success': False, 'error': cap_err, 'code': 'CAPTCHA_FAILED'}), 400
    target = data.get('target') or data.get('email') or data.get('phone_number') or ''
    payload, status = auth_service.request_recovery_challenge(target)
    return jsonify(payload), status


@auth_bp.route('/auth/forgot-password', methods=['POST'])
@rate_limit(10, 60, 'forgot_pw')
def api_forgot_password():
    data = get_json_dict()
    if current_app.config.get('CAPTCHA_ENABLED', True):
        ok_cap, cap_err = verify_captcha_challenge(data)
        if not ok_cap:
            return jsonify({'success': False, 'error': cap_err, 'code': 'CAPTCHA_FAILED'}), 400
    result = auth_service.request_password_reset(data.get('email', ''))
    return jsonify(result), (200 if result.get('success') else 400)


@auth_bp.route('/auth/reset-password', methods=['POST'])
@auth_bp.route('/auth/recovery/reset-password', methods=['POST'])
@rate_limit(10, 60, 'reset_pw')
def api_reset_password():
    data = get_json_dict()
    if data.get('flow_token') and data.get('challenge_id'):
        payload, status = auth_service.confirm_recovery_challenge(
            challenge_id=str(data.get('challenge_id') or ''),
            flow_token=str(data.get('flow_token') or ''),
            otp=str(data.get('otp') or data.get('otp_code') or ''),
            new_password=data.get('new_password', ''),
        )
        resp = make_response(jsonify(payload), status)
        if status < 400 and payload.get('success'):
            clear_auth_cookies(resp)
        return resp
    if data.get('otp_code') and data.get('email'):
        payload, status = auth_service.reset_password_with_otp(
            data.get('email', ''),
            data.get('otp_code', ''),
            data.get('new_password', ''),
        )
        return jsonify(payload), status
    result = auth_service.reset_password(data.get('token', ''), data.get('new_password', ''))
    return jsonify(result), (200 if result.get('success') else 400)


@auth_bp.route('/profile', methods=['PUT'])
@require_auth
@csrf_protect
def api_update_profile():
    user = get_authenticated_user()
    data = get_json_dict()
    result = auth_service.update_profile(user, data)
    return jsonify(result), (200 if result.get('success') else 400)


@auth_bp.route('/auth/google/set-password', methods=['POST'])
@require_auth
@rate_limit(10, 60, 'google_set_pw')
@csrf_protect
def api_google_set_password():
    user = get_authenticated_user()
    data = get_json_dict()
    payload, status = auth_service.set_initial_google_password(
        user,
        new_password=data.get('new_password', ''),
        repeat_password=data.get('repeat_password', ''),
        setup_token=str(data.get('setup_token') or ''),
    )
    return _attach_tokens_and_respond(payload, status)


@auth_bp.route('/profile/email/request', methods=['POST'])
@require_recent_auth(15)
@rate_limit(10, 60, 'email_change')
@csrf_protect
def api_request_email_change():
    user = get_authenticated_user()
    data = get_json_dict()
    payload, status = auth_service.request_email_change(user, data.get('new_email', ''))
    return jsonify(payload), status


@auth_bp.route('/profile/email/verify', methods=['POST'])
@require_recent_auth(15)
@rate_limit(15, 60, 'email_change_verify')
@csrf_protect
def api_verify_email_change():
    user = get_authenticated_user()
    data = get_json_dict()
    payload, status = auth_service.verify_email_change(
        user,
        new_email=data.get('new_email', ''),
        otp_code=data.get('otp_code', ''),
    )
    return jsonify(payload), status


@auth_bp.route('/users/me/contact/email/request', methods=['POST'])
@require_recent_auth(15)
@rate_limit(10, 60, 'contact_email_req')
@csrf_protect
def api_user_contact_email_request():
    user = get_authenticated_user()
    data = get_json_dict()
    payload, status = auth_service.request_contact_change_challenge(user, 'email', data.get('new_email', ''))
    return jsonify(payload), status


@auth_bp.route('/users/me/contact/email/verify', methods=['POST'])
@require_recent_auth(15)
@rate_limit(15, 60, 'contact_email_verify')
@csrf_protect
def api_user_contact_email_verify():
    user = get_authenticated_user()
    data = get_json_dict()
    payload, status = auth_service.verify_contact_change_challenge(
        user,
        channel='email',
        challenge_id=str(data.get('challenge_id') or ''),
        flow_token=str(data.get('flow_token') or ''),
        otp=str(data.get('otp') or data.get('otp_code') or ''),
    )
    return jsonify(payload), status


@auth_bp.route('/users/me/contact/phone/request', methods=['POST'])
@require_recent_auth(15)
@rate_limit(10, 60, 'contact_phone_req')
@csrf_protect
def api_user_contact_phone_request():
    user = get_authenticated_user()
    data = get_json_dict()
    payload, status = auth_service.request_contact_change_challenge(user, 'sms', data.get('new_phone', ''))
    return jsonify(payload), status


@auth_bp.route('/users/me/contact/phone/verify', methods=['POST'])
@require_recent_auth(15)
@rate_limit(15, 60, 'contact_phone_verify')
@csrf_protect
def api_user_contact_phone_verify():
    user = get_authenticated_user()
    data = get_json_dict()
    payload, status = auth_service.verify_contact_change_challenge(
        user,
        channel='sms',
        challenge_id=str(data.get('challenge_id') or ''),
        flow_token=str(data.get('flow_token') or ''),
        otp=str(data.get('otp') or data.get('otp_code') or ''),
    )
    return jsonify(payload), status


@auth_bp.route('/profile/password', methods=['POST'])
@require_recent_auth(15)
@csrf_protect
def api_change_password():
    user = get_authenticated_user()
    data = get_json_dict()
    result = auth_service.change_password(
        user,
        data.get('current_password', ''),
        data.get('new_password', ''),
    )
    return _attach_tokens_and_respond(result, (200 if result.get('success') else 400))


@auth_bp.route('/onboarding', methods=['POST'])
@require_auth
@csrf_protect
def api_complete_onboarding():
    user = get_authenticated_user()
    data = get_json_dict()
    payload = {
        'onboarding_completed': True,
        'financial_goal': data.get('financial_goal', ''),
    }
    if data.get('default_monthly_income') not in (None, ''):
        payload['default_monthly_income'] = data.get('default_monthly_income')
    result = auth_service.update_profile(user, payload)
    return jsonify(result), (200 if result.get('success') else 400)


@auth_bp.route('/privacy/export', methods=['GET'])
@require_auth
@rate_limit(20, 60, 'privacy_export')
def api_privacy_export():
    """Export complete user-owned personal financial records (DPDP / GDPR data portability)."""
    import json as _json
    from datetime import datetime, timezone
    from db.models import AIBudgetPlan, Budget, FinancialConsent, Transaction, UserSubscription

    user = get_authenticated_user()
    subs = UserSubscription.query.filter_by(user_id=user.id).order_by(UserSubscription.created_at.desc()).all()
    txs = Transaction.query.filter_by(user_id=user.id).order_by(Transaction.date.desc(), Transaction.id.desc()).all()
    budgets = Budget.query.filter_by(user_id=user.id).order_by(Budget.month_year.desc()).all()
    ai_plans = AIBudgetPlan.query.filter_by(user_id=user.id).order_by(AIBudgetPlan.created_at.desc()).all()
    consents = FinancialConsent.query.filter_by(user_id=user.id).order_by(FinancialConsent.created_at.desc()).all()

    return jsonify({
        'success': True,
        'exported_at': datetime.now(timezone.utc).isoformat(),
        'profile': {
            'id': user.public_id,
            'username': user.username,
            'email': user.email,
            'auth_provider': user.auth_provider,
            'email_verified': bool(user.email_verified),
            'default_monthly_income': user.default_monthly_income,
            'financial_goal': user.financial_goal,
            'created_at': user.created_at.isoformat() if user.created_at else None,
        },
        'subscriptions': [
            {
                'subscription_id': s.subscription_id,
                'plan_id': s.plan_id,
                'status': s.status,
                'billing_cycle': s.billing_cycle,
                'payment_provider': s.payment_provider,
                'start_date': s.start_date.isoformat() if s.start_date else None,
                'renewal_date': s.renewal_date.isoformat() if s.renewal_date else None,
            }
            for s in subs
        ],
        'transactions': [
            {
                'id': t.id,
                'type': t.type,
                'amount': t.amount,
                'category': t.category,
                'date': t.date,
                'description': t.description,
                'currency': t.currency,
                'gst_amount': t.gst_amount,
                'source': t.source,
            }
            for t in txs
        ],
        'budgets': [
            {
                'month_year': b.month_year,
                'total_budget': b.total_budget,
                'categories': _json.loads(b.categories_json or '{}'),
            }
            for b in budgets
        ],
        'ai_budget_plans': [
            {
                'plan_uid': p.plan_uid,
                'period_type': p.period_type,
                'month_year': p.month_year,
                'monthly_income': p.monthly_income,
                'savings_target_percent': p.savings_target_percent,
                'financial_goals': p.financial_goals,
                'applied_to_budget': bool(p.applied_to_budget),
            }
            for p in ai_plans
        ],
        'financial_consents': [
            {
                'consent_uid': c.consent_uid,
                'provider': c.provider,
                'institution_name': c.institution_name,
                'status': c.status,
                'purpose': c.purpose,
                'created_at': c.created_at.isoformat() if c.created_at else None,
            }
            for c in consents
        ],
    })


@auth_bp.route('/account/delete', methods=['POST'])
@require_auth
@csrf_protect
def api_delete_account():
    user = get_authenticated_user()
    data = get_json_dict()
    result = auth_service.delete_account(user, data.get('password', ''))
    resp = make_response(jsonify(result), (200 if result.get('success') else 400))
    if result.get('success'):
        clear_auth_cookies(resp)
    return resp
