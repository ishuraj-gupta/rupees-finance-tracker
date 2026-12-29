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


def _iou_email_shell(title: str, body_html: str, opt_out_url: str = '') -> str:
    import html as _html
    opt_html = (
        f'<p style="font-size:11px;color:#94A3B8;margin:12px 0 0;">'
        f'<a href="{_html.escape(opt_out_url)}" style="color:#64748B;">Stop receiving these emails</a></p>'
        if opt_out_url else ''
    )
    return (
        '<div style="font-family:Inter,Arial,sans-serif;max-width:520px;margin:0 auto;padding:24px;'
        'background:#F8FAFC;border:1px solid #E2E8F0;border-radius:12px;color:#0F172A;">'
        f'<div style="font-weight:700;font-size:16px;color:#000078;margin-bottom:12px;">{_html.escape(title)}</div>'
        f'{body_html}'
        '<p style="font-size:11px;color:#64748B;margin:16px 0 0;border-top:1px solid #E2E8F0;padding-top:10px;">'
        'This acknowledgement records your response for personal financial tracking and is not a legally binding contract or payment guarantee.</p>'
        f'{opt_html}</div>'
    )


def send_iou_verification_email(
    recipient_email: str,
    recipient_name: str,
    actor_name: str,
    amount_str: str,
    tx_date: str,
    direction: str,
    verify_url: str,
    opt_out_url: str = '',
) -> tuple[bool, str]:
    import html as _html
    subject = "Please Verify a Money Transaction — Rupees Finance Tracker"
    if direction == 'borrowed':
        action_line = f"{actor_name} has recorded that they received ₹{amount_str} from you. Please confirm whether this transaction is accurate."
        tx_label = "Money Lent by You"
        yes_label = "YES, TRANSACTION IS ACCURATE"
        no_label = "NO, I DO NOT RECOGNIZE THIS"
    else:
        action_line = f"{actor_name} has recorded a money transaction involving you. Please confirm whether you actually received this money."
        tx_label = "Money Received"
        yes_label = "YES, I RECEIVED THIS MONEY"
        no_label = "NO, I DID NOT RECEIVE THIS MONEY"

    text_body = (
        f"Hello {recipient_name},\n\n"
        f"{action_line}\n\n"
        f"Transaction Details:\n"
        f"Person: {actor_name}\n"
        f"Amount: ₹{amount_str}\n"
        f"Date: {tx_date}\n"
        f"Transaction Type: {tx_label}\n\n"
        f"Confirm or decline here: {verify_url}\n"
        f"Actions available: [{yes_label}] / [{no_label}]\n\n"
        "Verification is requested solely to maintain accurate personal financial records.\n"
        + (f"Opt out: {opt_out_url}\n" if opt_out_url else "")
    )
    body_html = (
        f'<p style="font-size:14px;color:#334155;">Hello {_html.escape(recipient_name)},</p>'
        f'<p style="font-size:14px;color:#334155;">{_html.escape(action_line)}</p>'
        '<div style="background:#FFFFFF;border:1px solid #CBD5E1;border-radius:10px;padding:14px;margin:14px 0;font-size:13px;">'
        f'<div><strong>Person:</strong> {_html.escape(actor_name)}</div>'
        f'<div><strong>Amount:</strong> ₹{_html.escape(amount_str)}</div>'
        f'<div><strong>Date:</strong> {_html.escape(tx_date)}</div>'
        f'<div><strong>Transaction Type:</strong> {_html.escape(tx_label)}</div>'
        '</div>'
        f'<div style="margin:16px 0;"><a href="{_html.escape(verify_url)}" '
        'style="display:inline-block;background:#000078;color:#FFFFFF;text-decoration:none;padding:10px 16px;border-radius:8px;font-weight:600;font-size:13px;">'
        'Review &amp; Respond</a></div>'
        f'<p style="font-size:12px;color:#475569;">Options on the verification page: <strong>{_html.escape(yes_label)}</strong> or <strong>{_html.escape(no_label)}</strong>.</p>'
    )
    return _send_email(recipient_email, subject, text_body, _iou_email_shell("Rupees Finance Tracker", body_html, opt_out_url))


def send_iou_repayment_ack_email(
    recipient_email: str,
    recipient_name: str,
    actor_name: str,
    amount_str: str,
    repayment_date: str,
    verify_url: str,
    opt_out_url: str = '',
) -> tuple[bool, str]:
    import html as _html
    subject = "Please Confirm Repayment — Rupees Finance Tracker"
    text_body = (
        f"Hello {recipient_name},\n\n"
        f"{actor_name} has recorded a repayment of ₹{amount_str} on {repayment_date}.\n"
        "Please confirm whether you received this repayment.\n\n"
        f"Respond here: {verify_url}\n"
        "Options: [YES, PAYMENT RECEIVED] / [NO, PAYMENT NOT RECEIVED]\n"
    )
    body_html = (
        f'<p style="font-size:14px;color:#334155;">Hello {_html.escape(recipient_name)},</p>'
        f'<p style="font-size:14px;color:#334155;">{_html.escape(actor_name)} has recorded a repayment of <strong>₹{_html.escape(amount_str)}</strong> on {_html.escape(repayment_date)}.</p>'
        f'<div style="margin:16px 0;"><a href="{_html.escape(verify_url)}" '
        'style="display:inline-block;background:#000078;color:#FFFFFF;text-decoration:none;padding:10px 16px;border-radius:8px;font-weight:600;font-size:13px;">'
        'Confirm Repayment</a></div>'
        '<p style="font-size:12px;color:#475569;">Options: <strong>YES, PAYMENT RECEIVED</strong> or <strong>NO, PAYMENT NOT RECEIVED</strong>.</p>'
    )
    return _send_email(recipient_email, subject, text_body, _iou_email_shell("Rupees Finance Tracker", body_html, opt_out_url))


