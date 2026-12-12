import json
import os
from core.security import hash_password
from finance_app import create_app


def test_login_page_has_no_demo_account_and_has_intro(client):
    resp = client.get('/')
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert 'Take control of your money with intelligent financial tracking, budgeting, and personalized insights.' in html
    assert 'demo' not in html.lower()

    login_resp = client.get('/login')
    assert login_resp.status_code == 200
    assert login_resp.headers.get('X-Robots-Tag') == 'noindex, nofollow'


def test_unauthenticated_routes_protected(client):
    for route in ['/dashboard', '/pricing', '/select-plan', '/transactions', '/analytics', '/budgets', '/reports', '/calculators', '/currency-converter', '/subscription', '/ai-budget-planner', '/automation', '/settings', '/onboarding', '/admin']:
        resp = client.get(route)
        assert resp.status_code == 302, f'Expected 302 for {route}, got {resp.status_code}'
        assert '/login' in resp.location

    resp_api = client.get('/api/user')
    assert resp_api.status_code == 401
    assert resp_api.headers.get('X-Robots-Tag') == 'noindex, nofollow'


def test_mandatory_auth_first_subscription_first_and_returning_user_journey(client):
    assert client.post('/api/login', json={'username': 'demo', 'password': 'demo123'}).status_code == 401

    # Public routes serve auth screen without sidebar/financial dashboard
    for pub in ['/', '/login', '/register', '/forgot-password']:
        r = client.get(pub)
        assert r.status_code == 200
        h = r.get_data(as_text=True)
        assert 'class="sidebar"' not in h

    # 1. Register -> pending plan selection, redirected to /pricing
    reg = client.post('/api/register', json={
        'username': 'raj',
        'email': 'raj@example.in',
        'password': 'StrongPass!2026'
    })
    assert reg.status_code == 200
    reg_json = reg.get_json()
    assert reg_json['plan_selection_completed'] is False
    assert reg_json['redirect_url'] == '/pricing'

    login = client.post('/api/login', json={'username': 'raj', 'password': 'StrongPass!2026'})
    assert login.status_code == 200
    assert login.get_json()['redirect_url'] == '/pricing'
    assert login.get_json()['onboarding_completed'] is False

    # Cannot jump to dashboard or private APIs before plan selection
    dash_before = client.get('/dashboard')
    assert dash_before.status_code == 302
    assert dash_before.location in ('/pricing', '/select-plan')
    tx_before = client.get('/api/transactions')
    assert tx_before.status_code == 403
    assert tx_before.get_json()['code'] == 'PLAN_SELECTION_REQUIRED'

    # 2. Authenticated /pricing shows all 3 plans & exact CTA buttons
    pricing = client.get('/pricing')
    assert pricing.status_code == 200
    phtml = pricing.get_data(as_text=True)
    assert 'Get Started — Free' in phtml
    assert 'Subscribe to Pro — $6/month' in phtml
    assert 'Subscribe to Premium — $19/month' in phtml

    # Attempting Pro checkout when gateway isn't configured fails safely and keeps user pending on /pricing
    bad_checkout = client.post('/api/subscription/checkout', json={'plan_id': 'pro', 'provider': 'razorpay'})
    assert bad_checkout.status_code == 503
    assert client.get('/api/entitlements').get_json()['entitlements']['plan_id'] == 'pending'

    # 3. Selecting Free activates Free immediately and allows dashboard access
    act = client.post('/api/subscription/activate-free')
    assert act.status_code == 200
    assert act.get_json()['entitlements']['plan_id'] == 'free'
    assert act.get_json()['redirect_url'] == '/dashboard'

    dash = client.get('/dashboard')
    assert dash.status_code == 200
    dhtml = dash.get_data(as_text=True)
    assert 'floating-glass-nav' in dhtml
    assert 'saas-sidebar' not in dhtml
    for dedicated in ['/transactions', '/analytics', '/budgets', '/reports', '/calculators', '/currency-converter', '/subscription', '/settings']:
        assert client.get(dedicated).status_code == 200, f'Expected 200 for {dedicated}'
    # Restricted Pro / Premium / Admin routes must return HTTP 403 via direct URL navigation
    assert client.get('/ai-budget-planner').status_code == 403
    assert client.get('/automation').status_code == 403
    assert client.get('/admin').status_code == 403

    # Complete onboarding
    ob = client.post('/api/onboarding', json={
        'default_monthly_income': 85000,
        'financial_goal': 'Build emergency reserve'
    })
    assert ob.status_code == 200
    assert ob.get_json()['user']['onboarding_completed'] is True

    # Logout and verify returning user skips /pricing directly to /dashboard
    assert client.post('/api/logout').status_code == 200
    assert client.get('/api/user').status_code == 401

    ret_login = client.post('/api/login', json={'username': 'raj', 'password': 'StrongPass!2026'})
    assert ret_login.status_code == 200
    assert ret_login.get_json()['redirect_url'] == '/dashboard'
    assert ret_login.get_json()['plan_selection_completed'] is True
    assert client.post('/api/logout').status_code == 200

    # Password recovery flow
    forgot = client.post('/api/auth/forgot-password', json={'email': 'raj@example.in'})
    assert forgot.status_code == 200
    token = forgot.get_json()['reset_token']
    assert token

    reset = client.post('/api/auth/reset-password', json={
        'token': token,
        'new_password': 'UpdatedPass!2026'
    })
    assert reset.status_code == 200

    # Token cannot be reused
    reuse = client.post('/api/auth/reset-password', json={
        'token': token,
        'new_password': 'AnotherPass!2026'
    })
    assert reuse.status_code == 400

    # Login with new password succeeds and redirects to /dashboard
    login2 = client.post('/api/login', json={'username': 'raj@example.in', 'password': 'UpdatedPass!2026'})
    assert login2.status_code == 200
    assert login2.get_json()['redirect_url'] == '/dashboard'


