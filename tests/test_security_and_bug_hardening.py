"""Regression tests covering full-codebase security, deployment, DB, payment, validation & UI hardening."""
import hashlib
import hmac
import json
import os
import re
from datetime import datetime, timedelta, timezone

import pytest

from core.security import rate_limiter
from db.database import db
from db.models import Payment, PromoCode, PromoRedemption, SubscriptionPlan, User
from finance_app import create_app
from services.payment_service import PaymentService
from services.subscription_service import SubscriptionService

OWNER_EMAIL = 'ishurajgupta618@gmail.com'
OWNER_PASS = 'OwnerStr0ng!2026#'
USER_PASS = 'UserStr0ng!2026#'


@pytest.fixture
def hardened_app(tmp_path):
    rate_limiter.reset()
    yield create_app({
        'TESTING': True,
        'SECRET_KEY': 'test-hardened-secret-key-2026-long',
        'USERS_FILE': os.path.join(tmp_path, 'users.json'),
        'USER_DATA_DIR': os.path.join(tmp_path, 'user_data'),
        'CSRF_ENABLED': False,
        'RATE_LIMIT_ENABLED': False,
        'CAPTCHA_ENABLED': False,
        'OWNER_EMAIL': OWNER_EMAIL,
        'ADMIN_EMAIL': OWNER_EMAIL,
        'RAZORPAY_KEY_ID': 'rzp_test_1',
        'RAZORPAY_KEY_SECRET': 'rzp_sec_1',
        'RAZORPAY_WEBHOOK_SECRET': 'wh_rzp_1',
        'STRIPE_SECRET_KEY': 'sk_test_1',
        'STRIPE_WEBHOOK_SECRET': 'wh_str_1',
    })


def _reg_login(client, username, email, password, free=True):
    r = client.post('/api/register', json={'username': username, 'email': email, 'password': password})
    assert r.status_code == 200
    l = client.post('/api/login', json={'username': username, 'password': password})
    assert l.status_code == 200
    if free:
        client.post('/api/subscription/activate-free')
    return l.get_json()


def test_requirements_and_migrations_postgres_safe():
    with open('requirements.txt', 'r', encoding='utf-8') as f:
        req = f.read().lower()
    assert 'reportlab' in req
    assert 'openpyxl' in req

    with open('pyproject.toml', 'r', encoding='utf-8') as f:
        pyp = f.read().lower()
    assert 'reportlab' in pyp
    assert 'openpyxl' in pyp

    with open('db/migrations.py', 'r', encoding='utf-8') as f:
        mig = f.read()
    assert not re.search(r'BOOLEAN\s+NOT\s+NULL\s+DEFAULT\s+[01]\b', mig, re.IGNORECASE)


def test_suspended_account_cannot_bypass_via_login_otp_google_or_register_start(hardened_app, monkeypatch):
    c = hardened_app.test_client()
    _reg_login(c, 'suspuser', 'susp@example.in', USER_PASS)
    c.post('/api/logout')

    # Mark account as verified + suspended by owner
    with hardened_app.app_context():
        u = User.query.filter_by(email='susp@example.in').first()
        u.email_verified = True
        u.is_active = False
        db.session.commit()

    # 1. Password login blocked with ACCOUNT_SUSPENDED
    pw_res = c.post('/api/login', json={'username': 'susp@example.in', 'password': USER_PASS})
    assert pw_res.status_code == 401
    assert pw_res.get_json()['code'] == 'ACCOUNT_SUSPENDED'

    # 2. register_start MUST NOT overwrite suspended account
    monkeypatch.setattr('services.auth_service.is_email_delivery_configured', lambda: True)
    monkeypatch.setattr('services.auth_service.send_otp_email', lambda *a, **k: (True, ''))
    reg_res = c.post('/api/auth/register/start', json={
        'username': 'hijacked', 'email': 'susp@example.in', 'password': 'NewStrongPass!2026',
    })
    assert reg_res.status_code == 409

    # 3. Email OTP login blocked with ACCOUNT_SUSPENDED and leaves is_active=False
    otp_holder = {}
    def _cap_otp(email, code, purpose):
        otp_holder['code'] = code
        return True, ''
    monkeypatch.setattr('services.auth_service.send_otp_email', _cap_otp)
    assert c.post('/api/auth/otp/send', json={'email': 'susp@example.in', 'purpose': 'login'}).status_code == 200
    otp_res = c.post('/api/auth/otp/login', json={'email': 'susp@example.in', 'otp_code': otp_holder['code']})
    assert otp_res.status_code == 401
    assert otp_res.get_json()['code'] == 'ACCOUNT_SUSPENDED'

    # 4. Google OAuth login blocked with google_account_suspended
    hardened_app.config['GOOGLE_OAUTH_CLIENT_ID'] = 'mock-cid'
    hardened_app.config['GOOGLE_OAUTH_CLIENT_SECRET'] = 'mock-csec'
    class _MockResp:
        status_code = 200
        def json(self):
            return {'access_token': 'ya29', 'id_token': 'tok'}
    monkeypatch.setattr('api.auth.httpx.post', lambda *a, **kw: _MockResp())
    monkeypatch.setattr('api.auth._verify_google_id_token', lambda tok, cid, nonce: {
        'sub': 'g-susp-1', 'email': 'susp@example.in', 'email_verified': True, 'name': 'Susp', 'nonce': nonce,
    })
    from urllib.parse import parse_qs, urlparse
    init = c.get('/api/auth/google/login')
    state = parse_qs(urlparse(init.location).query)['state'][0]
    cb = c.get(f'/api/auth/google/callback?code=ok&state={state}')
    assert cb.status_code == 302
    assert 'google_account_suspended' in cb.location

    with hardened_app.app_context():
        u = User.query.filter_by(email='susp@example.in').first()
        assert u.is_active is False
        assert u.username == 'suspuser'


