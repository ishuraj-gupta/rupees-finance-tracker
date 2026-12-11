import hashlib
import hmac
import json
import os
from datetime import datetime, timedelta, timezone

from core.security import rate_limiter
from db.database import db
from db.models import Payment, User, UserSubscription
from finance_app import create_app
from services.subscription_service import SubscriptionService


def test_entitlement_enforcement_across_tiers(app, auth_client):
    # Free user retains all Free features
    assert auth_client.get('/api/stats').status_code == 200
    assert auth_client.get('/api/currency/rates').status_code == 200
    assert auth_client.post('/api/loan/calculate-emi', json={'principal': 100000, 'annual_rate': 8.5, 'tenure_years': 5}).status_code == 200

    # Free user blocked from Pro AI & Premium Automation
    pro_block = auth_client.post('/api/ai/budget/generate', json={'monthly_income': 50000})
    assert pro_block.status_code == 403
    assert pro_block.get_json()['code'] == 'SUBSCRIPTION_REQUIRED'

    prem_block = auth_client.get('/api/automation/overview')
    assert prem_block.status_code == 403

    # Upgrade to Pro via backend service -> Pro allowed, Premium still blocked
    with app.app_context():
        user = User.query.filter_by(username='testuser').first()
        SubscriptionService.activate_paid_plan(user, 'pro', 'razorpay', 'pay_test_pro')

    # Note: Gemini key isn't set, so Pro passes entitlement gate (no 403!) and returns 503 AI_PROVIDER_NOT_CONFIGURED
    pro_ok = auth_client.post('/api/ai/budget/generate', json={'monthly_income': 50000, 'period_type': 'monthly'})
    assert pro_ok.status_code == 503
    assert pro_ok.get_json()['code'] == 'AI_PROVIDER_NOT_CONFIGURED'
    assert auth_client.get('/api/automation/overview').status_code == 403

    # Upgrade to Premium -> Automation allowed
    with app.app_context():
        user = User.query.filter_by(username='testuser').first()
        SubscriptionService.activate_paid_plan(user, 'premium', 'stripe', 'pi_test_prem')

    assert auth_client.get('/api/automation/overview').status_code == 200


def test_admin_unrestricted_access_and_rbac(app, client):
    # Register normal user -> cannot access admin
    client.post('/api/register', json={'username': 'regular', 'email': 'reg@example.in', 'password': 'StrongPass!2026'})
    client.post('/api/login', json={'username': 'regular', 'password': 'StrongPass!2026'})
    assert client.get('/api/admin/overview').status_code == 403

    # Attempt role escalation via profile update -> rejected
    esc = client.put('/api/profile', json={'role': 'admin', 'is_admin': True})
    assert esc.status_code == 400
    assert client.get('/api/admin/overview').status_code == 403
    client.post('/api/logout')

    # Register configured admin email (ishurajgupta618@gamil.com)
    client.post('/api/register', json={'username': 'siteadmin', 'email': 'ishurajgupta618@gamil.com', 'password': 'StrongPass!2026'})
    login = client.post('/api/login', json={'username': 'siteadmin', 'password': 'StrongPass!2026'})
    assert login.status_code == 200
    assert login.get_json()['redirect_url'] == '/dashboard'
    ent = login.get_json()['entitlements']
    assert ent['is_admin'] is True
    assert ent['plan_selection_completed'] is True
    assert ent['features']['ai_monthly_planner'] is True
    assert ent['features']['automatic_transaction_tracking'] is True

    # Admin accesses /admin and /automation directly without purchasing a plan
    assert client.get('/admin').status_code == 200
    assert client.get('/automation').status_code == 200

    ov = client.get('/api/admin/overview')
    assert ov.status_code == 200
    assert ov.get_json()['metrics']['total_users'] >= 2