def test_legacy_json_migration_preserves_existing_records(tmp_path):
    users_file = os.path.join(tmp_path, 'users.json')
    data_dir = os.path.join(tmp_path, 'user_data')
    os.makedirs(data_dir, exist_ok=True)

    with open(users_file, 'w', encoding='utf-8') as f:
        json.dump({
            'ishuraj': {
                'id': 'legacy123',
                'email': 'ishuraj@example.in',
                'password': hash_password('legacy123'),
            }
        }, f)

    with open(os.path.join(data_dir, 'ishuraj_finance.json'), 'w', encoding='utf-8') as f:
        json.dump({
            'transactions': [{
                'id': 987654321,
                'type': 'income',
                'amount': 100.0,
                'category': 'Salary',
                'date': '2026-12-02',
                'description': 'Legacy record',
                'month': '2026-12',
                'year': '2026',
            }]
        }, f)

    app = create_app({
        'TESTING': True,
        'USERS_FILE': users_file,
        'USER_DATA_DIR': data_dir,
        'CSRF_ENABLED': False,
        'RATE_LIMIT_ENABLED': False,
        'CAPTCHA_ENABLED': False,
    })
    c = app.test_client()
    assert c.post('/api/login', json={'username': 'ishuraj', 'password': 'legacy123'}).status_code == 200
    txs = c.get('/api/transactions').get_json()['transactions']
    assert len(txs) == 1
    assert txs[0]['id'] == 987654321
    assert txs[0]['amount'] == 100.0


