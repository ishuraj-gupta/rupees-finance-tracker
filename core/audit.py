"""Structured security and administrative audit logging"""
import json
from flask import has_request_context, request
from db.database import db
from db.models import AuditLog

FORBIDDEN_LOG_KEYS = {'password', 'password_hash', 'pin', 'upi_pin', 'cvv', 'otp', 'secret', 'token', 'api_key'}


def _redact(details: dict) -> dict:
    cleaned = {}
    for k, v in (details or {}).items():
        if str(k).lower() in FORBIDDEN_LOG_KEYS:
            cleaned[k] = '[REDACTED]'
        elif isinstance(v, dict):
            cleaned[k] = _redact(v)
        else:
            cleaned[k] = v
    return cleaned


def log_audit(action: str, user_id: int | None = None, actor_email: str | None = None,
              resource_type: str = '', resource_id: str = '', details: dict | None = None):
    """Persist an audit log entry safely without logging sensitive secrets."""
    ip = None
    if has_request_context():
        # Trust ProxyFix-resolved remote_addr to prevent X-Forwarded-For log spoofing
        ip = (request.remote_addr or '')[:64]

    entry = AuditLog(
        user_id=user_id,
        actor_email=actor_email,
        action=action,
        resource_type=resource_type,
        resource_id=str(resource_id or ''),
        details_json=json.dumps(_redact(details or {}), default=str),
        ip_address=ip,
    )
    db.session.add(entry)
    db.session.commit()
    return entry
