"""Structured security and administrative audit logging"""
import json
from flask import g, has_request_context, request
from db.database import db
from db.models import AuditLog

FORBIDDEN_LOG_KEYS = {
    'password', 'password_hash', 'new_password', 'current_password',
    'pin', 'upi_pin', 'cvv', 'otp', 'otp_code', 'secret', 'token',
    'access_token', 'refresh_token', 'api_key', 'signature', 'webhook_signature',
    'totp_secret', 'totp_secret_enc', 'authorization', 'cookie',
}


def _redact(details):
    if not isinstance(details, dict):
        return details
    cleaned = {}
    for k, v in details.items():
        if str(k).lower() in FORBIDDEN_LOG_KEYS:
            cleaned[k] = '[REDACTED]'
        elif isinstance(v, dict):
            cleaned[k] = _redact(v)
        elif isinstance(v, list):
            cleaned[k] = [_redact(x) if isinstance(x, dict) else x for x in v]
        else:
            cleaned[k] = v
    return cleaned


def log_audit(
    action: str,
    user_id: int | None = None,
    actor_email: str | None = None,
    resource_type: str = '',
    resource_id: str = '',
    details: dict | None = None,
    reason: str = '',
    previous_value=None,
    new_value=None,
    status: str = 'success',
    commit: bool = True,
):
    """Persist an immutable, redacted audit log entry with request correlation ID."""
    ip = None
    req_id = None
    if has_request_context():
        # Trust ProxyFix-resolved remote_addr to prevent X-Forwarded-For log spoofing
        ip = (request.remote_addr or '')[:64]
        req_id = getattr(g, 'request_id', None)

    entry = AuditLog(
        user_id=user_id,
        actor_email=actor_email,
        action=str(action)[:64],
        resource_type=str(resource_type or '')[:64],
        resource_id=str(resource_id or '')[:64],
        details_json=json.dumps(_redact(details or {}), default=str),
        ip_address=ip,
        request_id=(str(req_id)[:64] if req_id else None),
        reason=(str(reason)[:255] if reason else None),
        previous_value_json=(json.dumps(_redact(previous_value), default=str) if previous_value is not None else None),
        new_value_json=(json.dumps(_redact(new_value), default=str) if new_value is not None else None),
        status=str(status or 'success')[:32],
    )
    db.session.add(entry)
    if commit:
        db.session.commit()
    return entry
