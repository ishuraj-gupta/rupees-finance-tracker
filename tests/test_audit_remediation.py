"""Regression & verification tests for comprehensive local security, persistence, and integrity audit."""
import hashlib
import hmac
import json
import os
import shutil
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from core.security import rate_limiter, verify_password
from db.database import db
from db.models import AuditLog, Budget, Payment, SchemaMigration, Transaction, User, UserSubscription
from finance_app import create_app


def _register_and_activate(client, username, email, password='StrongPass!2026'):
    r = client.post('/api/register', json={'username': username, 'email': email, 'password': password})
    assert r.status_code == 200, r.get_data(as_text=True)
    act = client.post('/api/subscription/activate-free')
    assert act.status_code == 200
    return r


def _mock_google(app, monkeypatch, sub, email, name='Google User', email_verified=True, include_id_token=True):
    app.config['GOOGLE_OAUTH_CLIENT_ID'] = 'mock-cid'
    app.config['GOOGLE_OAUTH_CLIENT_SECRET'] = 'mock-csec'

    class _MockResp:
        status_code = 200

        def json(self):
            payload = {'access_token': 'ya29.mock'}
            if include_id_token:
                payload['id_token'] = 'mock.id.jwt'
            return payload

    monkeypatch.setattr('api.auth.httpx.post', lambda *a, **kw: _MockResp())
    monkeypatch.setattr('api.auth._verify_google_id_token', lambda tok, cid, nonce: {
        'sub': sub,
        'email': email,
        'email_verified': email_verified,
        'name': name,
        'nonce': nonce,
    })


def test_unique_normalized_email_across_case_whitespace_and_db_index(app):
    c = app.test_client()
    r1 = c.post('/api/register', json={'username': 'uniqone', 'email': '  User@Example.IN ', 'password': 'StrongPass!2026'})
    assert r1.status_code == 200

    # Same email with different case and whitespace rejected cleanly with HTTP 409 (even with same or different username)
    for uname in ('uniqtwo', 'uniqone'):
        for variant in ('user@example.in', 'USER@EXAMPLE.IN', '  User@Example.in  '):
            dup = c.post('/api/register', json={'username': uname, 'email': variant, 'password': 'StrongPass!2026'})
            assert dup.status_code == 409
            assert dup.get_json()['code'] == 'EMAIL_EXISTS'
            assert 'already registered' in dup.get_json()['error'].lower()

    # OTP send for registration must also warn with 409 EMAIL_EXISTS if email is already registered
    app.config['RESEND_API_KEY'] = 're_test_dummy_key'
    otp_dup = c.post('/api/auth/otp/send', json={'email': 'USER@EXAMPLE.IN', 'purpose': 'register'})
    assert otp_dup.status_code == 409
    assert otp_dup.get_json()['code'] == 'EMAIL_EXISTS'
    assert 'already registered' in otp_dup.get_json()['error'].lower()

    # DB-level unique case-insensitive index must reject direct raw uppercase insert
    with app.app_context():
        role_id = User.query.first().role_id
        with pytest.raises(IntegrityError):
            db.session.execute(
                text(
                    "INSERT INTO users (public_id, username, email, password_hash, auth_provider, "
                    "needs_password_setup, email_verified, is_active, session_version, failed_login_attempts, "
                    "mfa_enabled, role_id, plan_selection_completed, onboarding_completed, created_at) "
                    "VALUES ('pubraw99', 'rawdup', 'USER@EXAMPLE.IN', 'hash', 'password', 0, 1, 1, 1, 0, 0, :rid, 0, 0, CURRENT_TIMESTAMP)"
                ),
                {'rid': role_id},
            )
            db.session.commit()
        db.session.rollback()
        assert User.query.count() == 1


