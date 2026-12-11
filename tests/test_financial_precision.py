"""Independent verification tests for Decimal financial precision, GST exemptions, Year-1 loan tax math, pagination, and refund webhooks."""
import hashlib
import hmac
import json
import os
from datetime import datetime
from unittest.mock import patch

from core.finance_tracker import GST_RATES, round_money
from core.loan_calculator import IndianLoanEMICalculator
from db.database import db
from db.models import AuditLog, Payment, User
from services.entitlement_service import EntitlementService


def test_decimal_rounding_and_sub_paisa_accumulation(auth_client):
    """Ensure ROUND_HALF_UP and Decimal summation prevent binary float drift."""
    assert round_money('1.005') == 1.01
    assert round_money('2.675') == 2.68

    today = datetime.now().strftime('%Y-%m-%d')
    for amt in ('0.10', '0.20', '100.15', '200.25'):
        r = auth_client.post('/api/transaction', json={
            'type': 'income',
            'amount': amt,
            'category': 'Interest',
            'date': today,
            'description': f'Decimal check {amt}',
        })
        assert r.status_code == 200

    stats = auth_client.get('/api/stats').get_json()
    assert stats['totals']['income'] == 300.7
    assert stats['totals']['savings'] == 300.7


def test_gst_rates_exemptions_and_special_slabs(auth_client):
    """Verify exempt Indian categories accrue 0 GST and Dining Out / Gold Purchase use 5% / 3%."""
    today = datetime.now().strftime('%Y-%m-%d')
    exempt = ['Rent/EMI', 'Education', 'Medical Expenses', 'Insurance Premium', 'Mutual Fund SIP', 'Water Bill']
    for cat in exempt:
        assert GST_RATES[cat] == 0
        resp = auth_client.post('/api/transaction', json={
            'type': 'expense',
            'amount': 1000,
            'category': cat,
            'date': today,
        })
        assert resp.status_code == 200
        tx = resp.get_json()['transaction']
        assert tx['gst_amount'] is None

    dining = auth_client.post('/api/transaction', json={
        'type': 'expense', 'amount': 2000, 'category': 'Dining Out', 'date': today
    }).get_json()['transaction']
    assert dining['gst_rate'] == 5.0
    assert dining['gst_amount'] == 100.0

    gold = auth_client.post('/api/transaction', json={
        'type': 'expense', 'amount': 10000, 'category': 'Gold Purchase', 'date': today
    }).get_json()['transaction']
    assert gold['gst_rate'] == 3.0
    assert gold['gst_amount'] == 300.0

    stats = auth_client.get('/api/stats').get_json()
    assert stats['totals']['gst_paid'] == 400.0


def test_loan_year1_amortization_caps_and_zero_rate():
    """Verify Section 80C/24 Year-1 caps, zero-interest EMI, and invalid input handling."""
    short_loan = IndianLoanEMICalculator.get_loan_breakup(1200000, 8.5, 5)
    # Year-1 principal repayment exceeds ₹1,50,000 on a 5-year ₹12L loan -> capped at 150000.0
    assert short_loan['tax_benefits']['section_80c'] == 150000.0
    assert 0 < short_loan['tax_benefits']['section_24'] < 120000.0

    zero_rate = IndianLoanEMICalculator.calculate_emi(120000, 0, 1)
    assert zero_rate == 10000.0

    try:
        IndianLoanEMICalculator.calculate_emi('NaN', 8.5, 10)
        assert False, 'Expected ValueError for NaN principal'
    except ValueError:
        pass


def test_transaction_pagination_and_validation(auth_client):
    """Verify server-side limit/offset pagination returns metadata while staying backward compatible."""
    today = datetime.now().strftime('%Y-%m-%d')
    for i in range(5):
        auth_client.post('/api/transaction', json={
            'type': 'expense',
            'amount': 100 + i,
            'category': 'Groceries',
            'date': today,
            'description': f'Item {i}',
        })

    full = auth_client.get('/api/transactions').get_json()
    assert full['total'] == 5
    assert full['has_more'] is False
    assert len(full['transactions']) == 5

    page1 = auth_client.get('/api/transactions?limit=2&offset=0').get_json()
    assert page1['total'] == 5
    assert page1['limit'] == 2
    assert page1['offset'] == 0
    assert page1['has_more'] is True
    assert len(page1['transactions']) == 2

    page3 = auth_client.get('/api/transactions?limit=2&offset=4').get_json()
    assert page3['total'] == 5
    assert page3['has_more'] is False
    assert len(page3['transactions']) == 1

    bad = auth_client.get('/api/transactions?limit=abc')
    assert bad.status_code == 400


