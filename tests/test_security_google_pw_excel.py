"""Comprehensive tests for Task 1 (security remediation), Task 2 (Google registration password setup), and Task 3 (Excel export)."""
from datetime import datetime
from io import BytesIO
from urllib.parse import parse_qs, urlparse

import openpyxl
import pytest

from core.security import verify_password
from db.models import AuditLog, User, UserSession
from finance_app import create_app


# =============================================================================
# TASK 1: SECURITY REMEDIATION REGRESSION TESTS
# =============================================================================

def test_email_change_requires_otp_verification_and_prevents_direct_overwrite(app, auth_client, monkeypatch):
    """PUT /api/profile must reject unverified email changes; OTP flow verifies new address."""
    sent = {}

    def _mock_send_otp(email, code, purpose):
        sent['email'] = email
        sent['code'] = code
        sent['purpose'] = purpose
        return True, ''

    monkeypatch.setattr('services.auth_service.is_email_delivery_configured', lambda: True)
    monkeypatch.setattr('services.auth_service.send_otp_email', _mock_send_otp)

    # Direct unverified change must fail and preserve original email
    bad = auth_client.put('/api/profile', json={'email': 'attacker@example.in'})
    assert bad.status_code == 400
    assert bad.get_json()['code'] == 'EMAIL_VERIFICATION_REQUIRED'
    assert auth_client.get('/api/auth/me').get_json()['email'] == 'testuser@example.in'

    # Request OTP for new email
    req = auth_client.post('/api/profile/email/request', json={'new_email': 'newaddr@example.in'})
    assert req.status_code == 200
    assert sent['email'] == 'newaddr@example.in'
    assert sent['purpose'] == 'email_change'
    # Original email must still be unchanged before verification
    assert auth_client.get('/api/auth/me').get_json()['email'] == 'testuser@example.in'

    # Wrong OTP must fail and preserve original email
    wrong = auth_client.post('/api/profile/email/verify', json={'new_email': 'newaddr@example.in', 'otp_code': '000000'})
    assert wrong.status_code == 400
    assert auth_client.get('/api/auth/me').get_json()['email'] == 'testuser@example.in'

    # Valid OTP updates email and logs audit event without plaintext OTP
    ok = auth_client.post('/api/profile/email/verify', json={'new_email': 'newaddr@example.in', 'otp_code': sent['code']})
    assert ok.status_code == 200
    assert auth_client.get('/api/auth/me').get_json()['email'] == 'newaddr@example.in'

    # Replay must fail
    replay = auth_client.post('/api/profile/email/verify', json={'new_email': 'newaddr@example.in', 'otp_code': sent['code']})
    assert replay.status_code == 400

    with app.app_context():
        ev = AuditLog.query.filter_by(action='EMAIL_CHANGED').first()
        assert ev is not None
        assert sent['code'] not in (ev.details_json or '')


def test_change_password_revokes_previous_sessions_and_rotates_tokens(app, auth_client):
    """Changing password must revoke existing sessions, bump session_version, and rotate cookies."""
    with app.app_context():
        user = User.query.filter_by(username='testuser').first()
        old_sv = user.session_version
        old_sids = [s.session_uid for s in UserSession.query.filter_by(user_id=user.id, revoked_at=None).all()]
        assert len(old_sids) >= 1

    res = auth_client.post('/api/profile/password', json={
        'current_password': 'StrongPass!2026',
        'new_password': 'New#StrongPass99',
    })
    assert res.status_code == 200
    assert res.get_json()['success'] is True

    with app.app_context():
        user = User.query.filter_by(username='testuser').first()
        assert user.session_version == old_sv + 1
        for sid in old_sids:
            s = UserSession.query.filter_by(session_uid=sid).first()
            assert s.revoked_at is not None

    # Current client remains authenticated via rotated cookies
    assert auth_client.get('/api/auth/me').status_code == 200


def test_production_multi_worker_requires_redis(monkeypatch):
    """Multi-worker production mode must fail closed if REDIS_URL is unset."""
    monkeypatch.setenv('WEB_CONCURRENCY', '2')
    monkeypatch.setenv('REDIS_URL', '')
    with pytest.raises(RuntimeError, match='REDIS_URL'):
        create_app({
            'TESTING': False,
            'ENVIRONMENT': 'production',
            'CAPTCHA_ENABLED': True,
            'SECRET_KEY': 'super-strong-production-secret-key-2026',
            'REDIS_URL': '',
        })