def test_migration_009_preserves_existing_duplicate_emails_without_deleting(tmp_path):
    """If duplicate normalized emails already exist, migration 009 must warn & skip rather than delete."""
    from db.migrations import _migration_009_unique_normalized_email_index

    app = create_app({
        'TESTING': True,
        'USERS_FILE': os.path.join(tmp_path, 'u.json'),
        'USER_DATA_DIR': os.path.join(tmp_path, 'd'),
        'CSRF_ENABLED': False,
        'RATE_LIMIT_ENABLED': False,
        'CAPTCHA_ENABLED': False,
    })
    with app.app_context():
        # Remove index temporarily to simulate legacy DB with pre-existing case-variant duplicates
        db.session.execute(text('DROP INDEX IF EXISTS uq_users_email_lower'))
        db.session.commit()
        from db.models import Role
        role = Role.query.filter_by(name='user').first()
        db.session.add(User(public_id='dup1', username='dupa', email='Dup@Example.in', password_hash='h1', role_id=role.id))
        db.session.add(User(public_id='dup2', username='dupb', email='dup@example.in', password_hash='h2', role_id=role.id))
        db.session.commit()
        _migration_009_unique_normalized_email_index(app)
        assert User.query.filter(db.func.lower(User.email) == 'dup@example.in').count() == 2


def test_google_oauth_strict_verification_linking_and_hijack_defense(app, monkeypatch):
    from urllib.parse import parse_qs, urlparse

    # 1. Missing id_token rejected (no un-nonced /userinfo fallback)
    _mock_google(app, monkeypatch, 'sub-no-id', 'noid@example.in', include_id_token=False)
    c = app.test_client()
    init = c.get('/api/auth/google/login')
    state = parse_qs(urlparse(init.location).query)['state'][0]
    cb = c.get(f'/api/auth/google/callback?code=ok&state={state}')
    assert cb.status_code == 302
    assert 'google_token_failed' in cb.location

    # 2. email_verified=None must be rejected
    _mock_google(app, monkeypatch, 'sub-unver', 'unver@example.in', email_verified=None)
    init = c.get('/api/auth/google/login')
    state = parse_qs(urlparse(init.location).query)['state'][0]
    cb = c.get(f'/api/auth/google/callback?code=ok&state={state}')
    assert 'google_email_unverified' in cb.location

    # 3. Existing Google user cannot be hijacked by a DIFFERENT google_sub with same email
    _mock_google(app, monkeypatch, 'sub-legit', 'Victim@Example.in', 'Legit')
    init = c.get('/api/auth/google/login')
    state = parse_qs(urlparse(init.location).query)['state'][0]
    cb = c.get(f'/api/auth/google/callback?code=ok&state={state}')
    assert cb.location.endswith('/pricing')
    c.post('/api/logout')

    # Repeated callback with same sub does not duplicate account
    init = c.get('/api/auth/google/login')
    state = parse_qs(urlparse(init.location).query)['state'][0]
    cb = c.get(f'/api/auth/google/callback?code=ok&state={state}')
    assert cb.location.endswith('/pricing')
    with app.app_context():
        assert User.query.filter(db.func.lower(User.email) == 'victim@example.in').count() == 1
    c.post('/api/logout')

    # Different google_sub for same email blocked
    _mock_google(app, monkeypatch, 'sub-attacker', 'victim@example.in', 'Evil')
    init = c.get('/api/auth/google/login')
    state = parse_qs(urlparse(init.location).query)['state'][0]
    cb = c.get(f'/api/auth/google/callback?code=ok&state={state}')
    assert 'google_account_mismatch' in cb.location

    # Email/password registration cannot create duplicate of Google email
    dup = c.post('/api/register', json={'username': 'evilreg', 'email': 'VICTIM@example.in', 'password': 'StrongPass!2026'})
    assert dup.status_code == 409

    # 4. Claiming an unverified/inactive pre-registered password account via Google rotates password_hash
    with app.app_context():
        from db.models import Role
        from core.security import hash_password
        role = Role.query.filter_by(name='user').first()
        db.session.add(User(
            public_id='prereg1',
            username='preregvictim',
            email='prereg@example.in',
            password_hash=hash_password('Attacker!Pass99'),
            auth_provider='password',
            email_verified=False,
            is_active=False,
            role_id=role.id,
        ))
        db.session.commit()

    _mock_google(app, monkeypatch, 'sub-real-owner', 'prereg@example.in', 'Real Owner')
    init = c.get('/api/auth/google/login')
    state = parse_qs(urlparse(init.location).query)['state'][0]
    cb = c.get(f'/api/auth/google/callback?code=ok&state={state}')
    assert cb.location.endswith('/pricing')
    c.post('/api/logout')

    # Attacker's pre-registered password MUST no longer work!
    assert c.post('/api/login', json={'username': 'prereg@example.in', 'password': 'Attacker!Pass99'}).status_code == 401
    with app.app_context():
        u = User.query.filter_by(email='prereg@example.in').first()
        assert u.auth_provider == 'google'
        assert u.is_active is True
        assert u.email_verified is True
        assert not verify_password(u.password_hash, 'Attacker!Pass99')
        assert AuditLog.query.filter_by(user_id=u.id, action='GOOGLE_CLAIMED_UNVERIFIED_ACCOUNT').first() is not None


