"""Regression tests for team audit gaps:
1. Savings Goal edit (validation, auto-complete on target <= current, IDOR 404)
2. IOU reminder management (update, disable, none, invalid frequency, filters)
3. IOUService.process_due_reminders() (due verified, skips paused/settled/disputed/opted-out, cooldown, advances next_reminder_at)
4. Budget >= 85% progress & frontend audit regressions (budget.js, saas.js, dashboard.html, dashboard.js)
"""
from datetime import datetime, timedelta, timezone
import hashlib
from pathlib import Path
import re
from unittest.mock import patch

from db.database import db
from db.models import IOURecipientOptOut, IOUReminderLog, IOUTransaction, Role, SavingsGoal, User
from services.iou_service import IOUService


ROOT_DIR = Path(__file__).resolve().parent.parent


def _make_second_user(app, suffix='reg01'):
    from core.security import hash_password

    with app.app_context():
        role = Role.query.filter_by(name='user').first()
        u = User(
            public_id=f'other_{suffix}',
            username=f'other_{suffix}',
            email=f'other_{suffix}@example.in',
            password_hash=hash_password('StrongPass!2026'),
            email_verified=True,
            is_active=True,
            plan_selection_completed=True,
            role_id=role.id,
        )
        db.session.add(u)
        db.session.commit()
    client = app.test_client()
    resp = client.post('/api/login', json={'username': f'other_{suffix}', 'password': 'StrongPass!2026'})
    assert resp.status_code == 200
    return client


def _extract_verify_token(email_text: str) -> str:
    m = re.search(r'/iou/verify/([A-Za-z0-9_-]+)', email_text)
    assert m, f'Verification token not found in email: {email_text}'
    return m.group(1)


def test_savings_goal_update_validation_autocomplete_and_idor(app, auth_client):
    future_date = (datetime.now().date() + timedelta(days=90)).strftime('%Y-%m-%d')
    res = auth_client.post('/api/savings/goals', json={
        'name': 'Home Downpayment',
        'target_amount': '10000',
        'initial_amount': '4000',
        'target_date': future_date,
    })
    assert res.status_code == 201
    uid = res.get_json()['goal']['goal_uid']

    # Invalid target_amount values must return 400
    for bad_target in (0, -500, 'invalid', '9999999999999'):
        r = auth_client.put(f'/api/savings/goals/{uid}', json={'target_amount': bad_target})
        assert r.status_code == 400, f'Expected 400 for target_amount={bad_target}, got {r.status_code}'

    # Lowering target_amount below current_amount without allow_overfunding must return 400
    r_below = auth_client.put(f'/api/savings/goals/{uid}', json={'target_amount': '3000'})
    assert r_below.status_code == 400

    # Invalid target_date must return 400
    for bad_date in ('2026-99-99', 'not-a-date', '01/02/2026'):
        r_dt = auth_client.put(f'/api/savings/goals/{uid}', json={'target_date': bad_date})
        assert r_dt.status_code == 400, f'Expected 400 for target_date={bad_date}, got {r_dt.status_code}'

    # Cross-user IDOR on PUT /api/savings/goals/<uid> must return 404
    other_client = _make_second_user(app, 'sg_idor')
    r_idor = other_client.put(f'/api/savings/goals/{uid}', json={'name': 'Hacked'})
    assert r_idor.status_code == 404

    # Lowering target_amount <= current_amount auto-completes an active goal
    r_auto = auth_client.put(f'/api/savings/goals/{uid}', json={'target_amount': '4000'})
    assert r_auto.status_code == 200
    goal_after = r_auto.get_json()['goal']
    assert goal_after['status'] == 'completed'
    assert goal_after['effective_status'] == 'completed'
    assert goal_after['completed_at'] is not None

    # Also test allow_overfunding=True with target_amount < current_amount on a fresh active goal
    r2 = auth_client.post('/api/savings/goals', json={
        'name': 'Bike Fund',
        'target_amount': '10000',
        'initial_amount': '5000',
        'target_date': future_date,
    })
    assert r2.status_code == 201
    uid2 = r2.get_json()['goal']['goal_uid']
    r2_auto = auth_client.put(f'/api/savings/goals/{uid2}', json={
        'allow_overfunding': True,
        'target_amount': '4500',
    })
    assert r2_auto.status_code == 200
    assert r2_auto.get_json()['goal']['status'] == 'completed'


