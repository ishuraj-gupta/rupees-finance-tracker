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
        'password': 'password123'
    })
    assert reg.status_code == 200
    reg_json = reg.get_json()
    assert reg_json['plan_selection_completed'] is False
    assert reg_json['redirect_url'] == '/pricing'

    login = client.post('/api/login', json={'username': 'raj', 'password': 'password123'})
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

    ret_login = client.post('/api/login', json={'username': 'raj', 'password': 'password123'})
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
        'new_password': 'newpassword456'
    })
    assert reset.status_code == 200

    # Token cannot be reused
    reuse = client.post('/api/auth/reset-password', json={
        'token': token,
        'new_password': 'anotherpassword'
    })
    assert reuse.status_code == 400

    # Login with new password succeeds and redirects to /dashboard
    login2 = client.post('/api/login', json={'username': 'raj@example.in', 'password': 'newpassword456'})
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
    })
    c = app.test_client()
    assert c.post('/api/login', json={'username': 'ishuraj', 'password': 'legacy123'}).status_code == 200
    txs = c.get('/api/transactions').get_json()['transactions']
    assert len(txs) == 1
    assert txs[0]['id'] == 987654321
    assert txs[0]['amount'] == 100.0