# =============================================================================
# TASK 2: GOOGLE REGISTRATION PASSWORD SETUP TESTS
# =============================================================================

def _setup_mock_google(app, monkeypatch, sub, email, name='Google New'):
    app.config['GOOGLE_OAUTH_CLIENT_ID'] = 'mock-cid'
    app.config['GOOGLE_OAUTH_CLIENT_SECRET'] = 'mock-csec'

    class _MockResp:
        status_code = 200
        def json(self):
            return {'access_token': 'ya29.mock', 'id_token': 'mock.jwt'}

    monkeypatch.setattr('api.auth.httpx.post', lambda *a, **kw: _MockResp())
    monkeypatch.setattr('api.auth._verify_google_id_token', lambda tok, cid, nonce: {
        'sub': sub,
        'email': email,
        'email_verified': True,
        'name': name,
        'nonce': nonce,
    })


def test_new_google_registration_password_setup_flow_and_protections(app, monkeypatch):
    """New Google registration redirects to /set-password, enforces strictly 5 criteria, and is single-use."""
    _setup_mock_google(app, monkeypatch, 'g-new-001', 'newgoogle@example.in', 'New Google')

    c = app.test_client()
    # Unauthenticated access to setup API rejected
    assert c.post('/api/auth/google/set-password', json={
        'new_password': 'Valid#Password1', 'repeat_password': 'Valid#Password1'
    }).status_code == 401

    # Click Continue with Google from CREATE ACCOUNT tab (?intent=register)
    init = c.get('/api/auth/google/login?intent=register')
    assert init.status_code == 302
    state = parse_qs(urlparse(init.location).query)['state'][0]

    cb = c.get(f'/api/auth/google/callback?code=ok&state={state}')
    assert cb.status_code == 302
    assert cb.location.endswith('/set-password')

    # Render page & verify exact copy/fields
    page = c.get('/set-password')
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert 'Set Your Password' in html
    assert 'Create a secure password for your Rupees account.' in html
    assert 'Enter your new password.' in html
    assert 'Repeat your password.' in html
    assert 'Set Password &amp; Continue' in html

    # Reject mismatch
    mm = c.post('/api/auth/google/set-password', json={
        'new_password': 'Valid#Password1', 'repeat_password': 'Different#Password1'
    })
    assert mm.status_code == 400
    assert mm.get_json()['code'] == 'PASSWORD_MISMATCH'

    # Reject each of the 5 criteria individually
    bad_passwords = [
        'Short!A1a',         # < 12 chars
        'nouppercase!123',   # no uppercase
        'NOLOWERCASE!123',   # no lowercase
        'NoNumberHere!Ab',   # no digit
        'NoSpecialChar123',  # no special char
    ]
    for bp in bad_passwords:
        r = c.post('/api/auth/google/set-password', json={'new_password': bp, 'repeat_password': bp})
        assert r.status_code == 400, f'Expected rejection for {bp}'
        assert r.get_json()['code'] == 'PASSWORD_POLICY_FAILED'

    # Spaces allowed & preserved without trimming!
    chosen = '  Valid#Pass1234  '
    ok = c.post('/api/auth/google/set-password', json={
        'new_password': chosen,
        'repeat_password': chosen,
    })
    assert ok.status_code == 200
    assert ok.get_json()['redirect_url'] == '/pricing'

    # Verify Argon2id hash stored (never plaintext) & flag cleared
    with app.app_context():
        u = User.query.filter_by(email='newgoogle@example.in').first()
        assert u.needs_password_setup is False
        assert u.password_hash.startswith('$argon2id$')
        assert verify_password(u.password_hash, chosen)
        assert not verify_password(u.password_hash, chosen.strip())
        assert chosen not in (AuditLog.query.filter_by(user_id=u.id, action='GOOGLE_INITIAL_PASSWORD_SET').first().details_json or '')

    # Duplicate / overwrite attempt must be rejected (409)
    dup = c.post('/api/auth/google/set-password', json={
        'new_password': 'Another#Password9', 'repeat_password': 'Another#Password9'
    })
    assert dup.status_code == 409

    # /set-password no longer renders for user who already completed setup
    assert c.get('/set-password').status_code == 302

    # Both email/password login (with exact spaces) AND Google login work afterwards
    assert c.post('/api/logout').status_code == 200
    pw_login = c.post('/api/login', json={'username': 'newgoogle@example.in', 'password': chosen})
    assert pw_login.status_code == 200
    assert c.post('/api/logout').status_code == 200

    init2 = c.get('/api/auth/google/login')
    state2 = parse_qs(urlparse(init2.location).query)['state'][0]
    cb2 = c.get(f'/api/auth/google/callback?code=ok&state={state2}')
    assert cb2.status_code == 302
    assert not cb2.location.endswith('/set-password')