def test_iou_reminder_management_and_filters(app, auth_client):
    sent_emails = []

    def _fake_send(to_email, subject, text_body, html_body):
        sent_emails.append((to_email, subject, text_body))
        return True, ''

    past_due = (datetime.now().date() - timedelta(days=10)).strftime('%Y-%m-%d')
    future_due = (datetime.now().date() + timedelta(days=30)).strftime('%Y-%m-%d')

    with patch('services.email_service._send_email', side_effect=_fake_send):
        # 1) Verified lent IOU (not overdue)
        r1 = auth_client.post('/api/iou/transactions', json={
            'direction': 'lent',
            'counterparty_name': 'Aarav',
            'counterparty_email': 'aarav@example.in',
            'principal_amount': '5000',
            'transaction_date': '2026-01-10',
            'expected_repayment_date': future_due,
            'reminder_frequency': 'weekly',
            'reminder_enabled': True,
        })
        assert r1.status_code == 201
        uid1 = r1.get_json()['iou']['iou_uid']
        tok1 = _extract_verify_token(sent_emails[-1][2])
        assert auth_client.post('/api/iou/verify', json={'token': tok1, 'choice': 'yes'}).status_code == 200

        # 2) Verified lent IOU (overdue)
        r2 = auth_client.post('/api/iou/transactions', json={
            'direction': 'lent',
            'counterparty_name': 'Vikram',
            'counterparty_email': 'vikram@example.in',
            'principal_amount': '2500',
            'transaction_date': '2026-01-01',
            'expected_repayment_date': past_due,
            'reminder_frequency': 'weekly',
            'reminder_enabled': True,
        })
        assert r2.status_code == 201
        uid2 = r2.get_json()['iou']['iou_uid']
        tok2 = _extract_verify_token(sent_emails[-1][2])
        assert auth_client.post('/api/iou/verify', json={'token': tok2, 'choice': 'yes'}).status_code == 200

        # 3) Pending borrowed IOU
        r3 = auth_client.post('/api/iou/transactions', json={
            'direction': 'borrowed',
            'counterparty_name': 'Neha',
            'counterparty_email': 'neha@example.in',
            'principal_amount': '1200',
            'transaction_date': '2026-01-15',
            'expected_repayment_date': future_due,
        })
        assert r3.status_code == 201
        uid3 = r3.get_json()['iou']['iou_uid']

    # action='update' -> monthly
    up_m = auth_client.post(f'/api/iou/transactions/{uid1}/reminders', json={
        'action': 'update',
        'reminder_frequency': 'monthly',
    })
    assert up_m.status_code == 200
    iou_m = up_m.get_json()['iou']
    assert iou_m['reminder_frequency'] == 'monthly'
    assert iou_m['reminder_enabled'] is True
    assert iou_m['next_reminder_at'] is not None

    # Invalid frequency -> 400
    bad_f = auth_client.post(f'/api/iou/transactions/{uid1}/reminders', json={
        'action': 'update',
        'reminder_frequency': 'hourly_spam',
    })
    assert bad_f.status_code == 400

    # action='update' with reminder_frequency='none' disables reminders
    up_none = auth_client.post(f'/api/iou/transactions/{uid1}/reminders', json={
        'action': 'update',
        'reminder_frequency': 'none',
    })
    assert up_none.status_code == 200
    iou_none = up_none.get_json()['iou']
    assert iou_none['reminder_frequency'] == 'none'
    assert iou_none['reminder_enabled'] is False
    assert iou_none['next_reminder_at'] is None

    # Re-enable then action='disable'
    assert auth_client.post(f'/api/iou/transactions/{uid1}/reminders', json={
        'action': 'update',
        'reminder_frequency': 'weekly',
    }).status_code == 200
    dis = auth_client.post(f'/api/iou/transactions/{uid1}/reminders', json={'action': 'disable'})
    assert dis.status_code == 200
    iou_dis = dis.get_json()['iou']
    assert iou_dis['reminder_enabled'] is False
    assert iou_dis['next_reminder_at'] is None

    # Filters: ?filter=lent, ?filter=verified, ?filter=overdue
    lent_res = auth_client.get('/api/iou/transactions?filter=lent').get_json()
    lent_uids = {x['iou_uid'] for x in lent_res['transactions']}
    assert lent_uids == {uid1, uid2}

    ver_res = auth_client.get('/api/iou/transactions?filter=verified').get_json()
    ver_uids = {x['iou_uid'] for x in ver_res['transactions']}
    assert ver_uids == {uid1, uid2}
    assert uid3 not in ver_uids

    ov_res = auth_client.get('/api/iou/transactions?filter=overdue').get_json()
    ov_uids = {x['iou_uid'] for x in ov_res['transactions']}
    assert ov_uids == {uid2}


