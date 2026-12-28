"""Comprehensive security, privacy, pricing, promo, refund, campaign, support-access, export,
and data-retention regression tests for the Private Owner-Only Admin Control Center."""
import json
import os
from datetime import datetime, timedelta, timezone

import pytest

from core.security import rate_limiter
from db.database import db
from db.models import (
    AdminExportArtifact,
    AnalyticsEvent,
    AnnouncementCampaign,
    AuditLog,
    BackupRecord,
    DeletedAccountTombstone,
    LegalHold,
    Payment,
    PlanPriceHistory,
    PromoCode,
    PromoRedemption,
    RetainedAccountingRecord,
    RetentionPolicy,
    Role,
    SubscriptionPlan,
    SupportAccessGrant,
    Transaction,
    User,
    UserSession,
)
from finance_app import create_app
from services.retention_service import RetentionService
from services.subscription_service import SubscriptionService

OWNER_EMAIL = 'ishurajgupta618@gmail.com'
OWNER_PASS = 'OwnerStr0ng!2026#'
USER_PASS = 'UserStr0ng!2026#'


@pytest.fixture
def owner_app(tmp_path):
    rate_limiter.reset()
    test_app = create_app({
        'TESTING': True,
        'SECRET_KEY': 'test-owner-secret-key',
        'USERS_FILE': os.path.join(tmp_path, 'users.json'),
        'USER_DATA_DIR': os.path.join(tmp_path, 'user_data'),
        'CSRF_ENABLED': False,
        'RATE_LIMIT_ENABLED': False,
        'CAPTCHA_ENABLED': False,
        'OWNER_EMAIL': OWNER_EMAIL,
        'OWNER_USER_ID': '',
        'ADMIN_EMAIL': OWNER_EMAIL,
        'ADMIN_EXPORT_TTL_HOURS': 24,
        'BACKUP_RETENTION_DAYS': 35,
        'RAZORPAY_KEY_ID': '',
        'RAZORPAY_KEY_SECRET': '',
        'STRIPE_SECRET_KEY': '',
    })
    yield test_app


def _register_and_login(client, username, email, password, activate_free=True):
    r = client.post('/api/register', json={'username': username, 'email': email, 'password': password})
    assert r.status_code == 200, r.get_data(as_text=True)
    l = client.post('/api/login', json={'username': username, 'password': password})
    assert l.status_code == 200, l.get_data(as_text=True)
    if activate_free:
        client.post('/api/subscription/activate-free')
    return l.get_json()


def _reauth(client, password=OWNER_PASS):
    r = client.post('/api/auth/reauthenticate', json={'password': password})
    assert r.status_code == 200, r.get_data(as_text=True)