def test_captcha_bot_protection_and_google_oauth_flow(tmp_path, monkeypatch):
    import base64
    import re
    from urllib.parse import parse_qs, urlparse
    from core.security import captcha_replay_store

    captcha_replay_store.reset()
    app = create_app({
        'TESTING': True,
        'SECRET_KEY': 'captcha-test-secret',
        'USERS_FILE': os.path.join(tmp_path, 'u.json'),
        'USER_DATA_DIR': os.path.join(tmp_path, 'd'),
        'CSRF_ENABLED': False,
        'RATE_LIMIT_ENABLED': False,
        'CAPTCHA_ENABLED': True,
    })
    c = app.test_client()

    # Login page exposes Google button & CAPTCHA box
    home_html = c.get('/').get_data(as_text=True)
    assert 'Continue with Google' in home_html
    assert 'Human Verification' in home_html

    # Missing or wrong CAPTCHA must block registration and login
    no_cap = c.post('/api/register', json={'username': 'botuser', 'email': 'bot@example.in', 'password': 'StrongPass!2026'})
    assert no_cap.status_code == 400
    assert no_cap.get_json()['code'] == 'CAPTCHA_FAILED'

    # Fetch 5-char alphanumeric SVG challenge, decode chars, verify valid & single-use replay rejection
    ch = c.get('/api/auth/captcha').get_json()
    assert ch['enabled'] is True
    svg_xml = base64.b64decode(ch['svg_data_uri'].split(',', 1)[1]).decode('utf-8')
    chars = re.findall(r'>([A-Z0-9])<', svg_xml)
    assert len(chars) == 5
    ans = ''.join(chars)

    # Honeypot trap rejects automated filler even with right answer
    hp = c.post('/api/register', json={
        'username': 'botuser', 'email': 'bot@example.in', 'password': 'StrongPass!2026',
        'website_url': 'https://spam.example',
        'captcha_token': ch['captcha_token'], 'captcha_answer': ans,
    })
    assert hp.status_code == 400

    # Valid challenge succeeds cleanly
    good = c.post('/api/register', json={
        'username': 'humanuser', 'email': 'human@example.in', 'password': 'StrongPass!2026',
        'captcha_token': ch['captcha_token'], 'captcha_answer': ans,
    })
    assert good.status_code == 200
    assert good.get_json()['authenticated'] is True

    # Replaying the exact same solved token must fail
    replay = c.post('/api/login', json={
        'username': 'humanuser', 'password': 'StrongPass!2026',
        'captcha_token': ch['captcha_token'], 'captcha_answer': ans,
    })
    assert replay.status_code == 400
    assert replay.get_json()['code'] == 'CAPTCHA_FAILED'

    # Forgot-password endpoint must also enforce CAPTCHA when CAPTCHA_ENABLED=True
    fp_no_cap = c.post('/api/auth/forgot-password', json={'email': 'human@example.in'})
    assert fp_no_cap.status_code == 400
    assert fp_no_cap.get_json()['code'] == 'CAPTCHA_FAILED'

    # Google OAuth fail-closed when unconfigured
    unconf = c.get('/api/auth/google/login', headers={'Accept': 'application/json'})
    assert unconf.status_code == 503
    assert unconf.get_json()['code'] == 'GOOGLE_OAUTH_NOT_CONFIGURED'

    # Mock configured Google OAuth 2.0 + OIDC + PKCE S256 flow
    app.config['GOOGLE_OAUTH_CLIENT_ID'] = 'mock-google-client-id'
    app.config['GOOGLE_OAUTH_CLIENT_SECRET'] = 'mock-google-secret'

    class _MockResp:
        def __init__(self, code, data):
            self.status_code = code
            self._data = data
        def json(self):
            return self._data

    seen_token_posts = []
    def _mock_post(*a, **kw):
        seen_token_posts.append(kw.get('data') or {})
        return _MockResp(200, {'access_token': 'ya29.mock', 'id_token': 'mock.id.jwt'})

    monkeypatch.setattr('api.auth.httpx.post', _mock_post)
    monkeypatch.setattr('api.auth._verify_google_id_token', lambda tok, cid, nonce: {
        'sub': 'google-sub-999',
        'email': 'googleuser@example.in',
        'email_verified': True,
        'name': 'Google Tester',
        'nonce': nonce,
    })

    g_client = app.test_client()
    init_resp = g_client.get('/api/auth/google/login')
    assert init_resp.status_code == 302
    assert 'accounts.google.com/o/oauth2/v2/auth' in init_resp.location
    qs = parse_qs(urlparse(init_resp.location).query)
    assert qs['code_challenge_method'][0] == 'S256'
    assert qs['code_challenge'][0]
    assert qs['nonce'][0]
    state = qs['state'][0]

    # Tampered state rejected safely
    bad_cb = g_client.get('/api/auth/google/callback?code=abc&state=wrong-state')
    assert bad_cb.status_code == 302
    assert 'auth_error=google_state_invalid' in bad_cb.location

    # Re-initiate & complete valid callback -> sends PKCE code_verifier & lands new user on /pricing
    init_resp2 = g_client.get('/api/auth/google/login')
    state2 = parse_qs(urlparse(init_resp2.location).query)['state'][0]
    cb = g_client.get(f'/api/auth/google/callback?code=validcode&state={state2}')
    assert cb.status_code == 302
    assert cb.location.endswith('/pricing')
    assert seen_token_posts[-1].get('code_verifier')

    # Select Free & verify Google returning login routes straight to /dashboard
    assert g_client.post('/api/subscription/activate-free').status_code == 200
    assert g_client.post('/api/logout').status_code == 200
    init_resp3 = g_client.get('/api/auth/google/login')
    state3 = parse_qs(urlparse(init_resp3.location).query)['state'][0]
    cb2 = g_client.get(f'/api/auth/google/callback?code=validcode&state={state3}')
    assert cb2.status_code == 302
    assert cb2.location.endswith('/dashboard')

    # Google user can download Privacy Export & delete account via "DELETE"
    me_res = g_client.get('/api/auth/me')
    assert me_res.status_code == 200
    assert me_res.get_json()['auth_provider'] == 'google'

    exp_res = g_client.get('/api/privacy/export')
    assert exp_res.status_code == 200
    exp_json = exp_res.get_json()
    assert exp_json['success'] is True
    assert exp_json['profile']['email'] == 'googleuser@example.in'

    bad_del = g_client.post('/api/account/delete', json={'password': 'wrong'})
    assert bad_del.status_code == 400
    good_del = g_client.post('/api/account/delete', json={'password': 'DELETE'})
    assert good_del.status_code == 200
    assert good_del.get_json()['success'] is True


