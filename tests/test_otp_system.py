"""Comprehensive security & regression tests for the Zero-Trust Email & SMS OTP System."""
import hashlib
import hmac
import os
from datetime import datetime, timedelta, timezone

import pytest

from core.security import rate_limiter, verify_password
from db.database import db
from db.models import AuditLog, OTPChallenge, User, UserSession
from finance_app import create_app
from services.notifications import InMemoryNotificationBackend, mask_email, mask_phone, set_notification_backend
from services.otp_service import hash_otp


@pytest.fixture
def otp_app(tmp_path):
    rate_limiter.reset()
    notifier = InMemoryNotificationBackend()
    set_notification_backend(notifier)
    app = create_app({
        'TESTING': True,
        'SECRET_KEY': 'otp-system-zero-trust-secret-key-2026',
        'USERS_FILE': os.path.join(tmp_path, 'u.json'),
        'USER_DATA_DIR': os.path.join(tmp_path, 'd'),
        'CSRF_ENABLED': False,
        'RATE_LIMIT_ENABLED': False,
        'CAPTCHA_ENABLED': False,
        'RESEND_API_KEY': 're_test_key_123',
        'SMS_PROVIDER': 'disabled',
    })
    app.test_notifier = notifier
    yield app
    set_notification_backend(None)


def test_masking_and_hashed_storage_never_exposes_plaintext_otp(otp_app):
    assert mask_email('alice@example.com') == 'a***@example.com'
    assert mask_phone('+919876543210') == '+91******3210'

    c = otp_app.test_client()
    r = c.post('/api/auth/register/start', json={
        'username': 'otpsecure',
        'email': 'otpsecure@example.in',
        'password': 'StrongPass!2026',
    })
    assert r.status_code == 200
    body = r.get_json()
    assert body['masked_target'] == 'o***@example.in'
    assert body['expires_in'] == 600
    assert body['resend_cooldown'] == 60
    assert len(otp_app.test_notifier.email_messages) == 1
    sent_otp = otp_app.test_notifier.email_messages[0]['otp']
    assert sent_otp.isdigit() and len(sent_otp) == 6
    assert sent_otp not in r.get_data(as_text=True)

    with otp_app.app_context():
        ch = OTPChallenge.query.filter_by(id=body['challenge_id']).first()
        assert ch is not None
        assert ch.otp_hash != sent_otp
        assert ch.otp_hash == hash_otp(sent_otp, ch.otp_salt)
        assert sent_otp not in (AuditLog.query.filter_by(action='otp_issued').first().details_json or '')


def test_1_unverified_account_cannot_login_before_otp_verification(otp_app):
    c = otp_app.test_client()
    r = c.post('/api/auth/register/start', json={
        'username': 'pendinguser',
        'email': 'pendinguser@example.in',
        'password': 'StrongPass!2026',
    })
    assert r.status_code == 200

    # Must be blocked from password login & 2FA login before OTP verification
    assert c.post('/api/login', json={'username': 'pendinguser@example.in', 'password': 'StrongPass!2026'}).status_code == 400
    l2 = c.post('/api/auth/login/email', json={'email': 'pendinguser@example.in', 'password': 'StrongPass!2026'})
    assert l2.status_code == 403
    assert l2.get_json()['code'] == 'PENDING_VERIFICATION'


def test_2_wrong_otp_increments_attempts_and_locks_at_5(otp_app):
    c = otp_app.test_client()
    r = c.post('/api/auth/register/start', json={
        'username': 'lock5user',
        'email': 'lock5user@example.in',
        'password': 'StrongPass!2026',
    }).get_json()

    for i in range(1, 5):
        bad = c.post('/api/auth/register/verify-email', json={
            'challenge_id': r['challenge_id'],
            'flow_token': r['flow_token'],
            'otp': '000000',
        })
        assert bad.status_code == 400
        assert bad.get_json()['remaining_attempts'] == 5 - i

    fifth = c.post('/api/auth/register/verify-email', json={
        'challenge_id': r['challenge_id'],
        'flow_token': r['flow_token'],
        'otp': '000000',
    })
    assert fifth.status_code == 429
    assert fifth.get_json()['code'] == 'OTP_MAX_ATTEMPTS'

    # Even the real OTP is now rejected because the challenge was locked/invalidated
    real_otp = otp_app.test_notifier.email_messages[-1]['otp']
    after_lock = c.post('/api/auth/register/verify-email', json={
        'challenge_id': r['challenge_id'],
        'flow_token': r['flow_token'],
        'otp': real_otp,
    })
    assert after_lock.status_code == 400


