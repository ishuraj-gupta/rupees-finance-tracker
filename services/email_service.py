"""Transactional email delivery service for OTP verification (SMTP & Resend API)."""
from email.message import EmailMessage
import os
import smtplib
import ssl

import httpx
from flask import current_app, has_app_context
from core.resilience import CircuitOpenError, get_breaker, resilient_call


def _cfg(key: str, default: str = '') -> str:
    if has_app_context():
        val = current_app.config.get(key)
        if val is not None and str(val).strip() != '':
            return str(val).strip()
    return os.getenv(key, default).strip()


def _active_provider() -> str:
    mode = _cfg('EMAIL_PROVIDER', 'auto').lower()
    if mode == 'disabled':
        return 'disabled'
    if mode in ('brevo', 'sendgrid', 'resend', 'smtp'):
        return mode
    if _cfg('BREVO_API_KEY'):
        return 'brevo'
    if _cfg('SENDGRID_API_KEY'):
        return 'sendgrid'
    if _cfg('RESEND_API_KEY'):
        return 'resend'
    if _cfg('SMTP_HOST') and _cfg('SMTP_USER') and _cfg('SMTP_PASSWORD'):
        return 'smtp'
    return 'disabled'


def is_email_delivery_configured() -> bool:
    prov = _active_provider()
    if prov == 'brevo':
        return bool(_cfg('BREVO_API_KEY'))
    if prov == 'sendgrid':
        return bool(_cfg('SENDGRID_API_KEY'))
    if prov == 'resend':
        return bool(_cfg('RESEND_API_KEY'))
    if prov == 'smtp':
        return bool(_cfg('SMTP_HOST') and _cfg('SMTP_USER') and _cfg('SMTP_PASSWORD'))
    return False


def _send_email(recipient_email: str, subject: str, text_body: str, html_body: str) -> tuple[bool, str]:
    """Send transactional email via configured provider (SendGrid, Resend, or SMTP)."""
    prov = _active_provider()
    from_addr = _cfg('EMAIL_FROM_ADDRESS') or _cfg('SMTP_FROM') or _cfg('SMTP_USER') or 'Rupees Finance <onboarding@resend.dev>'

    if prov == 'disabled':
        return False, 'Email delivery credentials are not configured on the server.'

    if prov == 'brevo':
        brevo_key = _cfg('BREVO_API_KEY')
        if not brevo_key:
            return False, 'Brevo API key is missing.'
        sender_email = _cfg('EMAIL_FROM_ADDRESS') or _cfg('SMTP_USER')
        if not sender_email:
            return False, 'EMAIL_FROM_ADDRESS is required for Brevo delivery.'
        sender_clean = sender_email.split('<')[-1].rstrip('>').strip() if '<' in sender_email else sender_email.strip()
        try:
            breaker = get_breaker('email_provider', failure_threshold=5, recovery_timeout=30.0)
            resp = resilient_call(
                breaker,
                lambda: httpx.post(
                    'https://api.brevo.com/v3/smtp/email',
                    headers={'api-key': brevo_key, 'Content-Type': 'application/json'},
                    json={
                        'sender': {'name': 'Rupees Finance', 'email': sender_clean},
                        'to': [{'email': recipient_email}],
                        'subject': subject,
                        'textContent': text_body,
                        'htmlContent': html_body,
                    },
                    timeout=12.0,
                ),
                idempotent=False,
            )
            if resp.status_code < 400:
                return True, ''
            if has_app_context():
                current_app.logger.warning('Brevo email rejected (%s): %s', resp.status_code, (resp.text or '')[:240])
            return False, 'Brevo rejected message delivery.'
        except CircuitOpenError:
            return False, 'Email service temporarily unavailable. Please retry shortly.'
        except Exception:
            return False, 'Unable to reach Brevo email service.'

    if prov == 'sendgrid':
        sg_key = _cfg('SENDGRID_API_KEY')
        if not sg_key:
            return False, 'SendGrid API key is missing.'
        try:
            breaker = get_breaker('email_provider', failure_threshold=5, recovery_timeout=30.0)
            resp = resilient_call(
                breaker,
                lambda: httpx.post(
                    'https://api.sendgrid.com/v3/mail/send',
                    headers={'Authorization': f'Bearer {sg_key}', 'Content-Type': 'application/json'},
                    json={
                        'personalizations': [{'to': [{'email': recipient_email}]}],
                        'from': {'email': from_addr.split('<')[-1].rstrip('>') if '<' in from_addr else from_addr},
                        'subject': subject,
                        'content': [
                            {'type': 'text/plain', 'value': text_body},
                            {'type': 'text/html', 'value': html_body},
                        ],
                    },
                    timeout=12.0,
                ),
                idempotent=False,
            )
            if resp.status_code < 400:
                return True, ''
            return False, 'SendGrid rejected message delivery.'
        except CircuitOpenError:
            return False, 'Email service temporarily unavailable. Please retry shortly.'
        except Exception:
            return False, 'Unable to reach SendGrid email service.'

    if prov == 'resend':
        resend_key = _cfg('RESEND_API_KEY')
        if not resend_key:
            return False, 'Resend API key is missing.'
        resend_from = _cfg('EMAIL_FROM_ADDRESS') or 'Rupees Finance <onboarding@resend.dev>'
        try:
            breaker = get_breaker('email_provider', failure_threshold=5, recovery_timeout=30.0)
            resp = resilient_call(
                breaker,
                lambda: httpx.post(
                    'https://api.resend.com/emails',
                    headers={'Authorization': f'Bearer {resend_key}'},
                    json={
                        'from': resend_from,
                        'to': [recipient_email],
                        'subject': subject,
                        'text': text_body,
                        'html': html_body,
                    },
                    timeout=12.0,
                ),
                idempotent=False,
            )
            if resp.status_code < 400:
                return True, ''
            if has_app_context():
                current_app.logger.warning('Resend email rejected (%s): %s', resp.status_code, (resp.text or '')[:240])
            return False, 'Email provider rejected message delivery.'
        except CircuitOpenError:
            return False, 'Email service temporarily unavailable. Please retry shortly.'
        except Exception:
            return False, 'Unable to reach email delivery service.'

    smtp_host = _cfg('SMTP_HOST')
    smtp_user = _cfg('SMTP_USER')
    smtp_password = _cfg('SMTP_PASSWORD')
    smtp_port = int(_cfg('SMTP_PORT', '587') or '587')
    if not (smtp_host and smtp_user and smtp_password):
        return False, 'Email delivery credentials are not configured on the server.'

    msg = EmailMessage()
    msg['Subject'] = subject
    msg['From'] = _cfg('SMTP_FROM') or smtp_user
    msg['To'] = recipient_email
    msg.set_content(text_body)
    msg.add_alternative(html_body, subtype='html')

    try:
        context = ssl.create_default_context()
        if smtp_port == 465:
            with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=15, context=context) as server:
                server.login(smtp_user, smtp_password)
                server.send_message(msg)
        else:
            with smtplib.SMTP(smtp_host, smtp_port, timeout=15) as server:
                server.ehlo()
                server.starttls(context=context)
                server.ehlo()
                server.login(smtp_user, smtp_password)
                server.send_message(msg)
        return True, ''
    except Exception:
        return False, 'Unable to deliver email via SMTP.'


