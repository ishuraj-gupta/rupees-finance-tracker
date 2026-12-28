"""Regression & security tests for Master Audit remediation (F-01 through F-09)."""
import hashlib
import hmac
import json
import os
import re
from datetime import datetime, timezone
from io import BytesIO
from urllib.parse import parse_qs, urlparse

import openpyxl
import pytest

from core.security import rate_limiter, verify_password
from db.database import db
from db.models import Budget, Payment, Transaction, User, UserSession, UserSubscription
from finance_app import create_app


def _mock_google(app, monkeypatch, sub, email, name='Google Audit'):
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


def test_f01_google_set_password_bypass_blocked_token_single_use_and_rotation(app, monkeypatch):
    """F-01: Enforce /set-password redirect, short-lived single-use setup_token, and session rotation."""
    anon = app.test_client()
    redir = anon.get('/set-password')
    assert redir.status_code == 302
    assert redir.location.endswith('/login')

    _mock_google(app, monkeypatch, 'g-audit-001', 'gaudit@example.in', 'Google Audit')
    c = app.test_client()
    init = c.get('/api/auth/google/login?intent=register')
    state = parse_qs(urlparse(init.location).query)['state'][0]
    cb = c.get(f'/api/auth/google/callback?code=ok&state={state}')
    assert cb.status_code == 302
    assert cb.location.endswith('/set-password')

    # Bypass attempts on other pages must redirect back to /set-password until completed
    for path in ('/', '/login', '/register', '/pricing', '/onboarding', '/dashboard'):
        r = c.get(path)
        assert r.status_code == 302, f'Expected redirect on {path}'
        assert r.location.endswith('/set-password'), f'Expected /set-password redirect on {path}, got {r.location}'

    # Capture old session UID and extract single-use setup_token from /set-password HTML
    html = c.get('/set-password').get_data(as_text=True)
    m = re.search(r'id="setupToken"\s+value="([^"]+)"', html)
    assert m and len(m.group(1)) >= 20
    setup_token = m.group(1)

    with app.app_context():
        u = User.query.filter_by(email='gaudit@example.in').first()
        old_sids = [s.session_uid for s in UserSession.query.filter_by(user_id=u.id, revoked_at=None).all()]
        assert len(old_sids) >= 1
        old_sv = u.session_version

    # Wrong/forged setup_token must be rejected without clearing needs_password_setup
    bad_tok = c.post('/api/auth/google/set-password', json={
        'new_password': 'Strong#AuditPass1',
        'repeat_password': 'Strong#AuditPass1',
        'setup_token': 'forged-invalid-token',
    })
    assert bad_tok.status_code == 400
    assert bad_tok.get_json()['code'] == 'SETUP_TOKEN_INVALID'

    # Valid submission succeeds, rotates session & revokes prior sessions
    ok = c.post('/api/auth/google/set-password', json={
        'new_password': 'Strong#AuditPass1',
        'repeat_password': 'Strong#AuditPass1',
        'setup_token': setup_token,
    })
    assert ok.status_code == 200
    assert ok.get_json()['redirect_url'] == '/pricing'

    with app.app_context():
        u = User.query.filter_by(email='gaudit@example.in').first()
        assert u.needs_password_setup is False
        assert u.session_version == old_sv + 1
        assert verify_password(u.password_hash, 'Strong#AuditPass1')
        for sid in old_sids:
            assert UserSession.query.filter_by(session_uid=sid).first().revoked_at is not None

    # Replaying the same setup_token must fail (409 because flag cleared)
    replay = c.post('/api/auth/google/set-password', json={
        'new_password': 'Another#AuditPass2',
        'repeat_password': 'Another#AuditPass2',
        'setup_token': setup_token,
    })
    assert replay.status_code == 409

    # Session remains valid via rotated cookies and can access /pricing
    assert c.get('/pricing').status_code == 200


def test_f02_session_fixation_cleared_and_payload_size_limit(tmp_path):
    """F-02: Pre-auth session keys cleared on login; oversized payloads return 413 JSON."""
    rate_limiter.reset()
    a = create_app({
        'TESTING': True,
        'SECRET_KEY': 'f02-test-secret-key-2026-very-long',
        'USERS_FILE': os.path.join(tmp_path, 'u.json'),
        'USER_DATA_DIR': os.path.join(tmp_path, 'd'),
        'CSRF_ENABLED': False,
        'RATE_LIMIT_ENABLED': False,
        'CAPTCHA_ENABLED': False,
        'MAX_CONTENT_LENGTH': 512,
    })
    c = a.test_client()
    with c.session_transaction() as sess:
        sess['preauth_marker'] = 'should_be_cleared'

    reg = c.post('/api/register', json={
        'username': 'fixationu',
        'email': 'fixation@example.in',
        'password': 'StrongPass!2026',
    })
    assert reg.status_code == 200
    with c.session_transaction() as sess:
        assert 'preauth_marker' not in sess
        assert sess.get('username') == 'fixationu'

    big = c.post('/api/login', json={'username': 'x' * 1024, 'password': 'y'})
    assert big.status_code == 413
    assert big.get_json()['code'] == 'PAYLOAD_TOO_LARGE'