def test_owner_only_auth_pinning_and_zero_admin_leak(owner_app):
    anon = owner_app.test_client()
    assert anon.get('/admin').status_code == 302
    assert '/login' in anon.get('/admin').headers.get('Location', '')
    assert anon.get('/api/admin/overview').status_code == 401
    assert anon.get('/api/admin/retention').status_code == 401
    assert anon.get('/api/admin/audit-logs').status_code == 401

    # Ordinary user + stale DB role='admin' MUST STILL BE DENIED when email != OWNER_EMAIL
    reg_client = owner_app.test_client()
    _register_and_login(reg_client, 'normaljoe', 'joe@example.in', USER_PASS)
    with owner_app.app_context():
        admin_role = Role.query.filter_by(name='admin').first()
        u = User.query.filter_by(username='normaljoe').first()
        u.role_id = admin_role.id
        db.session.commit()

    # Dashboard HTML for ordinary user contains ZERO admin markup or API references
    dash = reg_client.get('/dashboard')
    assert dash.status_code == 200
    html = dash.get_data(as_text=True)
    assert 'adminView' not in html
    assert 'adminControlCenter' not in html
    assert '/api/admin/' not in html
    assert 'js/admin.js' not in html
    assert 'Admin Console' not in html

    # /admin and every admin API blocked for non-owner even with stale role='admin'
    adm_page = reg_client.get('/admin')
    assert adm_page.status_code == 403
    assert 'js/admin.js' not in adm_page.get_data(as_text=True)
    for ep in ('/api/admin/overview', '/api/admin/users', '/api/admin/payments',
               '/api/admin/audit-logs', '/api/admin/retention', '/api/admin/settings'):
        assert reg_client.get(ep).status_code == 403

    # Real owner logs in and accesses dedicated control center
    owner_client = owner_app.test_client()
    _register_and_login(owner_client, 'siteowner', OWNER_EMAIL, OWNER_PASS, activate_free=False)
    res_page = owner_client.get('/admin')
    assert res_page.status_code == 200
    assert 'js/admin.js' in res_page.get_data(as_text=True)
    assert owner_client.get('/api/admin/overview').status_code == 200

    # Pin OWNER_USER_ID to a DIFFERENT public_id -> owner email alone is rejected!
    owner_app.config['OWNER_USER_ID'] = 'usr_wrong_pinned_id'
    assert owner_client.get('/admin').status_code == 403
    assert owner_client.get('/api/admin/overview').status_code == 403

    # Pin to exact owner public_id -> allowed again
    with owner_app.app_context():
        owner_user = User.query.filter_by(email=OWNER_EMAIL).first()
        owner_app.config['OWNER_USER_ID'] = owner_user.public_id
    assert owner_client.get('/api/admin/overview').status_code == 200

    # Revoked session cannot access /admin or /api/admin/*
    with owner_app.app_context():
        owner_user = User.query.filter_by(email=OWNER_EMAIL).first()
        UserSession.query.filter_by(user_id=owner_user.id).update({'revoked_at': datetime.now(timezone.utc)})
        db.session.commit()
    assert owner_client.get('/api/admin/overview').status_code == 401
    assert owner_client.get('/admin').status_code == 302


def test_audit_log_immutability_and_access_logging(owner_app):
    c = owner_app.test_client()
    _register_and_login(c, 'siteowner', OWNER_EMAIL, OWNER_PASS, activate_free=False)

    assert c.put('/api/admin/audit-logs', json={'action': 'X'}).status_code == 405
    assert c.patch('/api/admin/audit-logs/1', json={'action': 'X'}).status_code == 405
    assert c.delete('/api/admin/audit-logs/1').status_code == 405

    resp = c.get('/api/admin/audit-logs')
    assert resp.status_code == 200
    assert resp.get_json()['success'] is True

    with owner_app.app_context():
        ev = AuditLog.query.filter_by(action='ADMIN_AUDIT_LOG_ACCESSED').first()
        assert ev is not None
        assert ev.actor_email == OWNER_EMAIL