def send_otp_email(recipient_email: str, code: str, purpose: str) -> tuple[bool, str]:
    """Deliver a 6-digit OTP email via configured provider. Returns (sent, error_message)."""
    purpose_labels = {
        'register': 'create your account',
        'login': 'sign in to your workspace',
        'recovery': 'reset your password',
        'email_change': 'confirm your new email address',
    }
    action_label = purpose_labels.get((purpose or '').lower(), 'verify your identity')
    subject = f"{code} is your Rupees Finance verification code"
    text_body = (
        f"Rupees Finance Security Verification\n\n"
        f"Use this 6-digit verification code to {action_label}:\n\n"
        f"  {code}\n\n"
        f"This code expires in 10 minutes and can only be used once.\n"
        f"If you did not request this code, ignore this email."
    )
    html_body = (
        '<div style="font-family:Inter,Arial,sans-serif;max-width:480px;margin:0 auto;padding:24px;'
        'background:#F8FAFC;border:1px solid #E2E8F0;border-radius:12px;color:#0F172A;">'
        '<div style="font-weight:700;font-size:16px;color:#000078;margin-bottom:12px;">Rupees Finance Tracker</div>'
        f'<p style="font-size:14px;color:#475569;margin:0 0 16px;">Use the verification code below to {action_label}:</p>'
        f'<div style="font-size:28px;font-weight:700;letter-spacing:6px;color:#000078;background:#FFFFFF;'
        f'border:1px solid #CBD5E1;border-radius:10px;padding:14px 18px;text-align:center;margin-bottom:16px;">{code}</div>'
        '<p style="font-size:12px;color:#64748B;margin:0;">Expires in 10 minutes. Never share this code with anyone.</p>'
        '</div>'
    )
    return _send_email(recipient_email, subject, text_body, html_body)


def send_password_reset_email(recipient_email: str, reset_token: str) -> tuple[bool, str]:
    """Deliver a password reset token email when SMTP or Resend is configured."""
    subject = "Reset your Rupees Finance password"
    text_body = (
        "Rupees Finance Password Reset\n\n"
        "Use the single-use reset token below inside the Reset tab on Rupees Finance Tracker:\n\n"
        f"  {reset_token}\n\n"
        "This token expires in 15 minutes. If you did not request a reset, ignore this email."
    )
    html_body = (
        '<div style="font-family:Inter,Arial,sans-serif;max-width:480px;margin:0 auto;padding:24px;'
        'background:#F8FAFC;border:1px solid #E2E8F0;border-radius:12px;color:#0F172A;">'
        '<div style="font-weight:700;font-size:16px;color:#000078;margin-bottom:12px;">Rupees Finance Tracker</div>'
        '<p style="font-size:14px;color:#475569;margin:0 0 14px;">Paste this single-use reset token into the Reset form:</p>'
        f'<div style="font-size:14px;font-weight:700;word-break:break-all;color:#000078;background:#FFFFFF;'
        f'border:1px solid #CBD5E1;border-radius:10px;padding:12px 14px;margin-bottom:14px;">{reset_token}</div>'
        '<p style="font-size:12px;color:#64748B;margin:0;">Expires in 15 minutes. Never share this token with anyone.</p>'
        '</div>'
    )
    return _send_email(recipient_email, subject, text_body, html_body)