def test_email_otp_registration_and_login_flow(tmp_path, monkeypatch):
    # 1. Fail-closed when email delivery credentials are not configured
    app_unconf = create_app({
        'TESTING': True,
        'USERS_FILE': os.path.join(tmp_path, 'u1.json'),
        'USER_DATA_DIR': os.path.join(tmp_path, 'd1'),
        'CSRF_ENABLED': False,
        'RATE_LIMIT_ENABLED': False,
        'CAPTCHA_ENABLED': False,
    })
    c1 = app_unconf.test_client()
    assert c1.get('/api/auth/otp/status').get_json()['configured'] is False
    unconf = c1.post('/api/auth/otp/send', json={'email': 'otpuser@example.in', 'purpose': 'register'})
    assert unconf.status_code == 503
    assert unconf.get_json()['code'] == 'EMAIL_DELIVERY_NOT_CONFIGURED'

    # Favicon & security headers + restricted CORS check
    fav = c1.get('/favicon.ico')
    assert fav.status_code == 200
    assert 'png' in (fav.content_type or '')
    assert fav.headers.get('X-Content-Type-Options') == 'nosniff'

    evil_cors = c1.get('/api/auth/otp/status', headers={'Origin': 'https://evil-attacker.invalid'})
    assert evil_cors.headers.get('Access-Control-Allow-Origin') != 'https://evil-attacker.invalid'
    assert 'no-store' in (evil_cors.headers.get('Cache-Control') or '')

    # 2. Enforced OTP verification when email provider (Resend / SMTP) is configured
    sent_codes = []
    sent_emails = []

    def fake_resend_post(url, **kw):
        text = kw['json']['text']
        sent_emails.append(kw['json'])
        for tok in text.split():
            if tok.isdigit() and len(tok) == 6:
                sent_codes.append(tok)
        class _Res:
            status_code = 200
        return _Res()

    monkeypatch.setattr('services.email_service.httpx.post', fake_resend_post)
    app_otp = create_app({
        'TESTING': True,
        'SECRET_KEY': 'otp-secret-key',
        'USERS_FILE': os.path.join(tmp_path, 'u2.json'),
        'USER_DATA_DIR': os.path.join(tmp_path, 'd2'),
        'CSRF_ENABLED': False,
        'RATE_LIMIT_ENABLED': False,
        'CAPTCHA_ENABLED': False,
        'RESEND_API_KEY': 're_test_key_123',
        'EMAIL_OTP_MODE': 'auto',
    })
    c2 = app_otp.test_client()
    status = c2.get('/api/auth/otp/status').get_json()
    assert status['configured'] is True
    assert status['required'] is True

    # Missing OTP blocked during registration
    no_otp = c2.post('/api/register', json={'username': 'otpuser', 'email': 'otpuser@example.in', 'password': 'StrongPass!2026'})
    assert no_otp.status_code == 400
    assert no_otp.get_json()['code'] == 'OTP_REQUIRED'

    # Send OTP -> captures real 6-digit code & enforces cooldown on immediate resend
    send_res = c2.post('/api/auth/otp/send', json={'email': 'otpuser@example.in', 'purpose': 'register'})
    assert send_res.status_code == 200
    assert len(sent_codes) == 1
    code1 = sent_codes[-1]

    cooldown_res = c2.post('/api/auth/otp/send', json={'email': 'otpuser@example.in', 'purpose': 'register'})
    assert cooldown_res.status_code == 429
    assert cooldown_res.get_json()['code'] == 'OTP_COOLDOWN'

    # Wrong OTP rejected
    wrong_res = c2.post('/api/register', json={
        'username': 'otpuser', 'email': 'otpuser@example.in', 'password': 'StrongPass!2026', 'otp_code': '000000'
    })
    assert wrong_res.status_code == 400
    assert wrong_res.get_json()['code'] == 'OTP_INVALID'

    # Valid OTP registers & activates session -> redirects to /pricing
    reg_res = c2.post('/api/register', json={
        'username': 'otpuser', 'email': 'otpuser@example.in', 'password': 'StrongPass!2026', 'otp_code': code1
    })
    assert reg_res.status_code == 200
    assert reg_res.get_json()['redirect_url'] == '/pricing'

    # Replaying same OTP fails cleanly
    replay_res = c2.post('/api/auth/otp/login', json={'identifier': 'otpuser@example.in', 'otp_code': code1})
    assert replay_res.status_code == 401

    # Logout and sign in via Email OTP (case-insensitive username lookup)
    assert c2.post('/api/logout').status_code == 200
    assert c2.post('/api/login', json={'username': 'otpuser', 'password': 'StrongPass!2026'}).status_code == 400

    send_login = c2.post('/api/auth/otp/send', json={'identifier': 'OtpUser', 'purpose': 'login'})
    assert send_login.status_code == 200
    code2 = sent_codes[-1]
    otp_login = c2.post('/api/auth/otp/login', json={'identifier': 'otpuser@example.in', 'otp_code': code2})
    assert otp_login.status_code == 200
    assert otp_login.get_json()['redirect_url'] == '/pricing'

    # Forgot password dispatches email when delivery is configured
    forgot = c2.post('/api/auth/forgot-password', json={'email': 'otpuser@example.in'})
    assert forgot.status_code == 200
    assert forgot.get_json()['email_delivery_configured'] is True
    assert any('reset' in m['subject'].lower() for m in sent_emails)