def test_google_login_intent_and_existing_user_skip_password_setup(app, monkeypatch):
    """Existing Google users and Sign-in-tab Google users must not be forced to set a password."""
    _setup_mock_google(app, monkeypatch, 'g-login-002', 'loginonly@example.in', 'Login Only')
    c = app.test_client()
    init = c.get('/api/auth/google/login')  # default intent=login
    state = parse_qs(urlparse(init.location).query)['state'][0]
    cb = c.get(f'/api/auth/google/callback?code=ok&state={state}')
    assert cb.status_code == 302
    assert cb.location.endswith('/pricing')
    assert c.post('/api/auth/google/set-password', json={
        'new_password': 'Valid#Password1', 'repeat_password': 'Valid#Password1'
    }).status_code == 409


# =============================================================================
# TASK 3: PROFESSIONAL EXCEL EXPORT TESTS
# =============================================================================

def test_excel_export_formatting_formula_defense_isolation_and_ui(app, auth_client):
    """Verify /api/export/excel produces a genuine formatted .xlsx with strict user isolation."""
    # Unauthenticated request rejected
    anon = app.test_client()
    assert anon.get('/api/export/excel').status_code == 401

    today = datetime.now().strftime('%Y-%m-%d')
    entries = [
        {'type': 'income', 'amount': '50000.50', 'category': 'Salary', 'date': today, 'description': 'Monthly Pay'},
        {'type': 'expense', 'amount': '1234.56', 'category': 'Groceries', 'date': today, 'description': ''},
        {'type': 'expense', 'amount': '100.00', 'category': 'Dining Out', 'date': today, 'description': '=SUM(1,2)'},
    ]
    for e in entries:
        assert auth_client.post('/api/transaction', json=e).status_code == 200

    # Dashboard Overview recent transactions has Export Excel; Full Ledger keeps Export JSON
    dash_html = auth_client.get('/dashboard').get_data(as_text=True)
    assert 'Export Excel' in dash_html
    assert 'Open Full Ledger' in dash_html

    resp = auth_client.get('/api/export/excel')
    assert resp.status_code == 200
    assert resp.mimetype == 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    assert 'Rupees_Finance_Transactions_' in resp.headers['Content-Disposition']
    assert resp.headers['Content-Disposition'].endswith('.xlsx"')
    assert resp.headers['X-Content-Type-Options'] == 'nosniff'

    wb = openpyxl.load_workbook(BytesIO(resp.data))
    assert 'Transactions' in wb.sheetnames
    assert 'Summary' in wb.sheetnames

    ws = wb['Transactions']
    headers = [ws.cell(row=1, column=i).value for i in range(1, 6)]
    assert headers == ['Date', 'Description', 'Category', 'Type', 'Amount (₹)']
    assert ws.freeze_panes == 'A2'
    assert 'TransactionsTable' in ws.tables

    # Verify rows, empty description, formula injection neutralization & decimal precision
    descs = [ws.cell(row=r, column=2).value for r in range(2, 5)]
    amounts = [ws.cell(row=r, column=5).value for r in range(2, 5)]
    assert "'=SUM(1,2)" in descs
    assert None in descs or '' in descs
    assert sorted(amounts) == [100.0, 1234.56, 50000.5]

    summary = wb['Summary']
    assert summary['B2'].value == 50000.5   # Total Income
    assert summary['B3'].value == 1334.56   # Total Expenses
    assert summary['B4'].value == 48665.94  # Net Cash Flow
    assert summary['B5'].value == 3         # Number of Transactions

    # Cross-user isolation: second user must see 0 exported rows
    other = app.test_client()
    other.post('/api/register', json={'username': 'excelother', 'email': 'excelother@example.in', 'password': 'StrongPass!2026'})
    other.post('/api/login', json={'username': 'excelother', 'password': 'StrongPass!2026'})
    other.post('/api/subscription/activate-free')
    other_wb = openpyxl.load_workbook(BytesIO(other.get('/api/export/excel').data))
    assert other_wb['Summary']['B5'].value == 0