def test_iou_process_due_reminders_scheduler(app, auth_client):
    sent_emails = []

    def _fake_send(to_email, subject, text_body, html_body):
        sent_emails.append((to_email, subject, text_body))
        return True, ''

    now = datetime.now(timezone.utc)
    past_due_at = now - timedelta(minutes=15)

    with app.app_context():
        user = User.query.filter_by(username='testuser').first()
        assert user is not None

        def _make_iou(uid, cp_email, status='verified', paused=False, last_sent=None):
            iou = IOUTransaction(
                iou_uid=uid,
                user_id=user.id,
                direction='lent',
                counterparty_name=f'Person {uid}',
                counterparty_email=cp_email,
                principal_amount=1000.0,
                outstanding_principal=1000.0,
                last_interest_calc_date='2026-01-01',
                transaction_date='2026-01-01',
                expected_repayment_date='2026-12-31',
                status=status,
                reminder_enabled=True,
                reminder_paused=paused,
                reminder_frequency='weekly',
                reminder_time='09:00',
                reminder_timezone='UTC',
                next_reminder_at=past_due_at,
                last_reminder_sent_at=last_sent,
            )
            db.session.add(iou)
            return iou

        iou_send = _make_iou('iou_due_send', 'due_send@example.in', status='verified', paused=False)
        _make_iou('iou_paused', 'paused@example.in', status='verified', paused=True)
        _make_iou('iou_settled', 'settled@example.in', status='settled', paused=False)
        _make_iou('iou_disputed', 'disputed@example.in', status='disputed', paused=False)
        iou_optout = _make_iou('iou_optout', 'optout@example.in', status='verified', paused=False)
        iou_cooldown = _make_iou(
            'iou_cooldown',
            'cooldown@example.in',
            status='verified',
            paused=False,
            last_sent=now - timedelta(minutes=10),
        )

        # Register opt-out for optout@example.in
        email_hash = hashlib.sha256(b'optout@example.in').hexdigest()
        db.session.add(IOURecipientOptOut(email_hash=email_hash))
        db.session.commit()

        with patch('services.email_service._send_email', side_effect=_fake_send):
            summary = IOUService.process_due_reminders()

        # Only verified, unpaused IOUs with next_reminder_at <= now are queried as due:
        # iou_due_send, iou_optout, iou_cooldown -> 3 due
        assert summary['due'] == 3
        assert summary['sent'] == 1
        assert summary['skipped'] == 2
        assert summary['failed'] == 0

        # Only due_send@example.in received an email
        assert [e[0] for e in sent_emails] == ['due_send@example.in']

        db.session.refresh(iou_send)
        db.session.refresh(iou_optout)
        db.session.refresh(iou_cooldown)

        assert iou_send.reminders_sent_count == 1
        assert iou_send.last_reminder_sent_at is not None
        assert iou_send.next_reminder_at is not None
        nxt = iou_send.next_reminder_at
        if nxt.tzinfo is None:
            nxt = nxt.replace(tzinfo=timezone.utc)
        assert nxt > now

        # Opted-out IOU should be disabled and logged
        assert iou_optout.reminder_enabled is False
        assert iou_optout.next_reminder_at is None
        opt_log = IOUReminderLog.query.filter_by(iou_id=iou_optout.id, status='skipped_opt_out').first()
        assert opt_log is not None

        # Cooldown IOU must not increment sent count
        assert int(iou_cooldown.reminders_sent_count or 0) == 0


