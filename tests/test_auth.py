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
    assert client.get('/dashboard').status_code == 302
    assert '/login' in client.get('/dashboard').location
    assert client.get('/onboarding').status_code == 302
    assert client.get('/admin').status_code == 302

    resp_api = client.get('/api/user')
    assert resp_api.status_code == 401
    assert resp_api.headers.get('X-Robots-Tag') == 'noindex, nofollow'


def test_register_onboarding_login_forgot_reset_and_logout(client):
    assert client.post('/api/login', json={'username': 'demo', 'password': 'demo123'}).status_code == 401

    reg = client.post('/api/register', json={
        'username': 'raj',
        'email': 'raj@example.in',
        'password': 'password123'
    })
    assert reg.status_code == 200
    assert reg.get_json()['plan_id'] == 'free'

    login = client.post('/api/login', json={'username': 'raj', 'password': 'password123'})
    assert login.status_code == 200
    assert login.get_json()['onboarding_completed'] is False

    # Complete onboarding
    ob = client.post('/api/onboarding', json={
        'default_monthly_income': 85000,
        'financial_goal': 'Build emergency reserve'
    })
    assert ob.status_code == 200
    assert ob.get_json()['user']['onboarding_completed'] is True

    # Logout and test password recovery
    assert client.post('/api/logout').status_code == 200
    assert client.get('/api/user').status_code == 401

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

    # Login with new password succeeds
    login2 = client.post('/api/login', json={'username': 'raj@example.in', 'password': 'newpassword456'})
    assert login2.status_code == 200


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