def test_f03_password_reset_uniform_schema_and_suspended_blocked(app, auth_client):
    """F-03: Uniform response keys prevent user enumeration; suspended users cannot reset passwords."""
    a = app.test_client()
    r_miss = a.post('/api/auth/forgot-password', json={'email': 'nonexistent@example.in'})
    r_hit = a.post('/api/auth/forgot-password', json={'email': 'testuser@example.in'})
    assert r_miss.status_code == 200 and r_hit.status_code == 200
    j_miss = r_miss.get_json()
    j_hit = r_hit.get_json()
    assert j_miss['message'] == j_hit['message']
    assert 'email_delivery_configured' in j_miss
    assert 'email_delivery_configured' in j_hit

    tok = j_hit['reset_token']
    with app.app_context():
        u = User.query.filter_by(email='testuser@example.in').first()
        u.is_active = False
        u.email_verified = True
        db.session.commit()

    # Suspended user cannot complete reset even with valid token
    blocked = a.post('/api/auth/reset-password', json={'token': tok, 'new_password': 'BrandNew#Pass2026'})
    assert blocked.status_code == 400
    assert 'suspended' in blocked.get_json()['error'].lower()


def test_f04_offline_js_cleanup_and_reentrancy_guard():
    """F-04: dashboard.js clears legacy pending queue and read snapshots on logout and guards concurrent flushes."""
    js_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'static', 'js', 'dashboard.js')
    with open(js_path, 'r', encoding='utf-8') as f:
        src = f.read()
    assert 'localStorage.removeItem(LEGACY_PENDING_TX_KEY)' in src
    assert 'rf_offline_snapshot_v2_' in src
    assert '_flushingPendingTx' in src
    assert 'status >= 400 && status < 500 && status !== 408 && status !== 429' in src


def test_f05_refund_webhooks_accounting_partial_full_and_idempotency(app, auth_client, monkeypatch):
    """F-05: Razorpay & Stripe refund webhooks record exact refunded_amount_cents, status, and idempotency."""
    app.config['RAZORPAY_WEBHOOK_SECRET'] = 'rzp_wh_secret_audit'
    app.config['STRIPE_WEBHOOK_SECRET'] = 'whsec_stripe_audit'

    with app.app_context():
        u = User.query.filter_by(username='testuser').first()
        rzp_pay = Payment(
            payment_uid='pay_rzp_audit_1',
            user_id=u.id,
            plan_id='pro',
            amount_cents=49900,
            discount_cents=10000,
            currency='INR',
            status='verified',
            provider='razorpay',
            provider_order_id='order_rzp_1',
            provider_payment_id='pay_rzp_ext_1',
            invoice_number='INV-RZP-01',
        )
        str_pay = Payment(
            payment_uid='pay_str_audit_1',
            user_id=u.id,
            plan_id='pro',
            amount_cents=600,
            discount_cents=0,
            currency='USD',
            status='verified',
            provider='stripe',
            provider_order_id='cs_str_1',
            provider_payment_id='pi_str_ext_1',
            invoice_number='INV-STR-01',
        )
        db.session.add_all([rzp_pay, str_pay])
        db.session.commit()

    # Razorpay partial refund (15000 out of expected payable 39900)
    rzp_body = json.dumps({
        'event': 'refund.processed',
        'event_id': 'ev_rzp_partial_1',
        'payload': {'refund': {'entity': {'id': 'rfnd_1', 'payment_id': 'pay_rzp_ext_1', 'amount': 15000}}},
    }).encode('utf-8')
    rzp_sig = hmac.new(b'rzp_wh_secret_audit', rzp_body, hashlib.sha256).hexdigest()

    c = app.test_client()
    r1 = c.post('/api/webhooks/razorpay', data=rzp_body, content_type='application/json', headers={'X-Razorpay-Signature': rzp_sig})
    assert r1.status_code == 200
    r_dup = c.post('/api/webhooks/razorpay', data=rzp_body, content_type='application/json', headers={'X-Razorpay-Signature': rzp_sig})
    assert r_dup.status_code == 200
    assert r_dup.get_json().get('duplicate') is True

    with app.app_context():
        p = Payment.query.filter_by(payment_uid='pay_rzp_audit_1').first()
        assert p.status == 'partially_refunded'
        assert p.refund_status == 'partial'
        assert p.refunded_amount_cents == 15000
        assert p.provider_refund_id == 'rfnd_1'
        assert p.refunded_at is not None

    # Razorpay remaining refund (24900 -> total 39900 -> full refund)
    rzp_body2 = json.dumps({
        'event': 'refund.processed',
        'event_id': 'ev_rzp_full_2',
        'payload': {'refund': {'entity': {'id': 'rfnd_2', 'payment_id': 'pay_rzp_ext_1', 'amount': 24900}}},
    }).encode('utf-8')
    rzp_sig2 = hmac.new(b'rzp_wh_secret_audit', rzp_body2, hashlib.sha256).hexdigest()
    assert c.post('/api/webhooks/razorpay', data=rzp_body2, content_type='application/json', headers={'X-Razorpay-Signature': rzp_sig2}).status_code == 200

    with app.app_context():
        p = Payment.query.filter_by(payment_uid='pay_rzp_audit_1').first()
        assert p.status == 'refunded'
        assert p.refund_status == 'full'
        assert p.refunded_amount_cents == 39900

    # Stripe full refund webhook via mocked construct_event
    monkeypatch.setattr('services.payment_service.stripe.Webhook.construct_event', lambda body, sig, sec: {
        'id': 'ev_str_refund_1',
        'type': 'charge.refunded',
        'data': {'object': {'payment_intent': 'pi_str_ext_1', 'amount_refunded': 600}},
    })
    assert c.post('/api/webhooks/stripe', data=b'{}', content_type='application/json', headers={'Stripe-Signature': 'mock'}).status_code == 200
    dup_s = c.post('/api/webhooks/stripe', data=b'{}', content_type='application/json', headers={'Stripe-Signature': 'mock'})
    assert dup_s.status_code == 200 and dup_s.get_json().get('duplicate') is True

    with app.app_context():
        sp = Payment.query.filter_by(payment_uid='pay_str_audit_1').first()
        assert sp.status == 'refunded'
        assert sp.refund_status == 'full'
        assert sp.refunded_amount_cents == 600
        assert sp.refunded_at is not None