def test_recent_auth_and_confirm_gates_plus_refund_fail_closed(owner_app):
    c = owner_app.test_client()
    _register_and_login(c, 'siteowner', OWNER_EMAIL, OWNER_PASS, activate_free=False)

    # Make session's last_reauth_at stale (>15 min ago)
    with owner_app.app_context():
        owner_u = User.query.filter_by(email=OWNER_EMAIL).first()
        stale_ts = datetime.now(timezone.utc) - timedelta(minutes=20)
        UserSession.query.filter_by(user_id=owner_u.id).update({'last_reauth_at': stale_ts})
        db.session.add(Payment(
            payment_uid='pay_rev_ok', user_id=owner_u.id, plan_id='pro',
            amount_cents=49900, currency='INR', status='verified',
            provider='razorpay', provider_payment_id='pay_rzp_ok', invoice_number='INV-OK1',
        ))
        db.session.add(Payment(
            payment_uid='pay_rev_pend', user_id=owner_u.id, plan_id='pro',
            amount_cents=99900, currency='INR', status='pending',
            provider='razorpay', invoice_number='INV-P1',
        ))
        db.session.add(Payment(
            payment_uid='pay_rev_fail', user_id=owner_u.id, plan_id='premium',
            amount_cents=199900, currency='INR', status='failed',
            provider='stripe', invoice_number='INV-F1',
        ))
        db.session.commit()

    # Pending & failed payments MUST NOT count toward verified revenue
    ov = c.get('/api/admin/overview').get_json()
    assert ov['financial']['verified_payments'] == 1
    assert ov['financial']['pending_payments'] == 1
    assert ov['financial']['failed_payments'] == 1
    assert ov['financial']['gross_revenue_inr'] == 499.0
    assert ov['financial']['net_revenue_inr'] == 499.0

    # Stale reauth blocked with 403 REAUTH_REQUIRED
    stale_resp = c.put('/api/admin/plans/pro', json={'price_inr_paise': 59900, 'reason': 'Test pricing', 'confirm': True})
    assert stale_resp.status_code == 403
    assert stale_resp.get_json().get('code') == 'REAUTH_REQUIRED'

    # Reauthenticate -> confirm still required
    _reauth(c, OWNER_PASS)
    no_conf = c.put('/api/admin/plans/pro', json={'price_inr_paise': 59900, 'reason': 'Test pricing', 'confirm': False})
    assert no_conf.status_code == 400

    # Confirm=True updates plan + records PlanPriceHistory
    ok_plan = c.put('/api/admin/plans/pro', json={'price_inr_paise': 59900, 'reason': 'Q1 adjustment', 'confirm': True})
    assert ok_plan.status_code == 200
    assert 'provider_sync' in ok_plan.get_json()
    hist = c.get('/api/admin/plans/history').get_json()['history']
    assert len(hist) == 1
    assert hist[0]['new_price_inr'] == 599.0

    # Refund MUST fail closed 503 when Razorpay keys are unconfigured (never simulated!)
    no_ref_conf = c.post('/api/admin/payments/pay_rev_ok/refund', json={'reason': 'Customer request'})
    assert no_ref_conf.status_code == 400
    ref_blocked = c.post('/api/admin/payments/pay_rev_ok/refund', json={'confirm': True, 'reason': 'Customer request'})
    assert ref_blocked.status_code == 503
    assert ref_blocked.get_json()['code'] == 'PAYMENT_GATEWAY_NOT_CONFIGURED'
    with owner_app.app_context():
        p = Payment.query.filter_by(payment_uid='pay_rev_ok').first()
        assert p.status == 'verified'
        assert (p.refunded_amount_cents or 0) == 0


