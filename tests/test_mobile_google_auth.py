import json
from core.security import cache_set
from db.database import db
from db.models import Role, User
from services.auth_service import AuthService


def test_mobile_google_exchange_single_use_and_validation(app, client):
    with app.test_request_context('/api/auth/google/callback'):
        role = Role.query.first()
        u = User(
            public_id='mob_g_1',
            username='mobgoogle',
            email='mobgoogle@example.com',
            password_hash='x',
            role_id=role.id,
            auth_provider='google',
            google_sub='sub_mob_123',
            email_verified=True,
            is_active=True,
        )
        db.session.add(u)
        db.session.commit()

        tokens = AuthService()._create_session_tokens(u, remember_me=True, mfa_verified=True)
        payload = {
            'success': True,
            'username': u.username,
            'email': u.email,
            'entitlements': {'plan_id': 'free'},
            '_tokens': tokens,
        }
        cache_set('g_mob:valid_code_123', json.dumps(payload), ttl_seconds=60)

    # First exchange succeeds and sets cookies
    r1 = client.post('/api/auth/google/mobile-exchange', json={'code': 'valid_code_123'})
    assert r1.status_code == 200
    assert r1.get_json()['success'] is True
    assert client.get('/api/auth/me').status_code == 200

    # Second exchange with the same code fails (single-use)
    r2 = client.post('/api/auth/google/mobile-exchange', json={'code': 'valid_code_123'})
    assert r2.status_code == 401

    # Invalid code rejected
    r3 = client.post('/api/auth/google/mobile-exchange', json={'code': ''})
    assert r3.status_code == 400