def test_3_expired_otp_is_rejected(otp_app):
    c = otp_app.test_client()
    r = c.post('/api/auth/register/start', json={
        'username': 'expuser',
        'email': 'expuser@example.in',
        'password': 'StrongPass!2026',
    }).get_json()
    real_otp = otp_app.test_notifier.email_messages[-1]['otp']

    with otp_app.app_context():
        ch = OTPChallenge.query.filter_by(id=r['challenge_id']).first()
        ch.expires_at = datetime.now(timezone.utc) - timedelta(seconds=10)
        db.session.commit()

    res = c.post('/api/auth/register/verify-email', json={
        'challenge_id': r['challenge_id'],
        'flow_token': r['flow_token'],
        'otp': real_otp,
    })
    assert res.status_code == 400
    assert res.get_json()['code'] == 'OTP_EXPIRED'


def test_4_and_5_replay_and_resend_cooldown_and_invalidation(otp_app):
    c = otp_app.test_client()
    r1 = c.post('/api/auth/register/start', json={
        'username': 'resenduser',
        'email': 'resenduser@example.in',
        'password': 'StrongPass!2026',
    }).get_json()
    otp1 = otp_app.test_notifier.email_messages[-1]['otp']

    # Immediate resend within 60s -> HTTP 429
    cd = c.post('/api/auth/otp/resend', json={'flow_token': r1['flow_token']})
    assert cd.status_code == 429
    assert cd.get_json()['code'] == 'OTP_COOLDOWN'

    # Advance resend_available_at into the past -> resend succeeds & invalidates otp1
    with otp_app.app_context():
        ch = OTPChallenge.query.filter_by(id=r1['challenge_id']).first()
        ch.resend_available_at = datetime.now(timezone.utc) - timedelta(seconds=5)
        db.session.commit()

    r2 = c.post('/api/auth/otp/resend', json={'flow_token': r1['flow_token']})
    assert r2.status_code == 200
    d2 = r2.get_json()
    otp2 = otp_app.test_notifier.email_messages[-1]['otp']

    # Old challenge/OTP is invalidated
    old_try = c.post('/api/auth/register/verify-email', json={
        'challenge_id': r1['challenge_id'],
        'flow_token': r1['flow_token'],
        'otp': otp1,
    })
    assert old_try.status_code == 400
    assert old_try.get_json()['code'] == 'OTP_INVALIDATED'

    # New OTP activates account
    ok = c.post('/api/auth/register/verify-email', json={
        'challenge_id': d2['challenge_id'],
        'flow_token': d2['flow_token'],
        'otp': otp2,
    })
    assert ok.status_code == 200
    assert ok.get_json()['authenticated'] is True

    # Replaying consumed OTP fails
    replay = c.post('/api/auth/register/verify-email', json={
        'challenge_id': d2['challenge_id'],
        'flow_token': d2['flow_token'],
        'otp': otp2,
    })
    assert replay.status_code == 400
    assert replay.get_json()['code'] == 'OTP_ALREADY_USED'


def test_6_failed_email_delivery_fails_closed_during_registration(otp_app):
    set_notification_backend(InMemoryNotificationBackend(fail_email=True))
    c = otp_app.test_client()
    res = c.post('/api/auth/register/start', json={
        'username': 'faildelivery',
        'email': 'faildelivery@example.in',
        'password': 'StrongPass!2026',
    })
    assert res.status_code == 503
    assert res.get_json()['code'] == 'OTP_DELIVERY_FAILED'

    with otp_app.app_context():
        assert User.query.filter_by(email='faildelivery@example.in').first() is None