def test_f06_tx_idempotency_year_filter_pagination_and_idor_isolation(app, auth_client):
    """F-06 & IDOR: Atomic client_request_id deduplication, year filtering, strict pagination, and multi-user isolation."""
    # User A creates deduplicated transaction twice + one from prior year
    p1 = auth_client.post('/api/transaction', json={
        'type': 'income', 'amount': 25000, 'category': 'Salary',
        'date': '2026-12-01', 'description': 'Dec Salary', 'client_request_id': 'req-dup-001',
    })
    p2 = auth_client.post('/api/transaction', json={
        'type': 'income', 'amount': 25000, 'category': 'Salary',
        'date': '2026-12-01', 'description': 'Dec Salary', 'client_request_id': 'req-dup-001',
    })
    assert p1.status_code == 200 and p2.status_code == 200
    assert p2.get_json().get('deduplicated') is True
    tx_a_id = p1.get_json()['transaction']['id']

    auth_client.post('/api/transaction', json={
        'type': 'expense', 'amount': 500, 'category': 'Groceries',
        'date': '2025-11-15', 'description': 'Last Year Expense',
    })
    auth_client.post('/api/budget/create', json={
        'month_year': '2026-12', 'category_budgets': {'Groceries': 5000},
    })

    # Year filter & pagination validation
    yr = auth_client.get('/api/transactions?year=2026')
    assert yr.status_code == 200
    assert yr.get_json()['total'] == 1
    assert yr.get_json()['transactions'][0]['date'].startswith('2026-')

    assert auth_client.get('/api/transactions?limit=0').status_code == 400
    assert auth_client.get('/api/transactions?limit=-5').status_code == 400
    assert auth_client.get('/api/transactions?offset=-1').status_code == 400

    # User B cannot access, edit, delete, or export User A's records
    other = app.test_client()
    assert other.post('/api/register', json={
        'username': 'userb_iso', 'email': 'userb_iso@example.in', 'password': 'StrongPass!2026'
    }).status_code == 200
    assert other.post('/api/subscription/activate-free').status_code == 200

    assert other.get('/api/transactions').get_json()['total'] == 0
    assert other.put(f'/api/transaction/{tx_a_id}', json={'amount': 1}).status_code == 404
    assert other.delete(f'/api/transaction/{tx_a_id}').status_code == 404
    assert other.get('/api/export').get_json()['transactions'] == []
    assert other.get('/api/privacy/export').get_json()['transactions'] == []
    assert other.get('/api/budget/progress/2026-12').get_json()['success'] is False

    wb = openpyxl.load_workbook(BytesIO(other.get('/api/export/excel').data))
    assert wb['Summary']['B5'].value == 0
