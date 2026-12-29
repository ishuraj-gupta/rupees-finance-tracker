"""Zero-trust OTP Challenge Service (HMAC-SHA256 + Signed Flow Token + Anti-Enumeration)."""
import hashlib
import hmac
import json
import secrets
import uuid
from datetime import datetime, timedelta, timezone

import jwt
from flask import current_app, has_app_context, request

from core.audit import log_audit
from db.database import db
from db.models import OTPChallenge
from services.notifications import (
    DeliveryError,
    get_notification_backend,
    mask_email,
    mask_phone,
)

OTP_PURPOSES = {
    'register_email',
    'register_phone',
    'login_email',
    'login_phone',
    'recovery',
    'change_email',
    'change_phone',
}

PURPOSE_LABELS = {
    'register_email': 'account registration',
    'register_phone': 'phone verification',
    'login_email': 'login verification',
    'login_phone': 'login verification',
    'recovery': 'password recovery',
    'change_email': 'email change',
    'change_phone': 'phone change',
}


class OTPError(Exception):
    """Structured OTP error mapped cleanly to HTTP responses."""

    def __init__(self, message: str, status_code: int = 400, code: str = 'OTP_INVALID', extra: dict | None = None):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code
        self.extra = extra or {}


def _utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def _secret_key() -> str:
    if has_app_context():
        return str(current_app.config.get('SECRET_KEY') or 'rupees-otp-dev-secret')
    return 'rupees-otp-dev-secret'


def _otp_expiry_seconds() -> int:
    if has_app_context():
        return max(60, int(current_app.config.get('OTP_EXPIRY_SECONDS', 600)))
    return 600


def _otp_cooldown_seconds() -> int:
    if has_app_context():
        return max(1, int(current_app.config.get('OTP_RESEND_COOLDOWN_SECONDS', 60)))
    return 60


def _otp_max_attempts() -> int:
    if has_app_context():
        return max(1, int(current_app.config.get('OTP_MAX_ATTEMPTS', 5)))
    return 5


def generate_numeric_otp() -> str:
    """Generate a cryptographically random 6-digit numeric OTP."""
    return f"{secrets.randbelow(1_000_000):06d}"


def hash_otp(otp: str, otp_salt: str) -> str:
    """Compute HMAC-SHA256(key=SECRET_KEY, msg=f'{otp_salt}:{otp}')."""
    msg = f"{otp_salt}:{otp}".encode('utf-8')
    return hmac.new(_secret_key().encode('utf-8'), msg, hashlib.sha256).hexdigest()


def hash_flow_token(flow_token: str) -> str:
    return hashlib.sha256((flow_token or '').encode('utf-8')).hexdigest()


def _request_ip_hash(req=None) -> str:
    r = req or (request if has_app_context() else None)
    ip = (getattr(r, 'remote_addr', '') or '').strip() if r else ''
    if not ip:
        return ''
    return hmac.new(_secret_key().encode('utf-8'), ip.encode('utf-8'), hashlib.sha256).hexdigest()


def issue_flow_token(purpose: str, subject: str, ttl_seconds: int | None = None, extra: dict | None = None) -> str:
    now = int(datetime.now(timezone.utc).timestamp())
    ttl = ttl_seconds or _otp_expiry_seconds()
    payload = {
        'purpose': purpose,
        'sub': str(subject),
        'jti': secrets.token_urlsafe(12),
        'iat': now,
        'exp': now + int(ttl),
    }
    if extra:
        payload.update(extra)
    return jwt.encode(payload, _secret_key(), algorithm='HS256')


def decode_flow_token(flow_token: str, expected_purpose: str | None = None) -> dict:
    if not flow_token or not isinstance(flow_token, str):
        raise OTPError('Missing or invalid verification flow token.', 400, 'FLOW_TOKEN_INVALID')
    try:
        claims = jwt.decode(
            flow_token,
            _secret_key(),
            algorithms=['HS256'],
            options={'require': ['purpose', 'sub', 'jti', 'exp']},
        )
    except jwt.ExpiredSignatureError as exc:
        raise OTPError('Verification session expired. Please restart.', 400, 'OTP_EXPIRED') from exc
    except jwt.InvalidTokenError as exc:
        raise OTPError('Invalid verification flow token.', 400, 'FLOW_TOKEN_INVALID') from exc

    if expected_purpose and claims.get('purpose') != expected_purpose:
        raise OTPError('Verification flow token purpose mismatch.', 400, 'FLOW_TOKEN_INVALID')
    return claims