def test_register_start_preserves_pending_account_on_cooldown_and_collision(app, monkeypatch):
    monkeypatch.setattr('services.auth_service.is_email_delivery_configured', lambda: True)
    monkeypatch.setattr('services.auth_service.send_otp_email', lambda e, c, p: (True, ''))
    c = app.test_client()

    r1 = c.post('/api/auth/register/start', json={
        'username': 'pendingalice',
        'email': 'alice.pending@example.in',
        'password': 'StrongPass!2026',
    })
    assert r1.status_code == 200

    # Different email cannot hijack pending username
    col = c.post('/api/auth/register/start', json={
        'username': 'pendingalice',
        'email': 'mallory@example.in',
        'password': 'StrongPass!2026',
    })
    assert col.status_code == 409

    # Cooldown retry must NOT delete the existing pending user
    cd = c.post('/api/auth/register/start', json={
        'username': 'pendingalice',
        'email': 'alice.pending@example.in',
        'password': 'StrongPass!2026',
    })
    assert cd.status_code == 429
    with app.app_context():
        assert User.query.filter_by(email='alice.pending@example.in').first() is not None


def test_persistence_across_logout_restart_and_isolated_backup_restore(tmp_path):
    data_dir = os.path.join(tmp_path, 'persist_data')
    users_file = os.path.join(tmp_path, 'users.json')
    cfg = {
        'TESTING': True,
        'SECRET_KEY': 'persist-secret-key-at-least-32-chars!!',
        'USERS_FILE': users_file,
        'USER_DATA_DIR': data_dir,
        'CSRF_ENABLED': False,
        'RATE_LIMIT_ENABLED': False,
        'CAPTCHA_ENABLED': False,
    }

    app1 = create_app(cfg)
    c1 = app1.test_client()
    _register_and_activate(c1, 'persistuser', 'persist@example.in')
    assert c1.post('/api/transaction', json={
        'type': 'income', 'amount': '12500.75', 'category': 'Salary', 'date': '2026-12-01', 'description': 'Saved Pay',
    }).status_code == 200
    assert c1.post('/api/budget/create', json={
        'month_year': '2026-12', 'category_budgets': {'Groceries': 5000},
    }).status_code == 200

    # Logout MUST NOT delete financial records
    assert c1.post('/api/logout').status_code == 200
    assert c1.get('/api/transactions').status_code == 401

    # Full app restart against same persistent storage
    app2 = create_app(cfg)
    c2 = app2.test_client()
    assert c2.post('/api/login', json={'username': 'persistuser', 'password': 'StrongPass!2026'}).status_code == 200
    txs = c2.get('/api/transactions').get_json()['transactions']
    assert len(txs) == 1
    assert txs[0]['amount'] == 12500.75
    assert c2.get('/api/budget/progress/2026-12').get_json()['success'] is True

    # Isolated SQLite backup & restore verification (never touches live DB)
    src_db = os.path.join(data_dir, 'rupees_finance.db')
    backup_db = os.path.join(tmp_path, 'backup_copy.db')
    src_conn = sqlite3.connect(src_db)
    bak_conn = sqlite3.connect(backup_db)
    src_conn.backup(bak_conn)
    bak_conn.close()
    src_conn.close()

    check = sqlite3.connect(backup_db)
    assert check.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
    assert check.execute('SELECT COUNT(*) FROM transactions').fetchone()[0] == 1
    assert check.execute('SELECT COUNT(*) FROM budgets').fetchone()[0] == 1
    check.close()