def test_7_password_recovery_anti_enumeration_and_session_revocation(otp_app):
    c = otp_app.test_client()
    r = c.post('/api/auth/register/start', json={
        'username': 'recuser',
        'email': 'recuser@example.in',
        'password': 'StrongPass!2026',
    }).get_json()
    otp1 = otp_app.test_notifier.email_messages[-1]['otp']
    assert c.post('/api/auth/register/verify-email', json={
        'challenge_id': r['challenge_id'],
        'flow_token': r['flow_token'],
        'otp': otp1,
    }).status_code == 200

    # Login 2FA flow also works
    l2 = c.post('/api/auth/login/email', json={'email': 'recuser@example.in', 'password': 'StrongPass!2026'})
    assert l2.status_code == 200
    l2_data = l2.get_json()
    assert l2_data['status'] == 'login_otp_required'
    otp_2fa = otp_app.test_notifier.email_messages[-1]['otp']
    assert c.post('/api/auth/login/verify-otp', json={
        'challenge_id': l2_data['challenge_id'],
        'flow_token': l2_data['flow_token'],
        'otp': otp_2fa,
    }).status_code == 200

    with otp_app.app_context():
        u = User.query.filter_by(email='recuser@example.in').first()
        old_sv = u.session_version
        assert UserSession.query.filter_by(user_id=u.id, revoked_at=None).count() >= 1

    # Recovery request returns identical shape for non-existent vs existing email
    miss = c.post('/api/auth/recovery/request', json={'email': 'nonexistent@example.in'})
    hit = c.post('/api/auth/recovery/request', json={'email': 'recuser@example.in'})
    assert miss.status_code == 200 and hit.status_code == 200
    j_miss, j_hit = miss.get_json(), hit.get_json()
    assert set(j_miss.keys()) == set(j_hit.keys())
    assert j_miss['message'] == j_hit['message']
    assert j_miss['expires_in'] == j_hit['expires_in'] == 600

    rec_otp = otp_app.test_notifier.email_messages[-1]['otp']
    reset = c.post('/api/auth/recovery/reset-password', json={
        'challenge_id': j_hit['challenge_id'],
        'flow_token': j_hit['flow_token'],
        'otp': rec_otp,
        'new_password': 'BrandNew#Recovery2026',
    })
    assert reset.status_code == 200

    with otp_app.app_context():
        u = User.query.filter_by(email='recuser@example.in').first()
        assert u.session_version == old_sv + 1
        assert verify_password(u.password_hash, 'BrandNew#Recovery2026')
        assert UserSession.query.filter_by(user_id=u.id, revoked_at=None).count() == 0


def test_sms_2fa_and_verified_phone_change_with_recent_auth(otp_app):
    otp_app.config['SMS_PROVIDER'] = 'twilio'
    otp_app.config['TWILIO_ACCOUNT_SID'] = 'AC_test'
    otp_app.config['TWILIO_AUTH_TOKEN'] = 'tok_test'
    otp_app.config['TWILIO_FROM_NUMBER'] = '+15550001111'

    c = otp_app.test_client()
    r = c.post('/api/auth/register/start', json={
        'username': 'smsuser',
        'email': 'smsuser@example.in',
        'password': 'StrongPass!2026',
    }).get_json()
    otp_email = otp_app.test_notifier.email_messages[-1]['otp']
    assert c.post('/api/auth/register/verify-email', json={
        'challenge_id': r['challenge_id'], 'flow_token': r['flow_token'], 'otp': otp_email,
    }).status_code == 200

    # Authenticated user requests verified phone change (recent auth valid right after registration)
    req_phone = c.post('/api/users/me/contact/phone/request', json={'new_phone': '+919876543210'})
    assert req_phone.status_code == 200
    pd = req_phone.get_json()
    assert pd['masked_target'] == '+91******3210'
    sms_otp = otp_app.test_notifier.sms_messages[-1]['otp']

    ver_phone = c.post('/api/users/me/contact/phone/verify', json={
        'challenge_id': pd['challenge_id'], 'flow_token': pd['flow_token'], 'otp': sms_otp,
    })
    assert ver_phone.status_code == 200

    # Phone 2FA login works
    lp = c.post('/api/auth/login/phone', json={'phone_number': '+919876543210', 'password': 'StrongPass!2026'})
    assert lp.status_code == 200
    lpd = lp.get_json()
    assert lpd['status'] == 'login_otp_required'
    sms_login_otp = otp_app.test_notifier.sms_messages[-1]['otp']
    assert c.post('/api/auth/login/verify-otp', json={
        'challenge_id': lpd['challenge_id'], 'flow_token': lpd['flow_token'], 'otp': sms_login_otp,
    }).status_code == 200
