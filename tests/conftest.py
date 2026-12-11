import os
import pytest
from core.security import rate_limiter
from finance_app import create_app


@pytest.fixture
def app(tmp_path):
    rate_limiter.reset()
    users_file = os.path.join(tmp_path, 'users.json')
    user_data_dir = os.path.join(tmp_path, 'user_data')
    test_app = create_app({
        'TESTING': True,
        'SECRET_KEY': 'test-secret-key',
        'USERS_FILE': users_file,
        'USER_DATA_DIR': user_data_dir,
        'CSRF_ENABLED': False,
        'RATE_LIMIT_ENABLED': False,
        'CAPTCHA_ENABLED': False,
        'ADMIN_EMAIL': 'ishurajgupta618@gamil.com',
    })
    yield test_app


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def auth_client(client):
    reg = client.post('/api/register', json={
        'username': 'testuser',
        'email': 'testuser@example.in',
        'password': 'StrongPass!2026'
    })
    assert reg.status_code == 200
    resp = client.post('/api/login', json={'username': 'testuser', 'password': 'StrongPass!2026'})
    assert resp.status_code == 200
    assert resp.get_json()['success'] is True
    act = client.post('/api/subscription/activate-free')
    assert act.status_code == 200
    assert act.get_json()['entitlements']['plan_id'] == 'free'
    return client