def test_unauth_otp_send_blocks_email_change_purpose(hardened_app):
    c = hardened_app.test_client()
    r = c.post('/api/auth/otp/send', json={'email': 'target@example.in', 'purpose': 'email_change'})
    assert r.status_code == 400


def test_reset_password_ui_removed_and_api_captcha_enforced(tmp_path):
    rate_limiter.reset()
    a = create_app({
        'TESTING': True,
        'SECRET_KEY': 'cap-test-secret-2026-very-long-key',
        'USERS_FILE': os.path.join(tmp_path, 'u.json'),
        'USER_DATA_DIR': os.path.join(tmp_path, 'd'),
        'CSRF_ENABLED': False,
        'RATE_LIMIT_ENABLED': False,
        'CAPTCHA_ENABLED': True,
    })
    c = a.test_client()
    for path in ('/login', '/forgot-password'):
        resp = c.get(path)
        assert resp.status_code == 200
        html = resp.get_data(as_text=True)
        assert 'forgotTab' not in html
        assert 'forgotCaptchaImg' not in html
        assert 'Request Reset Token' not in html
        assert 'Update Password' not in html
        assert 'Forgot password?' not in html

    no_cap = c.post('/api/auth/forgot-password', json={'email': 'x@example.in'})
    assert no_cap.status_code == 400
    assert no_cap.get_json()['code'] == 'CAPTCHA_FAILED'


def test_promo_discounted_webhooks_and_stripe_open_redirect_guard(hardened_app, monkeypatch):
    c = hardened_app.test_client()
    _reg_login(c, 'promobuyer', 'pb@example.in', USER_PASS)

    with hardened_app.app_context():
        u = User.query.filter_by(username='promobuyer').first()
        promo = PromoCode(
            code='HALF50', discount_type='percent', discount_value=50,
            currency='INR', applicable_plans_json='["pro"]', is_active=True,
        )
        db.session.add(promo)
        db.session.flush()
        # Razorpay discounted payment: base 49900, discount 24950 -> expected 24950
        p_rzp = Payment(
            payment_uid='pay_disc_rzp', user_id=u.id, plan_id='pro',
            amount_cents=49900, discount_cents=24950, promo_code_id=promo.id,
            currency='INR', status='created', provider='razorpay',
            provider_order_id='order_disc_1', invoice_number='INV-DISC-1',
        )
        # Stripe discounted payment: base 600, discount 300 -> expected 300
        p_str = Payment(
            payment_uid='pay_disc_str', user_id=u.id, plan_id='pro',
            amount_cents=600, discount_cents=300, promo_code_id=promo.id,
            currency='USD', status='created', provider='stripe',
            provider_order_id='cs_disc_1', invoice_number='INV-DISC-2',
        )
        db.session.add_all([p_rzp, p_str])
        db.session.commit()

        # Razorpay webhook accepts exact discounted amount & records redemption
        body = json.dumps({
            'event': 'payment.captured',
            'event_id': 'evt_disc_rzp_1',
            'payload': {'payment': {'entity': {'id': 'pay_rzp_d1', 'order_id': 'order_disc_1', 'amount': 24950, 'currency': 'INR'}}},
        }).encode('utf-8')
        sig = hmac.new(b'wh_rzp_1', body, hashlib.sha256).hexdigest()
        res_rzp, st_rzp = PaymentService.handle_razorpay_webhook(body, sig)
        assert st_rzp == 200 and res_rzp['success'] is True

        # Stripe webhook accepts exact discounted amount & records redemption
        mock_evt = {
            'id': 'evt_disc_str_1',
            'type': 'checkout.session.completed',
            'data': {'object': {
                'id': 'cs_disc_1', 'payment_intent': 'pi_d1',
                'amount_total': 300, 'currency': 'usd',
                'metadata': {'payment_uid': 'pay_disc_str'},
            }},
        }
        monkeypatch.setattr('stripe.Webhook.construct_event', lambda *a, **k: mock_evt)
        res_str, st_str = PaymentService.handle_stripe_webhook(b'{}', 'sig')
        assert st_str == 200 and res_str['success'] is True

        assert PromoRedemption.query.filter_by(payment_uid='pay_disc_rzp').count() == 1
        assert PromoRedemption.query.filter_by(payment_uid='pay_disc_str').count() == 1

        # Verify malformed Razorpay JSON returns 400 (never 500)
        bad_raw = b'{not-json'
        bad_sig = hmac.new(b'wh_rzp_1', bad_raw, hashlib.sha256).hexdigest()
        _, st_bad = PaymentService.handle_razorpay_webhook(bad_raw, bad_sig)
        assert st_bad == 400

        # Verify Stripe open-redirect URLs are sanitized to same-origin
        captured_urls = {}
        class _FakeSession:
            id = 'cs_safe'
            url = 'https://checkout.stripe.com/pay/cs_safe'
        def _fake_create(**kwargs):
            captured_urls['success'] = kwargs['success_url']
            captured_urls['cancel'] = kwargs['cancel_url']
            return _FakeSession()
        monkeypatch.setattr('stripe.checkout.Session.create', _fake_create)
        PaymentService.create_checkout(
            u, 'pro', provider='stripe',
            success_url='https://evil.example/phish',
            cancel_url='javascript:alert(1)',
        )
        assert 'evil.example' not in captured_urls['success']
        assert 'javascript:' not in captured_urls['cancel']


