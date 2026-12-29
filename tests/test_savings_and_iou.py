"""Comprehensive tests for Savings Goals and Lending/Borrowing (IOU Ledger)."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import patch

from db.database import db
from db.models import IOUTransaction, IOUVerificationToken, Role, SavingsGoal, User
from services.iou_service import IOUService, calculate_interest_amount, compute_next_reminder_at


def _make_second_user(app):
    from core.security import hash_password
    with app.app_context():
        role = Role.query.filter_by(name='user').first()
        u = User(
            public_id='other_sg_01',
            username='otheruser_sg',
            email='other_sg@example.in',
            password_hash=hash_password('StrongPass!2026'),
            email_verified=True,
            is_active=True,
            plan_selection_completed=True,
            role_id=role.id,
        )
        db.session.add(u)
        db.session.commit()
    c = app.test_client()
    r = c.post('/api/login', json={'username': 'otheruser_sg', 'password': 'StrongPass!2026'})
    assert r.status_code == 200
    return c


def test_savings_goals_crud_pace_withdrawals_overdue_and_isolation(app, auth_client):
    # Validation: reject <= 0 target, negative initial, overfunding
    assert auth_client.post('/api/savings/goals', json={'name': 'Bad', 'target_amount': 0}).status_code == 400
    assert auth_client.post('/api/savings/goals', json={'name': 'Bad', 'target_amount': 1000, 'initial_amount': -10}).status_code == 400
    assert auth_client.post('/api/savings/goals', json={'name': 'Bad', 'target_amount': 1000, 'initial_amount': 1500}).status_code == 400

    future_date = (datetime.now().date() + timedelta(days=60)).strftime('%Y-%m-%d')
    res = auth_client.post('/api/savings/goals', json={
        'name': 'Emergency Fund',
        'target_amount': '200000',
        'initial_amount': '50000',
        'target_date': future_date,
        'category': 'Emergency',
        'priority': 'high',
    })
    assert res.status_code == 201
    goal = res.get_json()['goal']
    uid = goal['goal_uid']
    assert goal['remaining_amount'] == 150000.0
    assert goal['progress_pct'] == 25.0
    assert goal['required_monthly'] > 0
    assert goal['required_weekly'] > 0

    # Edit goal
    ed = auth_client.put(f'/api/savings/goals/{uid}', json={'description': '6 months buffer'})
    assert ed.status_code == 200
    assert ed.get_json()['goal']['description'] == '6 months buffer'

    # Contribution & idempotency
    c1 = auth_client.post(f'/api/savings/goals/{uid}/entries', json={
        'entry_type': 'contribution',
        'amount': '25000.50',
        'client_request_id': 'sg-req-1',
    })
    assert c1.status_code == 201
    assert c1.get_json()['goal']['current_amount'] == 75000.5
    c_dup = auth_client.post(f'/api/savings/goals/{uid}/entries', json={
        'entry_type': 'contribution',
        'amount': '25000.50',
        'client_request_id': 'sg-req-1',
    })
    assert c_dup.status_code == 200
    assert c_dup.get_json()['duplicate'] is True

    # Withdrawal requires reason and cannot exceed current_amount
    assert auth_client.post(f'/api/savings/goals/{uid}/entries', json={'entry_type': 'withdrawal', 'amount': 1000}).status_code == 400
    assert auth_client.post(f'/api/savings/goals/{uid}/entries', json={'entry_type': 'withdrawal', 'amount': 90000, 'reason': 'Too much'}).status_code == 400
    w1 = auth_client.post(f'/api/savings/goals/{uid}/entries', json={
        'entry_type': 'withdrawal',
        'amount': '0.50',
        'reason': 'Minor correction',
    })
    assert w1.status_code == 201
    assert w1.get_json()['goal']['current_amount'] == 75000.0

    # Cross-user isolation
    other_client = _make_second_user(app)
    assert other_client.get(f'/api/savings/goals/{uid}/entries').status_code == 404
    assert other_client.post(f'/api/savings/goals/{uid}/entries', json={'entry_type': 'contribution', 'amount': 100}).status_code == 404

    # Pause & Resume & Auto-complete
    assert auth_client.post(f'/api/savings/goals/{uid}/status', json={'status': 'paused'}).get_json()['goal']['effective_status'] == 'paused'
    assert auth_client.post(f'/api/savings/goals/{uid}/status', json={'status': 'active'}).get_json()['goal']['effective_status'] == 'active'
    fin = auth_client.post(f'/api/savings/goals/{uid}/entries', json={'entry_type': 'contribution', 'amount': 125000})
    assert fin.status_code == 201
    assert fin.get_json()['goal']['effective_status'] == 'completed'

    # Overdue goal must report overdue and not negative pace
    past_date = (datetime.now().date() - timedelta(days=5)).strftime('%Y-%m-%d')
    ov = auth_client.post('/api/savings/goals', json={'name': 'Laptop', 'target_amount': 80000, 'target_date': past_date}).get_json()['goal']
    assert ov['effective_status'] == 'overdue'
    assert ov['required_monthly'] is None
    assert ov['required_weekly'] is None


def test_iou_verification_partial_repayment_interest_reminders_and_settlement(app, auth_client):
    # Reject invalid/self email and <= 0 principal
    assert auth_client.post('/api/iou/transactions', json={'direction': 'lent', 'counterparty_name': 'A', 'counterparty_email': 'bad', 'principal_amount': 100}).status_code == 400
    assert auth_client.post('/api/iou/transactions', json={'direction': 'lent', 'counterparty_name': 'A', 'counterparty_email': 'a@b.com', 'principal_amount': 0}).status_code == 400

    sent_emails = []
    def _fake_send(to_email, subject, text_body, html_body):
        sent_emails.append((to_email, subject, text_body))
        return True, ''

    with patch('services.email_service._send_email', side_effect=_fake_send):
        r_lent = auth_client.post('/api/iou/transactions', json={
            'direction': 'lent',
            'counterparty_name': 'Rohan',
            'counterparty_email': 'rohan@example.in',
            'principal_amount': '10000',
            'transaction_date': '2026-01-01',
            'expected_repayment_date': '2026-12-31',
            'interest_enabled': True,
            'interest_type': 'none',
            'reminder_frequency': 'weekly',
            'reminder_enabled': True,
        })
        assert r_lent.status_code == 201
        iou_uid = r_lent.get_json()['iou']['iou_uid']
        assert r_lent.get_json()['iou']['status'] == 'pending_verification'
        assert len(sent_emails) == 1
        assert 'Please Verify a Money Transaction' in sent_emails[0][1]

        # Must NOT count as ordinary expense/income in /api/stats
        stats = auth_client.get('/api/stats').get_json()
        assert stats['totals']['expense'] == 0
        assert stats['totals']['income'] == 0

        # Extract raw token from email text
        import re
        m = re.search(r'/iou/verify/([A-Za-z0-9_-]+)', sent_emails[0][2])
        assert m
        raw_tok = m.group(1)

        # Public verify GET renders confirmation page without consuming token
        assert auth_client.get(f'/iou/verify/{raw_tok}').status_code == 200
        # POST YES verifies IOU
        v_ok = auth_client.post('/api/iou/verify', json={'token': raw_tok, 'choice': 'yes'})
        assert v_ok.status_code == 200
        # Replay of single-use token must fail (409)
        assert auth_client.post('/api/iou/verify', json={'token': raw_tok, 'choice': 'yes'}).status_code == 409

        # Partial repayments: ₹2000 then ₹3000 -> ₹5000 outstanding
        rep1 = auth_client.post(f'/api/iou/transactions/{iou_uid}/repayments', json={'amount': '2000', 'repayment_date': '2026-02-01', 'request_confirmation': True})
        assert rep1.status_code == 201
        assert rep1.get_json()['iou']['outstanding_principal'] == 8000.0

        rep2 = auth_client.post(f'/api/iou/transactions/{iou_uid}/repayments', json={'amount': '3000', 'repayment_date': '2026-03-01'})
        assert rep2.status_code == 201
        assert rep2.get_json()['iou']['outstanding_principal'] == 5000.0

        # Overpayment rejected
        assert auth_client.post(f'/api/iou/transactions/{iou_uid}/repayments', json={'amount': '5000.01'}).status_code == 400

        # Send manual reminder + pause/resume
        assert auth_client.post(f'/api/iou/transactions/{iou_uid}/reminders', json={'action': 'send_now'}).status_code == 200
        assert auth_client.post(f'/api/iou/transactions/{iou_uid}/reminders', json={'action': 'pause'}).get_json()['iou']['reminder_paused'] is True
        assert auth_client.post(f'/api/iou/transactions/{iou_uid}/reminders', json={'action': 'resume'}).get_json()['iou']['reminder_paused'] is False

        # Pay remaining ₹5000 and settle
        rep3 = auth_client.post(f'/api/iou/transactions/{iou_uid}/repayments', json={'amount': '5000', 'repayment_date': '2026-04-01'})
        assert rep3.status_code == 201
        assert rep3.get_json()['iou']['total_outstanding'] == 0.0

        sett = auth_client.post(f'/api/iou/transactions/{iou_uid}/settle', json={})
        assert sett.status_code == 200
        m2 = re.search(r'/iou/verify/([A-Za-z0-9_-]+)', sent_emails[-1][2])
        assert m2
        assert auth_client.post('/api/iou/verify', json={'token': m2.group(1), 'choice': 'yes'}).status_code == 200
        detail = auth_client.get(f'/api/iou/transactions/{iou_uid}').get_json()['iou']
        assert detail['status'] == 'settled'
        assert detail['reminder_enabled'] is False

        # Disputed IOU test (borrowed direction) + rejection
        b_res = auth_client.post('/api/iou/transactions', json={
            'direction': 'borrowed',
            'counterparty_name': 'Suresh',
            'counterparty_email': 'suresh@example.in',
            'principal_amount': '0.01',
            'transaction_date': '2024-02-29',
        })
        assert b_res.status_code == 201
        b_uid = b_res.get_json()['iou']['iou_uid']
        m3 = re.search(r'/iou/verify/([A-Za-z0-9_-]+)', sent_emails[-1][2])
        assert auth_client.post('/api/iou/verify', json={'token': m3.group(1), 'choice': 'no'}).status_code == 200
        assert auth_client.get(f'/api/iou/transactions/{b_uid}').get_json()['iou']['status'] == 'disputed'

    # Cross-user IDOR isolation
    other_client = _make_second_user(app)
    assert other_client.get(f'/api/iou/transactions/{iou_uid}').status_code == 404
    assert other_client.post(f'/api/iou/transactions/{iou_uid}/repayments', json={'amount': 100}).status_code == 404


def test_interest_engine_and_month_end_reminder_scheduling():
    # Simple interest: P=10000, 12% yearly for 365 days = 1200.00
    si = calculate_interest_amount(Decimal('10000'), Decimal('12'), 'yearly', 'simple', 'yearly', '2026-01-01', '2027-01-01')
    assert si == Decimal('1200.00')

    # Monthly rate 1% (= 12% annual) for 365 days simple = 1200.00
    mi = calculate_interest_amount(Decimal('10000'), Decimal('1'), 'monthly', 'simple', 'monthly', '2026-01-01', '2027-01-01')
    assert mi == Decimal('1200.00')

    # Compound interest: P=10000, 12% yearly compounded monthly for 1 year > 1200
    ci = calculate_interest_amount(Decimal('10000'), Decimal('12'), 'yearly', 'compound', 'monthly', '2026-01-01', '2027-01-01')
    assert ci > Decimal('1200.00')

    # Month-end reminder handling: Jan 31 + 1 month -> Feb 28 (non-leap) or Feb 29 (leap)
    jan31 = datetime(2026, 1, 31, 9, 0, tzinfo=timezone.utc)
    nxt = compute_next_reminder_at('monthly', None, '09:00', 'UTC', after_dt=jan31)
    assert nxt.year == 2026 and nxt.month == 2 and nxt.day == 28