def test_budget_85_percent_and_frontend_audit_regressions(app, auth_client):
    month = '2026-04'
    c_res = auth_client.post('/api/budget/create', json={
        'month_year': month,
        'category_budgets': {
            'Food': 1000,
            'Travel': 1000,
            'Utilities': 1000,
        },
    })
    assert c_res.status_code == 200

    for cat, amt in (('Food', 850), ('Travel', 849), ('Utilities', 1100)):
        tx = auth_client.post('/api/transaction', json={
            'type': 'expense',
            'category': cat,
            'amount': amt,
            'description': f'{cat} spend',
            'date': f'{month}-10',
        })
        assert tx.status_code in (200, 201)

    prog_res = auth_client.get(f'/api/budget/progress/{month}')
    assert prog_res.status_code == 200
    cat_prog = prog_res.get_json()['progress']['category_progress']

    assert cat_prog['Food']['percentage'] == 85.0
    assert cat_prog['Food']['overspent'] is False
    assert cat_prog['Travel']['percentage'] == 84.9
    assert cat_prog['Travel']['overspent'] is False
    assert cat_prog['Utilities']['percentage'] == 110.0
    assert cat_prog['Utilities']['overspent'] is True

    # Frontend regression checks
    budget_js = (ROOT_DIR / 'static' / 'js' / 'budget.js').read_text(encoding='utf-8')
    assert 'pctVal >= 85' in budget_js
    assert '#D97706' in budget_js

    saas_js = (ROOT_DIR / 'static' / 'js' / 'saas.js').read_text(encoding='utf-8')
    assert 'function sanitizeCsvCell(val)' in saas_js
    assert '/^[=+\\-@\\t\\r]/' in saas_js
    assert 'function downloadReportsCsv()' in saas_js
    assert 'sanitizeCsvCell(' in saas_js

    dashboard_html = (ROOT_DIR / 'templates' / 'dashboard.html').read_text(encoding='utf-8')
    assert 'id="txFromDate"' in dashboard_html
    assert 'id="txToDate"' in dashboard_html

    dashboard_js = (ROOT_DIR / 'static' / 'js' / 'dashboard.js').read_text(encoding='utf-8')
    assert 'function repeatTransaction(txId)' in dashboard_js
    assert "document.getElementById('txFromDate')" in dashboard_js
    assert "document.getElementById('txToDate')" in dashboard_js


def test_recurring_rules_inline_budget_analytics_cashflow_and_fy_reports(app, client, auth_client):
    today_s = datetime.now(timezone.utc).date().strftime('%Y-%m-%d')
    # 1. Create recurring rule due today -> auto-posts once on /api/transactions
    r_res = auth_client.post('/api/transactions/recurring', json={
        'type': 'expense',
        'amount': 12500,
        'category': 'Housing',
        'description': 'Monthly Flat Rent',
        'frequency': 'monthly',
        'next_run_date': today_s,
    })
    assert r_res.status_code == 201
    rule_uid = r_res.get_json()['rule']['rule_uid']

    tx_1 = auth_client.get('/api/transactions').get_json()['transactions']
    rent_rows = [t for t in tx_1 if t.get('description') == 'Monthly Flat Rent']
    assert len(rent_rows) == 1
    # Calling /api/transactions again must not duplicate the recurring transaction
    tx_2 = auth_client.get('/api/transactions').get_json()['transactions']
    assert len([t for t in tx_2 if t.get('description') == 'Monthly Flat Rent']) == 1

    # Toggle & cross-user IDOR isolation
    assert auth_client.post(f'/api/transactions/recurring/{rule_uid}/toggle', json={}).status_code == 200
    other = _make_second_user(app, 'rec_idor')
    assert other.post(f'/api/transactions/recurring/{rule_uid}/toggle', json={}).status_code == 404
    assert other.delete(f'/api/transactions/recurring/{rule_uid}').status_code == 404
    assert auth_client.delete(f'/api/transactions/recurring/{rule_uid}').status_code == 200

    # 2. Inline single-category budget edit
    b_res = auth_client.post('/api/budget/category', json={
        'month_year': '2026-06',
        'category': 'Housing',
        'limit': 18000,
    })
    assert b_res.status_code == 200
    assert b_res.get_json()['total_budget'] == 18000.0

    # 3. Analytics daily_income / daily_expense / avg_daily_spend & MoM deltas
    d_res = auth_client.get('/api/daily?period=weekly')
    assert d_res.status_code == 200
    d_json = d_res.get_json()
    assert len(d_json['daily_income']) == len(d_json['dates'])
    assert len(d_json['daily_expense']) == len(d_json['dates'])
    assert 'avg_daily_spend' in d_json['summary']

    s_json = auth_client.get('/api/stats').get_json()
    assert 'mom_deltas' in s_json

    # 4. Reports FY filter
    rep_fy = auth_client.get('/api/reports/summary?fy=2025-26')
    assert rep_fy.status_code == 200
    assert rep_fy.get_json()['selected_fy'] == '2025-26'
    assert isinstance(rep_fy.get_json()['available_fys'], list)

    # 5. Frontend wiring checks
    root = Path(__file__).resolve().parents[1]
    dash_js = (root / 'static/js/dashboard.js').read_text(encoding='utf-8')
    assert 'tx-mobile-list' in dash_js
    assert 'exportFilteredCsv' in dash_js
    assert 'loadOverviewGoalIouStrip' in dash_js
    assert 'loadRecurringRules' in dash_js
    budget_js = (root / 'static/js/budget.js').read_text(encoding='utf-8')
    assert 'editSingleBudgetCategory' in budget_js
    saas_js = (root / 'static/js/saas.js').read_text(encoding='utf-8')
    assert 'analyticsChartMode' in saas_js
    assert 'reportsFySelect' in saas_js