def test_promo_validation_rules_and_disabled_plan_checkout(owner_app):
    owner_c = owner_app.test_client()
    _register_and_login(owner_c, 'siteowner', OWNER_EMAIL, OWNER_PASS, activate_free=False)
    _reauth(owner_c, OWNER_PASS)

    # Create various promo codes
    assert owner_c.post('/api/admin/promos', json={
        'code': 'SAVE20', 'discount_type': 'percent', 'discount_value': 20,
        'currency': 'INR', 'applicable_plans': ['pro'], 'max_discount_cents': 15000,
        'max_redemptions': 2, 'one_time_use': True,
    }).status_code == 201
    assert owner_c.post('/api/admin/promos', json={
        'code': 'OLDEXP', 'discount_type': 'percent', 'discount_value': 10,
        'expires_at': (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(),
    }).status_code == 201
    assert owner_c.post('/api/admin/promos', json={
        'code': 'INACTV', 'discount_type': 'percent', 'discount_value': 10, 'is_active': False,
    }).status_code == 201
    assert owner_c.post('/api/admin/promos', json={
        'code': 'FLATUSD', 'discount_type': 'fixed', 'discount_value': 500, 'currency': 'USD',
    }).status_code == 201
    assert owner_c.post('/api/admin/promos', json={
        'code': 'MINBIG', 'discount_type': 'percent', 'discount_value': 15, 'min_purchase_cents': 999900,
    }).status_code == 201

    cust = owner_app.test_client()
    _register_and_login(cust, 'buyer1', 'buyer1@example.in', USER_PASS)

    # Valid percent promo with cap (20% of 49900 = 9980 < 15000 cap -> 9980)
    ok = cust.post('/api/subscription/validate-promo', json={'code': 'save20', 'plan_id': 'pro', 'currency': 'INR'})
    assert ok.status_code == 200
    assert ok.get_json()['discount_cents'] == 9980
    assert ok.get_json()['net_amount_cents'] == 39920

    # Wrong plan, expired, inactive, currency mismatch, min amount all rejected
    assert cust.post('/api/subscription/validate-promo', json={'code': 'SAVE20', 'plan_id': 'premium', 'currency': 'INR'}).status_code == 400
    assert cust.post('/api/subscription/validate-promo', json={'code': 'OLDEXP', 'plan_id': 'pro', 'currency': 'INR'}).get_json()['code'] == 'PROMO_EXPIRED'
    assert cust.post('/api/subscription/validate-promo', json={'code': 'INACTV', 'plan_id': 'pro', 'currency': 'INR'}).get_json()['code'] == 'PROMO_INACTIVE'
    assert cust.post('/api/subscription/validate-promo', json={'code': 'FLATUSD', 'plan_id': 'pro', 'currency': 'INR'}).get_json()['code'] == 'PROMO_CURRENCY_MISMATCH'
    assert cust.post('/api/subscription/validate-promo', json={'code': 'MINBIG', 'plan_id': 'pro', 'currency': 'INR'}).get_json()['code'] == 'PROMO_MIN_AMOUNT'

    # Per-user limit & exhaustion
    with owner_app.app_context():
        p = PromoCode.query.filter_by(code='SAVE20').first()
        u = User.query.filter_by(username='buyer1').first()
        db.session.add(PromoRedemption(
            promo_code_id=p.id, user_id=u.id, payment_uid='pay_pr_1',
            plan_id='pro', currency='INR', discount_amount_cents=9980, net_amount_cents=39920,
        ))
        p.total_redemptions = 1
        db.session.commit()
    assert cust.post('/api/subscription/validate-promo', json={'code': 'SAVE20', 'plan_id': 'pro', 'currency': 'INR'}).get_json()['code'] == 'PROMO_USER_LIMIT'

    # Disable plan -> checkout rejected
    assert owner_c.put('/api/admin/plans/pro', json={'is_active': False, 'reason': 'Pause signups', 'confirm': True}).status_code == 200
    chk = cust.post('/api/subscription/checkout', json={'plan_id': 'pro', 'provider': 'razorpay'})
    assert chk.status_code == 400
    assert 'unavailable' in chk.get_json().get('error', '').lower() or chk.status_code == 400


def test_campaigns_xss_url_sanitization_targeting_and_metrics(owner_app):
    owner_c = owner_app.test_client()
    _register_and_login(owner_c, 'siteowner', OWNER_EMAIL, OWNER_PASS, activate_free=False)

    # Dangerous URL schemes rejected
    assert owner_c.post('/api/admin/campaigns', json={
        'title': 'Bad JS', 'body': 'x', 'cta_url': 'javascript:alert(1)', 'status': 'published',
    }).status_code == 400
    assert owner_c.post('/api/admin/campaigns', json={
        'title': 'Bad Data', 'body': 'x', 'image_url': 'data:text/html,<script>alert(1)</script>', 'status': 'published',
    }).status_code == 400

    # XSS text escaped on save
    res = owner_c.post('/api/admin/campaigns', json={
        'title': 'Promo <script>alert(1)</script>',
        'body': 'Save <b>big</b>',
        'target_segment': 'free',
        'cta_label': 'Upgrade',
        'cta_url': '/pricing',
        'status': 'published',
    })
    assert res.status_code == 201
    camp = res.get_json()['campaign']
    assert '<script>' not in camp['title']
    assert '&lt;script&gt;' in camp['title']

    free_c = owner_app.test_client()
    _register_and_login(free_c, 'freeu', 'freeu@example.in', USER_PASS)
    pro_c = owner_app.test_client()
    _register_and_login(pro_c, 'prou', 'prou@example.in', USER_PASS)
    with owner_app.app_context():
        pu = User.query.filter_by(username='prou').first()
        SubscriptionService.activate_paid_plan(pu, 'pro', 'razorpay', 'pay_pro_camp')

    # Free user sees targeted free campaign; Pro user does NOT
    free_list = free_c.get('/api/announcements/active').get_json()['announcements']
    assert len(free_list) == 1
    assert free_list[0]['campaign_uid'] == camp['campaign_uid']
    pro_list = pro_c.get('/api/announcements/active').get_json()['announcements']
    assert all(a['campaign_uid'] != camp['campaign_uid'] for a in pro_list)

    # Impressions & clicks tracked
    assert free_c.post(f"/api/announcements/{camp['campaign_uid']}/event", json={'event': 'impression'}).status_code == 200
    assert free_c.post(f"/api/announcements/{camp['campaign_uid']}/event", json={'event': 'click'}).status_code == 200
    camps = owner_c.get('/api/admin/campaigns').get_json()['campaigns']
    matched = [c for c in camps if c['campaign_uid'] == camp['campaign_uid']][0]
    assert matched['impressions'] == 1
    assert matched['clicks'] == 1
    assert matched['ctr_pct'] == 100.0


def test_exceptional_support_access_privacy_cap_and_expiry(owner_app):
    owner_c = owner_app.test_client()
    _register_and_login(owner_c, 'siteowner', OWNER_EMAIL, OWNER_PASS, activate_free=False)
    _reauth(owner_c, OWNER_PASS)

    target_c = owner_app.test_client()
    _register_and_login(target_c, 'alice', 'alice@example.in', USER_PASS)
    with owner_app.app_context():
        alice = User.query.filter_by(username='alice').first()
        alice_pub = alice.public_id
        db.session.add(Transaction(
            user_id=alice.id, type='expense',
            amount=12345.0, category='Food', description='Private Dinner',
            date='2026-12-01', month='2026-12', year='2026',
        ))
        db.session.commit()

    # Routine user detail does NOT leak private transactions
    detail = owner_c.get(f'/api/admin/users/{alice_pub}').get_json()
    assert 'Private Dinner' not in json.dumps(detail)
    assert 'transactions' not in detail['user']

    # Support access requires confirm + min 10-char reason; duration capped at 30 min
    assert owner_c.post('/api/admin/support-access', json={
        'target_public_id': alice_pub, 'reason': 'Investigating billing issue', 'confirm': False,
    }).status_code == 400
    assert owner_c.post('/api/admin/support-access', json={
        'target_public_id': alice_pub, 'reason': 'short', 'confirm': True,
    }).status_code == 400

    gr = owner_c.post('/api/admin/support-access', json={
        'target_public_id': alice_pub, 'reason': 'Customer opened billing ticket #42',
        'scope': 'subscription_billing', 'duration_minutes': 999, 'confirm': True,
    })
    assert gr.status_code == 201
    grant = gr.get_json()['grant']
    exp_dt = datetime.fromisoformat(grant['expires_at'])
    if exp_dt.tzinfo is None:
        exp_dt = exp_dt.replace(tzinfo=timezone.utc)
    assert (exp_dt - datetime.now(timezone.utc)).total_seconds() <= 31 * 60

    # Read records: read-only metadata, NO private transactions/passwords
    read_res = owner_c.get(f"/api/admin/support-access/{grant['grant_uid']}/records")
    assert read_res.status_code == 200
    body_text = read_res.get_data(as_text=True)
    assert 'Private Dinner' not in body_text
    assert 'password_hash' not in body_text
    assert read_res.get_json()['read_only'] is True

    # Expire grant -> denied with 403 SUPPORT_GRANT_EXPIRED
    with owner_app.app_context():
        g_row = SupportAccessGrant.query.filter_by(grant_uid=grant['grant_uid']).first()
        g_row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.session.commit()
    expired_read = owner_c.get(f"/api/admin/support-access/{grant['grant_uid']}/records")
    assert expired_read.status_code == 403
    assert expired_read.get_json()['code'] == 'SUPPORT_GRANT_EXPIRED'

    with owner_app.app_context():
        assert AuditLog.query.filter_by(action='SUPPORT_ACCESS_GRANTED').first() is not None
        assert AuditLog.query.filter_by(action='SUPPORT_ACCESS_READ').first() is not None


def test_exports_csv_formula_defense_pdf_and_retention_lifecycle(owner_app):
    owner_c = owner_app.test_client()
    _register_and_login(owner_c, 'siteowner', OWNER_EMAIL, OWNER_PASS, activate_free=False)
    _reauth(owner_c, OWNER_PASS)

    # Seed a user with spreadsheet-formula username for formula-injection neutralization check
    with owner_app.app_context():
        u = User(public_id='usr_formula', username='=SUM(1+1)', email='form@example.in', password_hash='x', role_id=Role.query.filter_by(name='user').first().id)
        db.session.add(u)
        db.session.commit()

    # CSV export & download
    csv_res = owner_c.post('/api/admin/exports', json={'report_type': 'users', 'file_format': 'csv'})
    assert csv_res.status_code == 201
    csv_exp = csv_res.get_json()['export']
    dl_csv = owner_c.get(csv_exp['download_url'])
    assert dl_csv.status_code == 200
    assert "'=SUM(1+1)" in dl_csv.get_data(as_text=True)

    # Non-owner blocked from downloading private export
    other_c = owner_app.test_client()
    _register_and_login(other_c, 'otheru', 'otheru@example.in', USER_PASS)
    assert other_c.get(csv_exp['download_url']).status_code == 403

    # PDF export & download
    pdf_res = owner_c.post('/api/admin/exports', json={'report_type': 'payments', 'file_format': 'pdf'})
    assert pdf_res.status_code == 201
    pdf_exp = pdf_res.get_json()['export']
    dl_pdf = owner_c.get(pdf_exp['download_url'])
    assert dl_pdf.status_code == 200
    assert dl_pdf.get_data()[:4] == b'%PDF'

    # Statutory floor enforcement
    floor_fail = owner_c.put('/api/admin/retention/policies/admin_audit_logs', json={
        'retention_days': 30, 'reason': 'Try shorten', 'confirm': True,
    })
    assert floor_fail.status_code == 400
    assert floor_fail.get_json()['code'] == 'STATUTORY_FLOOR_VIOLATION'

    # Expire CSV export + seed old analytics event + seed 1 expired sole backup
    with owner_app.app_context():
        art = AdminExportArtifact.query.filter_by(export_uid=csv_exp['export_uid']).first()
        art_path = art.file_path
        assert os.path.isfile(art_path)
        art.expires_at = datetime.now(timezone.utc) - timedelta(hours=1)
        old_ev = AnalyticsEvent(
            event_type='page_view', section='dashboard', status_code=200,
            created_at=datetime.now(timezone.utc) - timedelta(days=120),
        )
        sole_bkp = BackupRecord(
            backup_uid='bkp_sole_1', storage_location='local_test', encrypted=True,
            size_bytes=1024, status='active',
            created_at=datetime.now(timezone.utc) - timedelta(days=40),
            expires_at=datetime.now(timezone.utc) - timedelta(days=5),
        )
        db.session.add_all([old_ev, sole_bkp])
        db.session.commit()

    # Expired export immediately returns 410 on download
    assert owner_c.get(csv_exp['download_url']).status_code == 410

    # Place legal hold on raw_analytics_events -> cleanup skips it, protects sole backup, deletes expired CSV
    hold_res = owner_c.post('/api/admin/retention/legal-holds', json={
        'category': 'raw_analytics_events', 'reason': 'Security investigation #77',
    })
    assert hold_res.status_code == 201
    hold_uid = hold_res.get_json()['hold_uid']

    cl1 = owner_c.post('/api/admin/retention/cleanup', json={'confirm': True}).get_json()
    assert cl1['success'] is True
    assert cl1['summary']['expired_exports_deleted'] == 1
    assert 'raw_analytics_events' in cl1['summary']['skipped_due_to_legal_hold']
    assert cl1['summary']['protected_sole_backup'] is True
    assert not os.path.isfile(art_path)

    # Idempotent re-run succeeds with 0 new deletions
    cl2 = owner_c.post('/api/admin/retention/cleanup', json={'confirm': True}).get_json()
    assert cl2['success'] is True
    assert cl2['summary']['expired_exports_deleted'] == 0

    # Release legal hold -> old raw analytics event is pruned on next run
    assert owner_c.post(f'/api/admin/retention/legal-holds/{hold_uid}/release', json={}).status_code == 200
    cl3 = owner_c.post('/api/admin/retention/cleanup', json={'confirm': True}).get_json()
    assert cl3['summary']['raw_analytics_deleted'] == 1


def test_account_deletion_preserves_anonymized_accounting_and_reapplies_after_restore(owner_app):
    c = owner_app.test_client()
    _register_and_login(c, 'deluser', 'deluser@example.in', USER_PASS)

    with owner_app.app_context():
        u = User.query.filter_by(username='deluser').first()
        pub_id = u.public_id
        db.session.add(Payment(
            payment_uid='pay_stat_1', user_id=u.id, plan_id='pro',
            amount_cents=49900, currency='INR', status='verified',
            provider='razorpay', provider_payment_id='pay_rzp_stat', invoice_number='INV-STAT-1',
        ))
        db.session.add(AuditLog(user_id=u.id, actor_email=u.email, action='LOGIN_SUCCESS', resource_type='auth'))
        db.session.commit()

    del_res = c.post('/api/account/delete', json={'password': USER_PASS})
    assert del_res.status_code == 200
    data = del_res.get_json()
    assert data['retained_accounting_records'] == 1
    assert 'backups' in data['message'].lower()

    with owner_app.app_context():
        assert User.query.filter_by(public_id=pub_id).first() is None
        rar = RetainedAccountingRecord.query.filter_by(payment_uid='pay_stat_1').first()
        assert rar is not None
        assert rar.amount_cents == 49900
        assert 'deluser@example.in' not in (rar.anonymized_account_ref or '')
        assert DeletedAccountTombstone.query.filter_by(public_id=pub_id).first() is not None
        # Old audit row anonymized (no PII email left)
        assert AuditLog.query.filter_by(actor_email='deluser@example.in').first() is None

        # Simulate restoring an older backup that brings the deleted user + payment back
        restored = User(
            public_id=pub_id, username='deluser', email='deluser@example.in',
            password_hash='restored', role_id=Role.query.filter_by(name='user').first().id,
        )
        db.session.add(restored)
        db.session.flush()
        db.session.add(Payment(
            payment_uid='pay_stat_2', user_id=restored.id, plan_id='pro',
            amount_cents=49900, currency='INR', status='verified',
            provider='razorpay', invoice_number='INV-STAT-2',
        ))
        db.session.commit()

        reapp = RetentionService.reapply_deletions_after_restore()
        assert reapp['success'] is True
        assert reapp['accounts_redeleted'] == 1
        assert User.query.filter_by(public_id=pub_id).first() is None
        # Restored verified payment also archived anonymously before deletion!
        assert RetainedAccountingRecord.query.filter_by(payment_uid='pay_stat_2').first() is not None


def test_admin_auth_metrics_match_real_auth_events(owner_app):
    c = owner_app.test_client()
    _register_and_login(c, 'siteowner', OWNER_EMAIL, OWNER_PASS, activate_free=False)
    with owner_app.app_context():
        db.session.add_all([
            AuditLog(action='GOOGLE_OAUTH_LOGIN', resource_type='auth'),
            AuditLog(action='EMAIL_OTP_LOGIN', resource_type='auth'),
            AuditLog(action='MFA_CHALLENGE_FAILED', resource_type='mfa'),
            AuditLog(action='REAUTH_LOCKOUT_SESSION_REVOKED', resource_type='auth'),
        ])
        db.session.commit()

    ov = c.get('/api/admin/overview').get_json()
    assert ov['users']['login_success'] >= 3
    assert ov['users']['login_failures'] >= 2
    sec = c.get('/api/admin/security').get_json()
    assert sec['counts']['auth_failures_7d'] >= 1
    assert sec['counts']['account_lockouts_7d'] >= 1
