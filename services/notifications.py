"""Pluggable Email & SMS OTP Notification Backends with Target Masking."""
from abc import ABC, abstractmethod
import os
import re

import httpx
from flask import current_app, has_app_context

from services.email_service import is_email_delivery_configured, send_otp_email

E164_PHONE_PATTERN = re.compile(r'^\+[1-9]\d{7,14}$')


class DeliveryError(RuntimeError):
    """Raised when OTP delivery fails or provider is unconfigured (fail closed -> 503)."""


def mask_email(email: str) -> str:
    """Mask email address cleanly (e.g. a***@example.com)."""
    raw = (email or '').strip()
    if '@' not in raw:
        return '***'
    local, domain = raw.split('@', 1)
    if len(local) <= 1:
        masked_local = '*'
    else:
        masked_local = local[0] + '***'
    return f'{masked_local}@{domain}'


def mask_phone(phone: str) -> str:
    """Mask E.164 phone number cleanly (e.g. +91******1234)."""
    raw = (phone or '').strip()
    if len(raw) <= 4:
        return '****'
    prefix = raw[:3] if raw.startswith('+') and len(raw) >= 7 else raw[:2]
    suffix = raw[-4:]
    stars = '*' * max(4, len(raw) - len(prefix) - len(suffix))
    return f'{prefix}{stars}{suffix}'


def normalize_e164_phone(phone: str) -> str:
    """Normalize whitespace/dashes from an E.164 phone number."""
    cleaned = re.sub(r'[\s\-().]', '', (phone or '').strip())
    return cleaned


def _cfg(key: str, default: str = '') -> str:
    if has_app_context():
        val = current_app.config.get(key)
        if val is not None and str(val).strip() != '':
            return str(val).strip()
    return os.getenv(key, default).strip()


def active_sms_provider() -> str:
    prov = _cfg('SMS_PROVIDER', 'disabled').lower()
    if prov == 'disabled':
        return 'disabled'
    if prov == 'msg91' and _cfg('MSG91_AUTH_KEY'):
        return 'msg91'
    if prov == 'twilio' and _cfg('TWILIO_ACCOUNT_SID') and _cfg('TWILIO_AUTH_TOKEN') and _cfg('TWILIO_FROM_NUMBER'):
        return 'twilio'
    return 'disabled'


def is_sms_delivery_configured() -> bool:
    return active_sms_provider() != 'disabled'


class NotificationBackend(ABC):
    """Abstract interface for Email and SMS OTP delivery."""

    @abstractmethod
    def send_email_otp(self, to_email: str, otp: str, purpose_label: str, expires_minutes: int) -> None:
        raise NotImplementedError

    @abstractmethod
    def send_sms_otp(self, to_phone_e164: str, otp: str, purpose_label: str, expires_minutes: int) -> None:
        raise NotImplementedError


class EnvNotificationBackend(NotificationBackend):
    """Environment-configured transactional Email (SendGrid/Resend/SES/SMTP) & SMS (MSG91/Twilio) backend."""

    def send_email_otp(self, to_email: str, otp: str, purpose_label: str, expires_minutes: int) -> None:
        import services.auth_service as _auth_mod
        if not _auth_mod.is_email_delivery_configured():
            raise DeliveryError('Email delivery credentials are not configured on the server.')
        sent, err = _auth_mod.send_otp_email(to_email, otp, purpose_label)
        if not sent:
            raise DeliveryError(err or 'Failed to deliver verification email.')

    def send_sms_otp(self, to_phone_e164: str, otp: str, purpose_label: str, expires_minutes: int) -> None:
        prov = active_sms_provider()
        if prov == 'disabled':
            raise DeliveryError('SMS delivery credentials are not configured on the server.')

        body_text = (
            f"Your Rupees Finance {purpose_label} code is {otp}. "
            f"Valid for {expires_minutes} minutes. Never share this code."
        )
        try:
            if prov == 'msg91':
                resp = httpx.post(
                    'https://control.msg91.com/api/v5/otp',
                    headers={'authkey': _cfg('MSG91_AUTH_KEY'), 'Content-Type': 'application/json'},
                    json={
                        'template_id': _cfg('MSG91_TEMPLATE_ID'),
                        'mobile': to_phone_e164.lstrip('+'),
                        'otp': otp,
                    },
                    timeout=12.0,
                )
                if resp.status_code >= 400:
                    raise DeliveryError('MSG91 rejected SMS delivery.')
                return

            if prov == 'twilio':
                sid = _cfg('TWILIO_ACCOUNT_SID')
                token = _cfg('TWILIO_AUTH_TOKEN')
                from_num = _cfg('TWILIO_FROM_NUMBER')
                resp = httpx.post(
                    f'https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json',
                    auth=(sid, token),
                    data={'To': to_phone_e164, 'From': from_num, 'Body': body_text},
                    timeout=12.0,
                )
                if resp.status_code >= 400:
                    raise DeliveryError('Twilio rejected SMS delivery.')
                return
        except DeliveryError:
            raise
        except Exception as exc:
            raise DeliveryError('Unable to reach SMS delivery provider.') from exc


class InMemoryNotificationBackend(NotificationBackend):
    """In-memory test double for deterministic pytest runs (never sends external messages)."""

    def __init__(self, fail_email: bool = False, fail_sms: bool = False):
        self.email_messages: list[dict] = []
        self.sms_messages: list[dict] = []
        self.fail_email = fail_email
        self.fail_sms = fail_sms

    def send_email_otp(self, to_email: str, otp: str, purpose_label: str, expires_minutes: int) -> None:
        if self.fail_email:
            raise DeliveryError('Simulated email delivery failure.')
        self.email_messages.append({
            'to': to_email,
            'otp': otp,
            'purpose_label': purpose_label,
            'expires_minutes': expires_minutes,
        })

    def send_sms_otp(self, to_phone_e164: str, otp: str, purpose_label: str, expires_minutes: int) -> None:
        if self.fail_sms:
            raise DeliveryError('Simulated SMS delivery failure.')
        self.sms_messages.append({
            'to': to_phone_e164,
            'otp': otp,
            'purpose_label': purpose_label,
            'expires_minutes': expires_minutes,
        })


_custom_notifier: NotificationBackend | None = None
_default_notifier = EnvNotificationBackend()


def set_notification_backend(backend: NotificationBackend | None) -> None:
    """Install a test or custom NotificationBackend (pass None to restore default EnvNotificationBackend)."""
    global _custom_notifier
    _custom_notifier = backend


def get_notification_backend() -> NotificationBackend:
    return _custom_notifier if _custom_notifier is not None else _default_notifier