def test_excel_export_large_dataset(auth_client):
    """Exporting 150 transactions succeeds cleanly with accurate Summary totals."""
    today = datetime.now().strftime('%Y-%m-%d')
    for i in range(150):
        auth_client.post('/api/transaction', json={
            'type': 'expense',
            'amount': 10,
            'category': 'Groceries',
            'date': today,
            'description': f'Entry {i}',
        })
    resp = auth_client.get('/api/export/excel')
    assert resp.status_code == 200
    wb = openpyxl.load_workbook(BytesIO(resp.data))
    assert wb['Summary']['B5'].value == 150
    assert wb['Summary']['B3'].value == 1500.0


def test_google_login_persists_across_refresh_and_expired_access_cookie(app, monkeypatch):
    """Sign in with Google -> refresh /dashboard -> remain authenticated even if access JWT expires."""
    from urllib.parse import parse_qs, urlparse
    from core.security import hash_password
    from db.database import db
    from db.models import Role, User
    import api.auth as auth_api

    app.config['GOOGLE_OAUTH_CLIENT_ID'] = 'mock-cid'
    app.config['GOOGLE_OAUTH_CLIENT_SECRET'] = 'mock-csec'

    with app.app_context():
        user_role = Role.query.filter_by(name='user').first()
        u = User(
            public_id='goog_ref_01',
            username='goog_refresh',
            email='googrefresh@example.in',
            password_hash=hash_password('StrongPass!2026'),
            auth_provider='google',
            google_sub='sub-refresh-01',
            needs_password_setup=False,
            email_verified=True,
            is_active=True,
            plan_selection_completed=True,
            role_id=user_role.id,
        )
        db.session.add(u)
        db.session.commit()

    c = app.test_client()
    init_resp = c.get('/api/auth/google/login')
    assert init_resp.status_code == 302
    qs = parse_qs(urlparse(init_resp.headers['Location']).query)
    state = qs['state'][0]
    nonce = qs['nonce'][0]

    class _FakeTokenResp:
        status_code = 200
        def json(self):
            return {'access_token': 'mock-ga', 'id_token': 'mock-id-jwt'}

    monkeypatch.setattr(auth_api.httpx, 'post', lambda *a, **k: _FakeTokenResp())
    monkeypatch.setattr(
        auth_api,
        '_verify_google_id_token',
        lambda tok, cid, expected_nonce: {
            'sub': 'sub-refresh-01',
            'email': 'googrefresh@example.in',
            'email_verified': True,
            'name': 'Google Refresh User',
            'nonce': expected_nonce,
        },
    )

    cb = c.get(f'/api/auth/google/callback?state={state}&code=mock-code')
    assert cb.status_code == 302
    assert cb.headers['Location'].endswith('/dashboard')

    # Immediate refresh on /dashboard and /api/auth/me must stay authenticated
    dash1 = c.get('/dashboard')
    assert dash1.status_code == 200
    me1 = c.get('/api/auth/me')
    assert me1.status_code == 200
    assert me1.get_json()['email'] == 'googrefresh@example.in'

    # Simulate 15-min access JWT expiry/staleness while Flask session + refresh token persist
    c.set_cookie('rf_access_token', 'expired.invalid.jwt', path='/')
    dash2 = c.get('/dashboard')
    assert dash2.status_code == 200
    me2 = c.get('/api/auth/me')
    assert me2.status_code == 200
    assert me2.get_json()['email'] == 'googrefresh@example.in'

    # Refresh endpoint must also succeed and issue fresh cookies
    ref = c.post('/api/auth/refresh', json={})
    assert ref.status_code == 200
    assert ref.get_json()['success'] is True