def test_non_dict_json_and_admin_bad_ints_and_plan_filter_pagination(hardened_app):
    owner = hardened_app.test_client()
    _reg_login(owner, 'siteowner', OWNER_EMAIL, OWNER_PASS, free=False)
    owner.post('/api/auth/reauthenticate', json={'password': OWNER_PASS})

    # Non-dict JSON payloads must never crash with HTTP 500
    for ep in ('/api/transaction', '/api/budget/create', '/api/currency/convert',
               '/api/loan/calculate-emi', '/api/admin/promos', '/api/admin/support-access'):
        r = owner.post(ep, data='[1,2,3]', content_type='application/json')
        assert r.status_code in (400, 403), f'{ep} returned {r.status_code}'

    # Malformed integer fields in Admin APIs must return 400 (never 500)
    assert owner.put('/api/admin/plans/pro', json={'price_usd': 'abc', 'confirm': True, 'reason': 'bad input'}).status_code == 400
    assert owner.post('/api/admin/promos', json={'code': 'BADINT', 'discount_value': 'xyz'}).status_code == 400
    assert owner.post('/api/admin/support-access', json={'target_public_id': 'x', 'reason': 'long enough reason', 'duration_minutes': 'abc', 'confirm': True}).status_code == 400
    assert owner.post('/api/admin/retention/backups', json={'size_bytes': 'huge'}).status_code == 400

    # Admin plan filter pagination returns exact filtered count & slice
    for i in range(2):
        uc = hardened_app.test_client()
        _reg_login(uc, f'pro_u_{i}', f'pro_{i}@example.in', USER_PASS)
        with hardened_app.app_context():
            u = User.query.filter_by(username=f'pro_u_{i}').first()
            SubscriptionService.activate_paid_plan(u, 'pro', 'razorpay', f'pay_pf_{i}')
    _reg_login(hardened_app.test_client(), 'free_u_0', 'free0@example.in', USER_PASS)

    res = owner.get('/api/admin/users?plan=pro&limit=1&offset=0').get_json()
    assert res['total'] == 2
    assert len(res['users']) == 1
    assert res['users'][0]['plan_id'] == 'pro'


def test_loan_dos_budget_validation_profile_infinity_and_zero_admin_js(hardened_app):
    c = hardened_app.test_client()
    _reg_login(c, 'valuser', 'val@example.in', USER_PASS)

    # Loan DoS bounds
    assert c.post('/api/loan/calculate-emi', json={'principal': 100000, 'annual_rate': 8.5, 'tenure_years': 99999}).status_code == 400
    assert c.post('/api/loan/calculate-emi', json={'principal': 100000, 'annual_rate': 9999, 'tenure_years': 10}).status_code == 400
    assert c.post('/api/loan/compare', json={'loans': 'not-a-list'}).status_code == 400

    # Budget validation
    assert c.post('/api/budget/create', json={'month_year': '2026-99', 'category_budgets': {'Food': 100}}).status_code == 400
    assert c.post('/api/budget/create', json={'month_year': '2026-12', 'category_budgets': ['bad']}).status_code == 400

    # Profile Infinity rejection
    assert c.put('/api/profile', json={'default_monthly_income': 'Infinity'}).status_code == 400
    assert c.put('/api/profile', json={'default_monthly_income': -10}).status_code == 400

    # Zero admin API references leaked in customer JS bundles
    for path in ('static/js/saas.js', 'static/js/dashboard.js'):
        with open(path, 'r', encoding='utf-8') as f:
            txt = f.read()
        assert '/api/admin/' not in txt, f'Found /api/admin/ leak in {path}'
        assert 'loadAdminDashboard' not in txt