def issue_otp_challenge(
    *,
    user_id: int | None,
    purpose: str,
    channel: str,
    target_value: str,
    flow_token: str | None = None,
    enforce_cooldown: bool = True,
    metadata: dict | None = None,
    notifier=None,
    req=None,
) -> dict:
    """Issue a new single-use salted HMAC OTP challenge bound to a signed flow_token."""
    if purpose not in OTP_PURPOSES:
        raise OTPError('Unsupported OTP purpose.', 400, 'INVALID_PURPOSE')
    if channel not in ('email', 'sms'):
        raise OTPError('Unsupported OTP channel.', 400, 'INVALID_CHANNEL')

    now = datetime.now(timezone.utc)
    expiry_sec = _otp_expiry_seconds()
    cooldown_sec = _otp_cooldown_seconds()
    max_attempts = _otp_max_attempts()

    if enforce_cooldown:
        q = OTPChallenge.query.filter_by(purpose=purpose, consumed_at=None, invalidated_at=None)
        if user_id is not None:
            q = q.filter(OTPChallenge.user_id == user_id)
        else:
            q = q.filter(OTPChallenge.target_value == target_value)
        latest = q.order_by(OTPChallenge.created_at.desc()).first()
        if latest and latest.resend_available_at:
            avail = _utc(latest.resend_available_at)
            if now < avail:
                retry_after = max(1, int((avail - now).total_seconds()))
                raise OTPError(
                    f'Please wait {retry_after}s before requesting another verification code.',
                    429,
                    'OTP_COOLDOWN',
                    {'retry_after': retry_after},
                )

    # Invalidate all prior unconsumed challenges for same (user_id, purpose) or target_value
    inv_q = OTPChallenge.query.filter_by(purpose=purpose, consumed_at=None, invalidated_at=None)
    if user_id is not None:
        inv_q = inv_q.filter(OTPChallenge.user_id == user_id)
    else:
        inv_q = inv_q.filter(OTPChallenge.target_value == target_value)
    inv_q.update({'invalidated_at': now}, synchronize_session=False)

    if not flow_token:
        subject = user_id if user_id is not None else target_value
        flow_token = issue_flow_token(
            purpose=purpose,
            subject=str(subject),
            ttl_seconds=expiry_sec,
            extra={'channel': channel, 'target': target_value},
        )

    otp = generate_numeric_otp()
    otp_salt = secrets.token_hex(16)
    challenge = OTPChallenge(
        id=str(uuid.uuid4()),
        user_id=user_id,
        flow_token_hash=hash_flow_token(flow_token),
        purpose=purpose,
        channel=channel,
        target_value=target_value,
        otp_hash=hash_otp(otp, otp_salt),
        otp_salt=otp_salt,
        attempts=0,
        max_attempts=max_attempts,
        resend_available_at=now + timedelta(seconds=cooldown_sec),
        expires_at=now + timedelta(seconds=expiry_sec),
        metadata_json=json.dumps(metadata or {}),
        ip_hash=_request_ip_hash(req),
    )
    db.session.add(challenge)
    db.session.commit()

    backend = notifier or get_notification_backend()
    purpose_label = PURPOSE_LABELS.get(purpose, 'verification')
    expires_minutes = max(1, expiry_sec // 60)
    try:
        if channel == 'email':
            backend.send_email_otp(target_value, otp, purpose_label, expires_minutes)
        else:
            backend.send_sms_otp(target_value, otp, purpose_label, expires_minutes)
    except DeliveryError as exc:
        # Fail closed: invalidate challenge so unverified codes are unusable
        challenge.invalidated_at = datetime.now(timezone.utc)
        db.session.commit()
        raise OTPError(str(exc), 503, 'OTP_DELIVERY_FAILED') from exc

    masked = mask_email(target_value) if channel == 'email' else mask_phone(target_value)
    log_audit(
        'otp_issued',
        user_id=user_id,
        actor_email=target_value if channel == 'email' else None,
        resource_type='otp_challenge',
        resource_id=challenge.id,
        details={'purpose': purpose, 'channel': channel, 'masked_target': masked},
    )
    return {
        'challenge_id': challenge.id,
        'flow_token': flow_token,
        'purpose': purpose,
        'channel': channel,
        'masked_target': masked,
        'expires_in': expiry_sec,
        'resend_cooldown': cooldown_sec,
    }


def verify_otp_challenge(db_session, *, challenge_id: str, flow_token: str, purpose: str, otp: str, req=None) -> OTPChallenge:
    """Verify OTP against bound flow_token, expiry, single-use, invalidation, and attempt cap."""
    claims = decode_flow_token(flow_token, expected_purpose=purpose)
    ft_hash = hash_flow_token(flow_token)

    challenge = db_session.query(OTPChallenge).filter_by(id=str(challenge_id or '')).first()
    if not challenge:
        raise OTPError('Invalid verification challenge.', 400, 'OTP_INVALID')
    if challenge.flow_token_hash != ft_hash or challenge.purpose != purpose:
        raise OTPError('Verification challenge does not match this session.', 400, 'FLOW_TOKEN_INVALID')
    if str(challenge.user_id if challenge.user_id is not None else challenge.target_value) != str(claims.get('sub')):
        raise OTPError('Verification subject mismatch.', 400, 'FLOW_TOKEN_INVALID')
    if challenge.consumed_at is not None:
        raise OTPError('This verification code has already been used.', 400, 'OTP_ALREADY_USED')
    if challenge.invalidated_at is not None:
        raise OTPError('This verification code is no longer valid. Use the latest code sent to you.', 400, 'OTP_INVALIDATED')

    now = datetime.now(timezone.utc)
    exp = _utc(challenge.expires_at)
    if exp <= now:
        challenge.invalidated_at = now
        db_session.commit()
        raise OTPError('Verification code has expired. Request a new code.', 400, 'OTP_EXPIRED')

    if int(challenge.attempts or 0) >= int(challenge.max_attempts or 5):
        challenge.invalidated_at = now
        db_session.commit()
        raise OTPError('Maximum verification attempts exceeded. Request a new code.', 429, 'OTP_MAX_ATTEMPTS')

    otp_clean = str(otp or '').strip()
    if not otp_clean.isdigit() or len(otp_clean) != 6:
        raise OTPError('Enter a valid 6-digit verification code.', 400, 'OTP_INVALID')

    challenge.attempts = int(challenge.attempts or 0) + 1
    expected_hash = hash_otp(otp_clean, challenge.otp_salt)
    if not hmac.compare_digest(challenge.otp_hash, expected_hash):
        remaining = max(0, int(challenge.max_attempts or 5) - challenge.attempts)
        if remaining == 0:
            challenge.invalidated_at = now
        db_session.commit()
        log_audit(
            'otp_verify_failed',
            user_id=challenge.user_id,
            resource_type='otp_challenge',
            resource_id=challenge.id,
            details={'purpose': purpose, 'remaining_attempts': remaining},
        )
        if remaining == 0:
            raise OTPError('Maximum verification attempts exceeded. Request a new code.', 429, 'OTP_MAX_ATTEMPTS', {'remaining_attempts': 0})
        raise OTPError(
            f'Incorrect verification code. {remaining} attempt(s) remaining.',
            400,
            'OTP_INVALID',
            {'remaining_attempts': remaining},
        )

    challenge.consumed_at = now
    db_session.commit()
    log_audit(
        'otp_verified',
        user_id=challenge.user_id,
        resource_type='otp_challenge',
        resource_id=challenge.id,
        details={'purpose': purpose, 'channel': challenge.channel},
    )
    return challenge


def create_dummy_otp_challenge(*, purpose: str, channel: str, target_value: str) -> dict:
    """Anti-enumeration synthetic response when recovery target does not exist."""
    expiry_sec = _otp_expiry_seconds()
    cooldown_sec = _otp_cooldown_seconds()
    dummy_id = str(uuid.uuid4())
    flow_token = issue_flow_token(purpose=purpose, subject=f'dummy:{dummy_id}', ttl_seconds=expiry_sec)
    masked = mask_email(target_value) if channel == 'email' else mask_phone(target_value)
    return {
        'challenge_id': dummy_id,
        'flow_token': flow_token,
        'purpose': purpose,
        'channel': channel,
        'masked_target': masked,
        'expires_in': expiry_sec,
        'resend_cooldown': cooldown_sec,
    }
