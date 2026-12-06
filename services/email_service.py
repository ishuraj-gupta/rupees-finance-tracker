"""Transactional email delivery service for OTP verification (SMTP & Resend API)."""
from email.message import EmailMessage
import os
import smtplib
import ssl

import httpx
from flask import current_app, has_app_context


def _cfg(key: str, default: str = '') -> str:
    if has_app_context():
        val = current_app.config.get(key)
        if val is not None and str(val).strip() != '':
            return str(val).strip()
    return os.getenv(key, default).strip()


def is_email_delivery_configured() -> bool:
    resend_key = _cfg('RESEND_API_KEY')
    smtp_ok = bool(_cfg('SMTP_HOST') and _cfg('SMTP_USER') and _cfg('SMTP_PASSWORD'))
    return bool(resend_key or smtp_ok)


def send_otp_email(recipient_email: str, code: str, purpose: str) -> tuple[bool, str]:
    """Deliver a 6-digit OTP email via configured provider. Returns (sent, error_message)."""
    action_label = 'create your account' if purpose == 'register' else 'sign in to your workspace'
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

    resend_key = _cfg('RESEND_API_KEY')
    from_addr = _cfg('SMTP_FROM') or _cfg('SMTP_USER') or 'Rupees Finance <onboarding@resend.dev>'

    if resend_key:
        try:
            resp = httpx.post(
                'https://api.resend.com/emails',
                headers={'Authorization': f'Bearer {resend_key}'},
                json={
                    'from': from_addr,
                    'to': [recipient_email],
                    'subject': subject,
                    'text': text_body,
                    'html': html_body,
                },
                timeout=12.0,
            )
            if resp.status_code < 400:
                return True, ''
            return False, 'Email provider rejected verification delivery.'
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
        return False, 'Unable to deliver verification email via SMTP.'