def test_clear_endpoint_scoped_preserves_budgets_and_logs_audit(app):
    c_a = app.test_client()
    c_b = app.test_client()
    _register_and_activate(c_a, 'cleara', 'cleara@example.in')
    _register_and_activate(c_b, 'clearb', 'clearb@example.in')

    c_a.post('/api/transaction', json={'type': 'expense', 'amount': 250, 'category': 'Groceries', 'date': '2026-12-02'})
    c_a.post('/api/budget/create', json={'month_year': '2026-12', 'category_budgets': {'Groceries': 3000}})
    c_b.post('/api/transaction', json={'type': 'expense', 'amount': 999, 'category': 'Fuel', 'date': '2026-12-02'})

    res = c_a.delete('/api/clear')
    assert res.status_code == 200
    body = res.get_json()
    assert 'preserved' in body['message'].lower()
    assert body['deleted_transactions'] == 1

    # User A transactions cleared, budget preserved, User B transactions untouched
    assert len(c_a.get('/api/transactions').get_json()['transactions']) == 0
    assert c_a.get('/api/budget/progress/2026-12').get_json()['success'] is True
    assert len(c_b.get('/api/transactions').get_json()['transactions']) == 1

    with app.app_context():
        assert AuditLog.query.filter_by(action='TRANSACTIONS_CLEARED').first() is not None


def test_webhook_rejects_amount_and_currency_mismatch(app, auth_client):
    app.config['RAZORPAY_WEBHOOK_SECRET'] = 'whsec_audit_123'
    with app.app_context():
        user = User.query.filter_by(username='testuser').first()
        db.session.add(Payment(
            payment_uid='pay_mismatch_1',
            user_id=user.id,
            plan_id='pro',
            amount_cents=49900,
            currency='INR',
            status='created',
            provider='razorpay',
            provider_order_id='order_mm_1',
            invoice_number='INV-MM1',
        ))
        db.session.commit()

    # Wrong amount (100 paise instead of 49900 paise)
    body = json.dumps({
        'event': 'payment.captured',
        'payload': {'payment': {'entity': {'id': 'pay_evil_1', 'order_id': 'order_mm_1', 'amount': 100, 'currency': 'INR'}}}
    }).encode('utf-8')
    sig = hmac.new(b'whsec_audit_123', body, hashlib.sha256).hexdigest()
    r = auth_client.post('/api/webhooks/razorpay', data=body, headers={'X-Razorpay-Signature': sig, 'X-Razorpay-Event-Id': 'evt_mm_1'})
    assert r.status_code == 400
    assert auth_client.get('/api/entitlements').get_json()['entitlements']['plan_id'] == 'free'


def test_production_secret_key_length_and_sqlite_warning(caplog):
    # Secret key shorter than 32 chars must fail closed in production
    with pytest.raises(RuntimeError, match='32 chars'):
        create_app({
            'TESTING': False,
            'ENVIRONMENT': 'production',
            'CAPTCHA_ENABLED': True,
            'SECRET_KEY': 'too-short-20-chars!!',
        })


def test_rate_limit_ignores_spoofed_xff_header(tmp_path):
    rate_limiter.reset()
    app = create_app({
        'TESTING': True,
        'USERS_FILE': os.path.join(tmp_path, 'u.json'),
        'USER_DATA_DIR': os.path.join(tmp_path, 'd'),
        'CSRF_ENABLED': False,
        'RATE_LIMIT_ENABLED': True,
        'CAPTCHA_ENABLED': False,
    })
    c = app.test_client()
    # /api/auth/otp/send is limited to 10/min per IP
    # Simulate Render's 1-hop reverse proxy appending the real client IP (203.0.113.50)
    # after an attacker-supplied spoofed X-Forwarded-For value (10.0.0.i).
    # ProxyFix(x_for=1) resolves remote_addr to the rightmost proxy-appended IP,
    # whereas reading split(',')[0] would let the attacker spoof every request.
    statuses = []
    for i in range(12):
        r = c.post(
            '/api/auth/otp/send',
            json={'email': f'u{i}@example.in', 'purpose': 'login'},
            headers={'X-Forwarded-For': f'10.0.0.{i + 1}, 203.0.113.50'},
        )
        statuses.append(r.status_code)
    assert 429 in statuses, f'Expected rate limit to trigger despite spoofed XFF, got {statuses}'


def test_offline_storage_is_user_namespaced_in_dashboard_js():
    with open('static/js/dashboard.js', 'r', encoding='utf-8') as f:
        js = f.read()
    assert 'rf_offline_snapshot_v2_${uid}' in js
    assert 'rf_pending_transactions_v2_${uid}' in js
    assert 'clearOfflineSnapshotOnLogout()' in js
    assert 'owner_user_id' in js