def test_zero_trust_security_architecture(tmp_path, monkeypatch):
    import base64
    import re
    import pyotp
    import pytest
    from db.models import User

    # 1. Production startup guards must fail closed
    with pytest.raises(RuntimeError, match='CAPTCHA_ENABLED'):
        create_app({'TESTING': False, 'ENVIRONMENT': 'production', 'CAPTCHA_ENABLED': False, 'SECRET_KEY': 'x' * 32})

    # 2. Argon2id hashing, password policy & Redis fail-closed outage guard
    app = create_app({
        'TESTING': True,
        'SECRET_KEY': 'zero-trust-secret-key-long',
        'USERS_FILE': os.path.join(tmp_path, 'zt_u.json'),
        'USER_DATA_DIR': os.path.join(tmp_path, 'zt_d'),
        'CSRF_ENABLED': False,
        'RATE_LIMIT_ENABLED': False,
        'CAPTCHA_ENABLED': False,
        'ADMIN_EMAIL': 'ishurajgupta618@gamil.com',
    })
    c = app.test_client()

    # Weak / username-containing passwords rejected
    assert c.post('/api/register', json={'username': 'alice', 'email': 'alice@example.in', 'password': 'short'}).status_code == 400
    assert c.post('/api/register', json={'username': 'alice', 'email': 'alice@example.in', 'password': 'AliceStrong!2026'}).status_code == 400

    # Register valid Argon2id admin user & verify headers
    reg = c.post('/api/register', json={'username': 'ztadmin', 'email': 'ishurajgupta618@gamil.com', 'password': 'Vault!Guard#2026'})
    assert reg.status_code == 200
    assert reg.headers.get('X-Frame-Options') == 'DENY'
    assert 'object-src' in (reg.headers.get('Content-Security-Policy') or '')
    assert 'no-store' in (reg.headers.get('Cache-Control') or '')

    with app.app_context():
        u = User.query.filter_by(username='ztadmin').first()
        assert u.password_hash.startswith('$argon2id$')

    # Refresh token rotation & replay detection
    cookies_1 = c.get_cookie('rf_refresh_token', path='/api')
    assert cookies_1 is not None
    assert c.get_cookie('rf_access_token') is not None
    r1 = c.post('/api/auth/refresh')
    assert r1.status_code == 200
    # Replay the old rotated refresh token -> must revoke session (401 REFRESH_REUSE_DETECTED)
    replay = c.post('/api/auth/refresh', json={'refresh_token': cookies_1.value})
    assert replay.status_code == 401
    assert replay.get_json()['code'] == 'REFRESH_REUSE_DETECTED'

    # Re-login & verify Admin TOTP MFA enrollment, replay check, and challenge
    l1 = c.post('/api/login', json={'username': 'ztadmin', 'password': 'Vault!Guard#2026'})
    assert l1.status_code == 200
    enr = c.post('/api/auth/mfa/totp/enroll').get_json()
    assert enr['success'] is True
    assert len(enr['recovery_codes']) == 8
    secret = enr['otpauth_uri'].split('secret=')[1].split('&')[0]
    code = pyotp.TOTP(secret).now()
    assert c.post('/api/auth/mfa/totp/verify-enroll', json={'code': code}).status_code == 200

    # New admin login requires MFA challenge before accessing /api/admin/overview
    c.post('/api/logout')
    l2 = c.post('/api/login', json={'username': 'ztadmin', 'password': 'Vault!Guard#2026'})
    assert l2.status_code == 200
    assert l2.get_json()['mfa_required'] is True
    assert c.get('/api/admin/overview').status_code == 403
    # Using a single-use recovery code passes MFA & unlocks admin API
    assert c.post('/api/auth/mfa/totp/challenge', json={'code': enr['recovery_codes'][0]}).status_code == 200
    assert c.get('/api/admin/overview').status_code == 200

    # Logout all revokes all sessions cleanly
    assert c.post('/api/auth/logout-all').status_code == 200
    assert c.get('/api/user').status_code == 401

    # Redis unreachable fails closed with HTTP 503 during CAPTCHA check
    app.config['CAPTCHA_ENABLED'] = True
    app.config['REDIS_URL'] = 'redis://127.0.0.1:6399/0'
    ch = c.get('/api/auth/captcha').get_json()
    svg_xml = base64.b64decode(ch['svg_data_uri'].split(',', 1)[1]).decode('utf-8')
    ans = ''.join(re.findall(r'>([A-Z0-9])<', svg_xml))
    outage = c.post('/api/login', json={
        'username': 'ztadmin', 'password': 'Vault!Guard#2026',
        'captcha_token': ch['captcha_token'], 'captcha_answer': ans,
    })
    assert outage.status_code == 503
    assert outage.get_json()['code'] == 'SECURITY_CACHE_UNAVAILABLE'
