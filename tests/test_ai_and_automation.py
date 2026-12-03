from unittest.mock import patch
from db.database import db
from db.models import FinancialAccount, User
from services.aa_integration_service import AAIntegrationService
from services.subscription_service import SubscriptionService


def test_ai_budget_planner_validation_periods_and_failure(app, auth_client):
    with app.app_context():
        user = User.query.filter_by(username='testuser').first()
        SubscriptionService.activate_paid_plan(user, 'pro', 'stripe', 'pi_pro')

    # Record a real transaction first
    auth_client.post('/api/transaction', json={
        'type': 'expense', 'amount': 12000, 'category': 'Groceries', 'date': '2026-12-01', 'description': 'Supermarket'
    })

    # Invalid input rejected
    bad = auth_client.post('/api/ai/budget/generate', json={'monthly_income': -500, 'period_type': 'monthly'})
    assert bad.status_code == 400

    # Mock real AI provider response (including an unwanted Loan EMI key to verify strict exclusion)
    mocked_ai = {
        'recommended_monthly_budget': 40000,
        'weekly_spending_allowance': 9237.88,
        'daily_spending_allowance': 1290.32,
        'recommended_savings_amount': 10000,
        'category_allocations': {
            'Groceries': 8000,
            'Utilities': 4000,
            'Dining Out': 3000,
            'Home Loan EMI': 20000,  # Must be stripped by strict rule
        },
        'spending_recommendations': ['Keep groceries under ₹8,000 this month.'],
        'improvement_suggestions': ['Automate ₹10,000 SIP at salary credit.'],
        'deviation_alerts': [],
    }

    with patch('services.ai_budget_service.AIBudgetService._call_ai_provider', return_value=(mocked_ai, 'gemini', 'gemini-2.5-flash')):
        res = auth_client.post('/api/ai/budget/generate', json={
            'monthly_income': 50000,
            'fixed_expenses': 15000,
            'variable_expenses': 10000,
            'savings_target': 20,
            'period_type': 'daily',
            'month_year': '2026-12',
            'financial_goals': 'Emergency reserve',
        })
    assert res.status_code == 200
    body = res.get_json()
    plan = body['plan']
    assert plan['daily_spending_allowance'] == 1290.32
    assert plan['weekly_spending_allowance'] == 9237.88
    assert plan['recommended_monthly_budget'] == 40000.0
    assert 'Home Loan EMI' not in plan['category_allocations']
    # Overspending alert detected because actual Groceries (12000) > limit (8000)
    assert any('Groceries' in a for a in plan['deviation_alerts'])

    # Apply AI plan -> creates monthly budget, does NOT fabricate transactions
    apply_res = auth_client.post(f"/api/ai/budget/plans/{body['plan_uid']}/apply", json={})
    assert apply_res.status_code == 200
    assert len(auth_client.get('/api/transactions').get_json()['transactions']) == 1


def test_premium_aa_rejects_secrets_and_deduplicates(app, auth_client):
    with app.app_context():
        user = User.query.filter_by(username='testuser').first()
        SubscriptionService.activate_paid_plan(user, 'premium', 'razorpay', 'pay_prem')

    # Forbidden credential rejection (UPI PIN / password / CVV / OTP)
    bad = auth_client.post('/api/automation/consents', json={
        'institution_name': 'HDFC Bank (AA FIP)',
        'account_type': 'upi',
        'explicit_consent': True,
        'upi_pin': '123456',
    })
    assert bad.status_code == 400
    assert bad.get_json()['code'] == 'SENSITIVE_CREDENTIAL_REJECTED'

    # Unconfigured AA credentials returns honest 503
    unconf = auth_client.post('/api/automation/consents', json={
        'institution_name': 'HDFC Bank (AA FIP)',
        'account_type': 'bank',
        'explicit_consent': True,
    })
    assert unconf.status_code == 503
    assert unconf.get_json()['code'] == 'PROVIDER_CREDENTIALS_REQUIRED'

    # Verify duplicate detection during verified batch ingestion
    with app.app_context():
        user = User.query.filter_by(username='testuser').first()
        acc = FinancialAccount(
            account_uid='acc_test_1',
            user_id=user.id,
            provider='setu_aa',
            account_type='bank',
            institution_name='HDFC Bank',
            masked_account_number='XXXX1234',
            status='connected',
        )
        db.session.add(acc)
        db.session.commit()

        batch = [{
            'provider_tx_id': 'tx_aa_001',
            'tx_type': 'expense',
            'amount': 450.0,
            'category': 'Groceries',
            'tx_date': '2026-12-01',
            'description': 'UPI Merchant',
        }]
        r1 = AAIntegrationService.ingest_verified_provider_batch(user, acc, batch)
        r2 = AAIntegrationService.ingest_verified_provider_batch(user, acc, batch)
        assert r1['imported'] == 1 and r1['duplicates'] == 0
        assert r2['imported'] == 0 and r2['duplicates'] == 1