def send_iou_settlement_email(
    recipient_email: str,
    recipient_name: str,
    actor_name: str,
    original_str: str,
    total_repaid_str: str,
    verify_url: str,
    opt_out_url: str = '',
) -> tuple[bool, str]:
    import html as _html
    subject = "Final Settlement Confirmation"
    text_body = (
        f"Hello {recipient_name},\n\n"
        f"{actor_name} has marked the following transaction as fully settled.\n\n"
        f"Original Amount: ₹{original_str}\n"
        f"Total Repayment: ₹{total_repaid_str}\n"
        "Remaining Balance: ₹0\n\n"
        f"Please confirm whether this transaction has been fully settled: {verify_url}\n"
        "Options: [YES, FULLY SETTLED] / [NO, NOT FULLY SETTLED]\n"
    )
    body_html = (
        f'<p style="font-size:14px;color:#334155;">Hello {_html.escape(recipient_name)},</p>'
        f'<p style="font-size:14px;color:#334155;">{_html.escape(actor_name)} has marked the following transaction as fully settled:</p>'
        '<div style="background:#FFFFFF;border:1px solid #CBD5E1;border-radius:10px;padding:14px;margin:14px 0;font-size:13px;">'
        f'<div><strong>Original Amount:</strong> ₹{_html.escape(original_str)}</div>'
        f'<div><strong>Total Repayment:</strong> ₹{_html.escape(total_repaid_str)}</div>'
        '<div><strong>Remaining Balance:</strong> ₹0</div>'
        '</div>'
        f'<div style="margin:16px 0;"><a href="{_html.escape(verify_url)}" '
        'style="display:inline-block;background:#000078;color:#FFFFFF;text-decoration:none;padding:10px 16px;border-radius:8px;font-weight:600;font-size:13px;">'
        'Confirm Settlement</a></div>'
    )
    return _send_email(recipient_email, subject, text_body, _iou_email_shell("Final Settlement Confirmation", body_html, opt_out_url))


def send_iou_reminder_email(
    recipient_email: str,
    recipient_name: str,
    actor_name: str,
    original_str: str,
    repaid_str: str,
    outstanding_str: str,
    expected_date: str,
    custom_msg: str = '',
    opt_out_url: str = '',
) -> tuple[bool, str]:
    import html as _html
    subject = "Repayment Reminder — Rupees Finance Tracker"
    note_line = f"\nNote from {actor_name}: {custom_msg}\n" if custom_msg else ""
    text_body = (
        f"Hello {recipient_name},\n\n"
        f"This is a friendly repayment reminder regarding the money recorded by {actor_name}.\n\n"
        f"Original Amount: ₹{original_str}\n"
        f"Amount Already Repaid: ₹{repaid_str}\n"
        f"Outstanding Balance: ₹{outstanding_str}\n"
        f"Expected Repayment Date: {expected_date or 'Not set'}\n"
        f"{note_line}\n"
        f"Please coordinate directly with {actor_name} regarding the pending amount.\n"
    )
    body_html = (
        f'<p style="font-size:14px;color:#334155;">Hello {_html.escape(recipient_name)},</p>'
        f'<p style="font-size:14px;color:#334155;">This is a friendly repayment reminder regarding the money recorded by {_html.escape(actor_name)}.</p>'
        '<div style="background:#FFFFFF;border:1px solid #CBD5E1;border-radius:10px;padding:14px;margin:14px 0;font-size:13px;">'
        f'<div><strong>Original Amount:</strong> ₹{_html.escape(original_str)}</div>'
        f'<div><strong>Amount Already Repaid:</strong> ₹{_html.escape(repaid_str)}</div>'
        f'<div><strong>Outstanding Balance:</strong> ₹{_html.escape(outstanding_str)}</div>'
        f'<div><strong>Expected Repayment Date:</strong> {_html.escape(expected_date or "Not set")}</div>'
        '</div>'
        + (f'<p style="font-size:13px;color:#475569;"><em>"{_html.escape(custom_msg)}"</em></p>' if custom_msg else '')
        + f'<p style="font-size:13px;color:#475569;">Please coordinate directly with {_html.escape(actor_name)} regarding the pending amount.</p>'
    )
    return _send_email(recipient_email, subject, text_body, _iou_email_shell("Repayment Reminder — Rupees Finance Tracker", body_html, opt_out_url))


def send_iou_status_notice_email(
    user_email: str,
    user_name: str,
    counterparty_name: str,
    amount_str: str,
    event_label: str,
) -> tuple[bool, str]:
    import html as _html
    subject = f"IOU Update: {event_label} — Rupees Finance Tracker"
    text_body = (
        f"Hello {user_name},\n\n"
        f"{counterparty_name} responded to your ₹{amount_str} transaction: {event_label}.\n"
    )
    body_html = (
        f'<p style="font-size:14px;color:#334155;">Hello {_html.escape(user_name)},</p>'
        f'<p style="font-size:14px;color:#334155;"><strong>{_html.escape(counterparty_name)}</strong> responded to your <strong>₹{_html.escape(amount_str)}</strong> transaction: <strong>{_html.escape(event_label)}</strong>.</p>'
    )
    return _send_email(user_email, subject, text_body, _iou_email_shell("Rupees Finance Tracker", body_html))