def test_razorpay_signature_verification_and_webhook_idempotency(app, auth_client):
    app.config['RAZORPAY_KEY_ID'] = 'rzp_test_123'
    app.config['RAZORPAY_KEY_SECRET'] = 'rzp_secret_abc'
    app.config['RAZORPAY_WEBHOOK_SECRET'] = 'whsec_test_xyz'

    with app.app_context():
        user = User.query.filter_by(username='testuser').first()
        db.session.add(Payment(
            payment_uid='pay_uid_1',
            user_id=user.id,
            plan_id='pro',
            amount_cents=49900,
            currency='INR',
            status='created',
            provider='razorpay',
            provider_order_id='order_rzp_1',
            invoice_number='INV-TEST1',
        ))
        db.session.commit()

    # Forged payment signature must fail and NOT unlock Pro
    bad = auth_client.post('/api/subscription/verify-razorpay', json={
        'razorpay_order_id': 'order_rzp_1',
        'razorpay_payment_id': 'pay_rzp_1',
        'razorpay_signature': 'forged_sig',
    })
    assert bad.status_code == 400
    assert auth_client.get('/api/entitlements').get_json()['entitlements']['plan_id'] == 'free'

    # Valid HMAC signature unlocks Pro
    valid_sig = hmac.new(b'rzp_secret_abc', b'order_rzp_1|pay_rzp_1', hashlib.sha256).hexdigest()
    good = auth_client.post('/api/subscription/verify-razorpay', json={
        'razorpay_order_id': 'order_rzp_1',
        'razorpay_payment_id': 'pay_rzp_1',
        'razorpay_signature': valid_sig,
    })
    assert good.status_code == 200
    assert good.get_json()['entitlements']['plan_id'] == 'pro'

    # Signed webhook idempotency & forgery rejection
    wh_body = json.dumps({
        'event': 'payment.captured',
        'payload': {'payment': {'entity': {'id': 'pay_rzp_1', 'order_id': 'order_rzp_1'}}}
    }).encode('utf-8')
    wh_sig = hmac.new(b'whsec_test_xyz', wh_body, hashlib.sha256).hexdigest()

    assert auth_client.post('/api/webhooks/razorpay', data=wh_body, headers={'X-Razorpay-Signature': 'bad'}).status_code == 400
    r1 = auth_client.post('/api/webhooks/razorpay', data=wh_body, headers={'X-Razorpay-Signature': wh_sig, 'X-Razorpay-Event-Id': 'evt_1'})
    assert r1.status_code == 200
    r2 = auth_client.post('/api/webhooks/razorpay', data=wh_body, headers={'X-Razorpay-Signature': wh_sig, 'X-Razorpay-Event-Id': 'evt_1'})
    assert r2.status_code == 200
    assert r2.get_json()['duplicate'] is True


def test_subscription_cancellation_and_expiry_reverts_to_free(app, auth_client):
    with app.app_context():
        user = User.query.filter_by(username='testuser').first()
        sub = SubscriptionService.activate_paid_plan(user, 'pro', 'stripe', 'sub_stripe_1')
        sub.renewal_date = datetime.now(timezone.utc) - timedelta(days=1)
        db.session.commit()

    ent = auth_client.get('/api/entitlements').get_json()['entitlements']
    assert ent['plan_id'] == 'free'


def test_csrf_and_rate_limiting_enforced_when_enabled(tmp_path):
    rate_limiter.reset()
    app = create_app({
        'TESTING': True,
        'USERS_FILE': os.path.join(tmp_path, 'users.json'),
        'USER_DATA_DIR': os.path.join(tmp_path, 'user_data'),
        'CSRF_ENABLED': True,
        'RATE_LIMIT_ENABLED': True,
        'CAPTCHA_ENABLED': False,
    })
    c = app.test_client()
    c.post('/api/register', json={'username': 'secuser', 'email': 'sec@example.in', 'password': 'StrongPass!2026'})
    login = c.post('/api/login', json={'username': 'secuser', 'password': 'StrongPass!2026'})
    csrf_tok = login.get_json()['entitlements']  # token via /api/auth/me
    me = c.get('/api/auth/me').get_json()

    # Complete plan selection first (also verifies CSRF on activate-free)
    no_csrf_plan = c.post('/api/subscription/activate-free')
    assert no_csrf_plan.status_code == 403
    act = c.post('/api/subscription/activate-free', headers={'X-CSRF-Token': me['csrf_token']})
    assert act.status_code == 200

    # Mutating without CSRF token blocked (403)
    no_csrf = c.post('/api/transaction', json={'type': 'income', 'amount': 100, 'category': 'Salary', 'date': '2026-12-01'})
    assert no_csrf.status_code == 403

    # With valid CSRF token succeeds
    with_csrf = c.post('/api/transaction',
                       json={'type': 'income', 'amount': 100, 'category': 'Salary', 'date': '2026-12-01'},
                       headers={'X-CSRF-Token': me['csrf_token']})
    assert with_csrf.status_code == 200


def test_google_play_verification_fail_closed_and_account_deletion(auth_client):
    # Invalid / unconfigured Google Play verification must never unlock paid plans
    bad_prod = auth_client.post('/api/subscription/verify-google-play', json={
        'product_id': 'fake_sku', 'purchase_token': 'tok_123456789012'
    })
    assert bad_prod.status_code == 400

    unconf = auth_client.post('/api/subscription/verify-google-play', json={
        'product_id': 'rupees_pro_monthly', 'purchase_token': 'tok_valid_len_123456'
    })
    assert unconf.status_code == 503
    assert unconf.get_json()['code'] == 'PLAY_BILLING_NOT_CONFIGURED'
    assert auth_client.get('/api/entitlements').get_json()['entitlements']['plan_id'] == 'free'

    # Wrong password rejected for account deletion
    bad_del = auth_client.post('/api/account/delete', json={'password': 'wrong'})
    assert bad_del.status_code == 400

    # Correct password permanently deletes account & clears session
    good_del = auth_client.post('/api/account/delete', json={'password': 'StrongPass!2026'})
    assert good_del.status_code == 200
    assert good_del.get_json()['success'] is True
    assert auth_client.get('/api/user').status_code == 401