def test_admin_email_grants_for_admin_and_free_premium(app):
    from core.security import hash_password
    from services.entitlement_service import EntitlementService

    with app.app_context():
        app.config['OWNER_EMAIL'] = 'owner_grant@example.in'
        app.config['OWNER_USER_ID'] = ''
        role_user = Role.query.filter_by(name='user').first()
        role_user_id = role_user.id
        owner = User(
            public_id='own_g1', username='own_g1', email='owner_grant@example.in',
            password_hash=hash_password('OwnerPass!2026'), email_verified=True,
            is_active=True, plan_selection_completed=True, role_id=role_user_id,
        )
        friend = User(
            public_id='fr_g1', username='fr_g1', email='friend@example.in',
            password_hash=hash_password('FriendPass!2026'), email_verified=True,
            is_active=True, plan_selection_completed=True, role_id=role_user_id,
        )
        db.session.add_all([owner, friend])
        db.session.commit()

    def _login(email, pw):
        c = app.test_client()
        assert c.post('/api/login', json={'username': email, 'password': pw}).status_code == 200
        assert c.post('/api/auth/reauthenticate', json={'password': pw}).status_code == 200
        return c

    owner_c = _login('owner_grant@example.in', 'OwnerPass!2026')
    friend_c = _login('friend@example.in', 'FriendPass!2026')

    # Initially friend cannot access /admin and is on free plan
    assert friend_c.get('/api/admin/overview').status_code == 403

    # 1. Owner grants admin by email -> friend can access /admin & /api/admin/overview
    g_adm = owner_c.post('/api/admin/access-grants', json={'email': 'friend@example.in', 'grant_type': 'admin'})
    assert g_adm.status_code == 200
    assert friend_c.get('/api/admin/overview').status_code == 200

    # Delegated admin cannot promote another admin (primary owner only)
    assert friend_c.post('/api/admin/access-grants', json={'email': 'x@example.in', 'grant_type': 'admin'}).status_code == 403

    # Revoke admin -> friend blocked again
    assert owner_c.post('/api/admin/access-grants/revoke', json={'email': 'friend@example.in', 'grant_type': 'admin'}).status_code == 200
    assert friend_c.get('/api/admin/overview').status_code == 403

    # 2. Owner grants free all-access (premium) by email -> friend gets premium immediately
    g_free = owner_c.post('/api/admin/access-grants', json={'email': 'friend@example.in', 'grant_type': 'free_premium'})
    assert g_free.status_code == 200
    with app.app_context():
        u_fr = User.query.filter_by(email='friend@example.in').first()
        ent = EntitlementService.resolve_user_entitlements(u_fr)
        assert ent['plan_id'] == 'premium'
        assert len(ent['features']) > 0 and all(ent['features'].values())

    # Pre-granting for a future signup email also gives premium upon account creation
    assert owner_c.post('/api/admin/access-grants', json={'email': 'future_vip@example.in', 'grant_type': 'free_premium'}).status_code == 200
    with app.app_context():
        vip = User(
            public_id='vip_g1', username='vip_g1', email='future_vip@example.in',
            password_hash=hash_password('VipPass!2026'), email_verified=True,
            is_active=True, plan_selection_completed=True, role_id=role_user_id,
        )
        db.session.add(vip)
        db.session.commit()
        ent_vip = EntitlementService.resolve_user_entitlements(vip)
        assert ent_vip['plan_id'] == 'premium'

    # Revoke free_premium reverts friend back to free
    assert owner_c.post('/api/admin/access-grants/revoke', json={'email': 'friend@example.in', 'grant_type': 'free_premium'}).status_code == 200
    with app.app_context():
        u_fr = User.query.filter_by(email='friend@example.in').first()
        assert EntitlementService.resolve_user_entitlements(u_fr)['plan_id'] == 'free'