def test_budget_suggestions_create_no_user_data_files(auth_client, tmp_path):
    """Verify database-backed BudgetService does not write legacy user_data JSON files."""
    resp = auth_client.post('/api/budget/suggestions', json={'income': 60000, 'savings_target': 25})
    assert resp.status_code == 200
    assert not os.path.exists('user_data/testuser_budgets.json')


def test_razorpay_refund_and_stripe_cancellation_webhooks(app, auth_client):
    """Verify signed refund and subscription cancellation webhooks revert user to Free and log audit events."""
    app.config['RAZORPAY_WEBHOOK_SECRET'] = 'rzp_wh_test_secret_123'
    app.config['STRIPE_WEBHOOK_SECRET'] = 'whsec_test_123'

    with app.app_context():
        user = User.query.filter_by(username='testuser').first()
        from services.subscription_service import SubscriptionService
        sub = SubscriptionService.activate_paid_plan(user, 'pro', 'razorpay', 'pay_rzp_refund_1')
        p = Payment(
            payment_uid='pay_uid_rzp_refund',
            user_id=user.id,
            plan_id='pro',
            amount_cents=50000,
            currency='INR',
            status='verified',
            provider='razorpay',
            provider_order_id='order_rzp_refund_1',
            provider_payment_id='pay_rzp_refund_1',
            subscription_id=sub.subscription_id,
            invoice_number='INV-RZP-1',
        )
        db.session.add(p)
        db.session.commit()
        assert EntitlementService.resolve_user_entitlements(user)['plan_id'] == 'pro'

    refund_payload = json.dumps({
        'event': 'refund.processed',
        'event_id': 'evt_rzp_refund_1',
        'payload': {
            'refund': {'entity': {'id': 'rfnd_1', 'payment_id': 'pay_rzp_refund_1'}},
        },
    }).encode('utf-8')
    sig = hmac.new(b'rzp_wh_test_secret_123', refund_payload, hashlib.sha256).hexdigest()

    wh_resp = auth_client.post(
        '/api/webhooks/razorpay',
        data=refund_payload,
        headers={'X-Razorpay-Signature': sig, 'Content-Type': 'application/json'},
    )
    assert wh_resp.status_code == 200
    assert wh_resp.get_json()['success'] is True

    with app.app_context():
        user = User.query.filter_by(username='testuser').first()
        refreshed_pay = Payment.query.filter_by(payment_uid='pay_uid_rzp_refund').first()
        assert refreshed_pay.status == 'refunded'
        assert EntitlementService.resolve_user_entitlements(user)['plan_id'] == 'free'
        assert AuditLog.query.filter_by(user_id=user.id, action='PAYMENT_REFUNDED').first() is not None

        # Now test Stripe customer.subscription.deleted webhook revert to Free
        sub2 = SubscriptionService.activate_paid_plan(user, 'premium', 'stripe', 'sub_stripe_del_1')
        assert EntitlementService.resolve_user_entitlements(user)['plan_id'] == 'premium'
        sub2_id = sub2.subscription_id

    stripe_event = {
        'id': 'evt_stripe_del_1',
        'type': 'customer.subscription.deleted',
        'data': {'object': {'id': 'sub_stripe_del_1'}},
    }
    with patch('services.payment_service.stripe.Webhook.construct_event', return_value=stripe_event):
        s_resp = auth_client.post(
            '/api/webhooks/stripe',
            data=json.dumps(stripe_event).encode('utf-8'),
            headers={'Stripe-Signature': 't=1,v1=valid', 'Content-Type': 'application/json'},
        )
        assert s_resp.status_code == 200
        assert s_resp.get_json()['success'] is True

    with app.app_context():
        user = User.query.filter_by(username='testuser').first()
        assert EntitlementService.resolve_user_entitlements(user)['plan_id'] == 'free'
        assert AuditLog.query.filter_by(user_id=user.id, action='SUBSCRIPTION_DELETED_WEBHOOK', resource_id=sub2_id).first() is not None
