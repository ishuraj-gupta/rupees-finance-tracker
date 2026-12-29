"""Payment gateway integration service (Razorpay, Stripe, and Google Play Billing verification)"""
import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from datetime import datetime, timezone
from urllib.parse import urlparse
import httpx
import stripe
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from flask import current_app, has_request_context, request
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from core.audit import log_audit
from db.database import db
from db.models import Payment, SubscriptionPlan, User, UserSubscription, WebhookEvent
from services.entitlement_service import EntitlementService
from services.subscription_service import SubscriptionService

GOOGLE_PLAY_PRODUCTS = {
    'rupees_pro_monthly': 'pro',
    'rupees_premium_monthly': 'premium',
}


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode('ascii')


def _expected_payable_cents(payment: Payment) -> int:
    """Return expected provider charge amount respecting applied promo discount floor."""
    base = int(payment.amount_cents or 0)
    disc = int(payment.discount_cents or 0)
    if disc > 0:
        return max(100, base - disc) if base > 0 else 0
    return base


def _safe_redirect_url(raw_url: str, fallback_path: str) -> str:
    """Allow only same-origin http(s) redirect targets for Stripe checkout URLs."""
    configured = (current_app.config.get('SITE_URL') or '').strip().rstrip('/')
    if configured:
        base = configured
    elif has_request_context() and request.url_root:
        base = request.url_root.rstrip('/')
    else:
        base = 'https://localhost:5000'
    fallback = f'{base}{fallback_path}'
    cand = (raw_url or '').strip()
    if not cand:
        return fallback
    if cand.startswith('/') and not cand.startswith('//'):
        return f'{base}{cand}'
    try:
        parsed_base = urlparse(base)
        parsed_cand = urlparse(cand)
        if (
            parsed_cand.scheme.lower() in ('http', 'https')
            and parsed_cand.scheme.lower() == parsed_base.scheme.lower()
            and parsed_cand.netloc.lower() == parsed_base.netloc.lower()
        ):
            return cand
    except Exception:
        pass
    return fallback


def _load_play_service_account() -> dict | None:
    raw = (current_app.config.get('GOOGLE_PLAY_SERVICE_ACCOUNT_JSON') or os.getenv('GOOGLE_PLAY_SERVICE_ACCOUNT_JSON', '')).strip()
    if raw:
        try:
            if raw.startswith('{'):
                return json.loads(raw)
            if os.path.isfile(raw):
                with open(raw, 'r', encoding='utf-8') as f:
                    return json.load(f)
        except Exception:
            return None
    cred_path = (os.getenv('GOOGLE_APPLICATION_CREDENTIALS', '') or '').strip()
    if cred_path and os.path.isfile(cred_path):
        try:
            with open(cred_path, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception:
            return None
    return None


class PaymentService:
    """Server-verified payment checkout and idempotent webhook processing."""

    @staticmethod
    def gateway_status() -> dict:
        rzp_ready = bool(current_app.config.get('RAZORPAY_KEY_ID') and current_app.config.get('RAZORPAY_KEY_SECRET'))
        stripe_ready = bool(current_app.config.get('STRIPE_SECRET_KEY'))
        play_ready = bool(_load_play_service_account())
        return {
            'razorpay': {
                'configured': rzp_ready,
                'supported_currencies': ['INR'],
                'methods': ['UPI', 'Cards', 'NetBanking', 'Wallets'],
            },
            'stripe': {
                'configured': stripe_ready,
                'supported_currencies': ['USD', 'INR'],
                'methods': ['Cards'],
            },
            'google_play': {
                'configured': play_ready,
                'package_name': os.getenv('GOOGLE_PLAY_PACKAGE_NAME', 'com.istaron.rupeesfinance'),
                'products': GOOGLE_PLAY_PRODUCTS,
            },
        }

    @staticmethod
    def create_checkout(user: User, plan_id: str, provider: str = 'razorpay',
                        success_url: str = '', cancel_url: str = '', promo_code: str = '') -> tuple[dict, int]:
        if plan_id == 'free':
            return SubscriptionService.activate_free_plan(user, reason='downgrade_to_free'), 200

        plan = db.session.get(SubscriptionPlan, plan_id)
        if not plan or plan_id not in ('pro', 'premium'):
            return {'success': False, 'error': 'Invalid subscription plan'}, 400
        if not bool(plan.is_active):
            return {'success': False, 'error': 'This plan is currently disabled for new purchases.', 'code': 'PLAN_DISABLED'}, 400

        provider = (provider or 'razorpay').lower()
        if provider not in ('razorpay', 'stripe'):
            return {'success': False, 'error': 'Unsupported payment provider'}, 400

        target_currency = 'INR' if provider == 'razorpay' else 'USD'
        base_cents = int(plan.price_inr_paise) if target_currency == 'INR' else int(plan.price_usd) * 100
        discount_cents = 0
        promo_code_id = None
        if promo_code and str(promo_code).strip():
            from services.promo_service import PromoService
            ok_promo, p_res = PromoService.validate_promo(promo_code, user, plan, currency=target_currency)
            if not ok_promo:
                return {'success': False, **p_res}, 400
            discount_cents = int(p_res['discount_cents'])
            promo_code_id = p_res['promo_id']
        payable_cents = max(100, base_cents - discount_cents) if base_cents > 0 else 0

        invoice_number = f"INV-{secrets.token_hex(4).upper()}"
        payment_uid = f"pay_{secrets.token_hex(10)}"

        if provider == 'razorpay':
            key_id = current_app.config.get('RAZORPAY_KEY_ID')
            key_secret = current_app.config.get('RAZORPAY_KEY_SECRET')
            if not key_id or not key_secret:
                return {
                    'success': False,
                    'error': 'Razorpay checkout is currently unavailable.',
                    'code': 'PAYMENT_GATEWAY_NOT_CONFIGURED',
                    'provider': 'razorpay',
                }, 503

            try:
                resp = httpx.post(
                    'https://api.razorpay.com/v1/orders',
                    auth=(key_id, key_secret),
                    json={
                        'amount': payable_cents,
                        'currency': 'INR',
                        'receipt': invoice_number,
                        'notes': {'user_id': user.public_id, 'plan_id': plan_id},
                    },
                    timeout=15.0,
                )
                order_data = resp.json()
                if resp.status_code >= 400 or 'id' not in order_data:
                    return {'success': False, 'error': 'Unable to initialize Razorpay order'}, 502

                payment = Payment(
                    payment_uid=payment_uid,
                    user_id=user.id,
                    plan_id=plan_id,
                    amount_cents=base_cents,
                    discount_cents=discount_cents,
                    promo_code_id=promo_code_id,
                    currency='INR',
                    status='created',
                    provider='razorpay',
                    provider_order_id=order_data['id'],
                    invoice_number=invoice_number,
                )
                db.session.add(payment)
                db.session.commit()

                return {
                    'success': True,
                    'provider': 'razorpay',
                    'key_id': key_id,
                    'order_id': order_data['id'],
                    'amount': payable_cents,
                    'base_amount': base_cents,
                    'discount_amount': discount_cents,
                    'currency': 'INR',
                    'payment_uid': payment_uid,
                    'invoice_number': invoice_number,
                }, 200
            except SQLAlchemyError:
                db.session.rollback()
                return {'success': False, 'error': 'Unable to record Razorpay payment order.'}, 500
            except Exception:
                db.session.rollback()
                return {'success': False, 'error': 'Unable to reach Razorpay payment service.'}, 502

        # Stripe Checkout
        stripe_secret = current_app.config.get('STRIPE_SECRET_KEY')
        if not stripe_secret:
            return {
                'success': False,
                'error': 'Stripe checkout is currently unavailable.',
                'code': 'PAYMENT_GATEWAY_NOT_CONFIGURED',
                'provider': 'stripe',
            }, 503

        try:
            stripe.api_key = stripe_secret
            amount_cents = payable_cents
            checkout_session = stripe.checkout.Session.create(
                mode='subscription',
                payment_method_types=['card'],
                customer_email=user.email,
                line_items=[{
                    'price_data': {
                        'currency': 'usd',
                        'unit_amount': amount_cents,
                        'recurring': {'interval': 'month'},
                        'product_data': {'name': f'Rupees Finance Tracker — {plan.name}'},
                    },
                    'quantity': 1,
                }],
                metadata={'user_id': user.public_id, 'plan_id': plan_id, 'payment_uid': payment_uid},
                success_url=_safe_redirect_url(success_url, '/dashboard#subscription'),
                cancel_url=_safe_redirect_url(cancel_url, '/pricing'),
            )
            payment = Payment(
                payment_uid=payment_uid,
                user_id=user.id,
                plan_id=plan_id,
                amount_cents=base_cents,
                discount_cents=discount_cents,
                promo_code_id=promo_code_id,
                currency='USD',
                status='created',
                provider='stripe',
                provider_order_id=checkout_session.id,
                invoice_number=invoice_number,
            )
            db.session.add(payment)
            db.session.commit()

            return {
                'success': True,
                'provider': 'stripe',
                'session_id': checkout_session.id,
                'checkout_url': checkout_session.url,
                'payment_uid': payment_uid,
            }, 200
        except SQLAlchemyError:
            db.session.rollback()
            return {'success': False, 'error': 'Unable to record Stripe checkout session.'}, 500
        except Exception:
            db.session.rollback()
            return {'success': False, 'error': 'Unable to initialize Stripe checkout right now.'}, 502

    @staticmethod
    def verify_razorpay_payment(user: User, order_id: str, payment_id: str, signature: str) -> tuple[dict, int]:
        """Cryptographically verify Razorpay payment signature before granting entitlement."""
        key_secret = current_app.config.get('RAZORPAY_KEY_SECRET')
        if not key_secret:
            return {'success': False, 'error': 'Razorpay secret not configured', 'code': 'PAYMENT_GATEWAY_NOT_CONFIGURED'}, 503

        if not order_id or not payment_id or not signature:
            return {'success': False, 'error': 'Missing Razorpay verification parameters'}, 400

        try:
            payment = Payment.query.filter_by(user_id=user.id, provider='razorpay', provider_order_id=order_id).with_for_update().first()
        except SQLAlchemyError:
            db.session.rollback()
            payment = Payment.query.filter_by(user_id=user.id, provider='razorpay', provider_order_id=order_id).first()
        if not payment:
            return {'success': False, 'error': 'Payment order not found'}, 404

        if payment.status == 'verified' and payment.provider_payment_id == payment_id:
            return {
                'success': True,
                'already_verified': True,
                'entitlements': EntitlementService.resolve_user_entitlements(user),
            }, 200

        if Payment.query.filter(Payment.provider_payment_id == payment_id, Payment.id != payment.id).first():
            return {'success': False, 'error': 'Duplicate payment reference rejected'}, 409

        expected_sig = hmac.new(
            key_secret.encode('utf-8'),
            f"{order_id}|{payment_id}".encode('utf-8'),
            hashlib.sha256,
        ).hexdigest()

        if not hmac.compare_digest(expected_sig, signature):
            payment.status = 'failed'
            payment.failure_reason = 'Invalid Razorpay signature'
            db.session.commit()
            log_audit('PAYMENT_SIGNATURE_FAILED', user_id=user.id, actor_email=user.email,
                      resource_type='payment', resource_id=payment.payment_uid)
            return {'success': False, 'error': 'Payment verification failed', 'code': 'INVALID_PAYMENT_SIGNATURE'}, 400

        payment.status = 'verified'
        payment.provider_payment_id = payment_id
        sub = SubscriptionService.activate_paid_plan(user, payment.plan_id, 'razorpay', payment_id)
        payment.subscription_id = sub.subscription_id
        if payment.promo_code_id:
            from services.promo_service import PromoService
            PromoService.record_redemption(
                payment.promo_code_id, user.id, payment.payment_uid, payment.plan_id,
                payment.currency, int(payment.discount_cents or 0),
                _expected_payable_cents(payment),
            )
        db.session.commit()

        return {
            'success': True,
            'invoice_number': payment.invoice_number,
            'entitlements': EntitlementService.resolve_user_entitlements(user),
        }, 200

    @staticmethod
    def handle_razorpay_webhook(raw_body: bytes, signature: str, event_id: str | None = None) -> tuple[dict, int]:
        secret = current_app.config.get('RAZORPAY_WEBHOOK_SECRET')
        if not secret:
            return {'success': False, 'error': 'Webhook secret not configured'}, 503
        if not signature:
            return {'success': False, 'error': 'Missing webhook signature'}, 400

        expected = hmac.new(secret.encode('utf-8'), raw_body, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, signature):
            return {'success': False, 'error': 'Invalid webhook signature'}, 400

        try:
            payload = json.loads(raw_body.decode('utf-8') or '{}')
            if not isinstance(payload, dict):
                raise ValueError('not a dict')
        except ValueError:
            return {'success': False, 'error': 'Invalid webhook JSON payload'}, 400
        payload_hash = hashlib.sha256(raw_body).hexdigest()
        ev_id = event_id or payload.get('event_id') or payload_hash
        event_type = payload.get('event', '')

        if WebhookEvent.query.filter_by(provider='razorpay', event_id=ev_id).first():
            return {'success': True, 'duplicate': True}, 200

        db.session.add(WebhookEvent(
            provider='razorpay',
            event_id=ev_id,
            event_type=event_type,
            payload_hash=payload_hash,
        ))
        try:
            db.session.flush()
        except IntegrityError:
            db.session.rollback()
            return {'success': True, 'duplicate': True}, 200

        payload_obj = payload.get('payload') or {}
        entity = ((payload_obj.get('payment') or {}).get('entity') or {})
        refund_entity = ((payload_obj.get('refund') or {}).get('entity') or {})
        order_id = entity.get('order_id') or refund_entity.get('order_id')
        payment_id = entity.get('id') or refund_entity.get('payment_id')

        payment = None
        if order_id:
            payment = Payment.query.filter_by(provider='razorpay', provider_order_id=order_id).first()
        if not payment and payment_id:
            payment = Payment.query.filter_by(provider='razorpay', provider_payment_id=payment_id).first()

        if payment:
            user = db.session.get(User, payment.user_id)
            if event_type == 'payment.captured' and user:
                ev_amount = entity.get('amount')
                ev_currency = str(entity.get('currency') or '').upper()
                expected_amount = _expected_payable_cents(payment)
                if ev_amount is not None and int(ev_amount) != expected_amount:
                    payment.status = 'failed'
                    payment.failure_reason = 'Webhook amount mismatch'
                    log_audit('PAYMENT_AMOUNT_MISMATCH', user_id=user.id, actor_email=user.email,
                              resource_type='payment', resource_id=payment.payment_uid,
                              details={'provider': 'razorpay'})
                    db.session.commit()
                    return {'success': False, 'error': 'Payment amount mismatch'}, 400
                if ev_currency and ev_currency != (payment.currency or '').upper():
                    payment.status = 'failed'
                    payment.failure_reason = 'Webhook currency mismatch'
                    log_audit('PAYMENT_CURRENCY_MISMATCH', user_id=user.id, actor_email=user.email,
                              resource_type='payment', resource_id=payment.payment_uid,
                              details={'provider': 'razorpay'})
                    db.session.commit()
                    return {'success': False, 'error': 'Payment currency mismatch'}, 400
                if payment.status != 'verified':
                    payment.status = 'verified'
                    payment.provider_payment_id = payment_id
                    sub = SubscriptionService.activate_paid_plan(user, payment.plan_id, 'razorpay', payment_id or order_id)
                    payment.subscription_id = sub.subscription_id
                    if payment.promo_code_id:
                        from services.promo_service import PromoService
                        PromoService.record_redemption(
                            payment.promo_code_id, user.id, payment.payment_uid, payment.plan_id,
                            payment.currency, int(payment.discount_cents or 0), expected_amount,
                        )
            elif event_type == 'payment.failed':
                payment.status = 'failed'
                payment.failure_reason = entity.get('error_description') or 'Payment failed'
            elif event_type in ('refund.processed', 'refund.created') and user:
                expected_paid = _expected_payable_cents(payment)
                try:
                    refund_amt = int(refund_entity.get('amount') if refund_entity.get('amount') is not None else expected_paid)
                except (TypeError, ValueError):
                    refund_amt = expected_paid
                refund_amt = max(0, refund_amt)
                if payment.status != 'refunded':
                    new_total_ref = min(expected_paid, int(payment.refunded_amount_cents or 0) + refund_amt) if expected_paid > 0 else refund_amt
                    payment.refunded_amount_cents = new_total_ref
                    payment.provider_refund_id = refund_entity.get('id') or payment.provider_refund_id
                    payment.refunded_at = datetime.now(timezone.utc)
                    if expected_paid <= 0 or new_total_ref >= expected_paid:
                        payment.status = 'refunded'
                        payment.refund_status = 'full'
                        payment.failure_reason = 'Refunded via Razorpay webhook'
                        db.session.flush()
                        SubscriptionService.activate_free_plan(user, reason=f'razorpay_{event_type}')
                    else:
                        payment.status = 'partially_refunded'
                        payment.refund_status = 'partial'
                        payment.failure_reason = 'Partially refunded via Razorpay webhook'
                    log_audit('PAYMENT_REFUNDED', user_id=user.id, actor_email=user.email,
                              resource_type='payment', resource_id=payment.payment_uid,
                              details={'provider': 'razorpay', 'event_type': event_type, 'payment_id': payment_id, 'refunded_amount_cents': payment.refunded_amount_cents})

        db.session.commit()
        return {'success': True}, 200

    @staticmethod
    def handle_stripe_webhook(raw_body: bytes, sig_header: str) -> tuple[dict, int]:
        webhook_secret = current_app.config.get('STRIPE_WEBHOOK_SECRET')
        if not webhook_secret:
            return {'success': False, 'error': 'Stripe webhook secret not configured'}, 503

        try:
            event = stripe.Webhook.construct_event(raw_body, sig_header, webhook_secret)
        except Exception:
            return {'success': False, 'error': 'Invalid Stripe webhook signature'}, 400

        ev_id = event['id']
        if WebhookEvent.query.filter_by(provider='stripe', event_id=ev_id).first():
            return {'success': True, 'duplicate': True}, 200

        db.session.add(WebhookEvent(
            provider='stripe',
            event_id=ev_id,
            event_type=event['type'],
            payload_hash=hashlib.sha256(raw_body).hexdigest(),
        ))
        try:
            db.session.flush()
        except IntegrityError:
            db.session.rollback()
            return {'success': True, 'duplicate': True}, 200

        data_obj = (event.get('data') or {}).get('object') or {}
        if event['type'] == 'checkout.session.completed':
            meta = data_obj.get('metadata') or {}
            payment = Payment.query.filter_by(payment_uid=meta.get('payment_uid')).first()
            if payment and payment.status != 'verified':
                ev_amount = data_obj.get('amount_total')
                ev_currency = str(data_obj.get('currency') or '').upper()
                expected_amount = _expected_payable_cents(payment)
                if ev_amount is not None and int(ev_amount) != expected_amount:
                    payment.status = 'failed'
                    payment.failure_reason = 'Webhook amount mismatch'
                    log_audit('PAYMENT_AMOUNT_MISMATCH', user_id=payment.user_id,
                              resource_type='payment', resource_id=payment.payment_uid,
                              details={'provider': 'stripe'})
                    db.session.commit()
                    return {'success': False, 'error': 'Payment amount mismatch'}, 400
                if ev_currency and ev_currency != (payment.currency or '').upper():
                    payment.status = 'failed'
                    payment.failure_reason = 'Webhook currency mismatch'
                    log_audit('PAYMENT_CURRENCY_MISMATCH', user_id=payment.user_id,
                              resource_type='payment', resource_id=payment.payment_uid,
                              details={'provider': 'stripe'})
                    db.session.commit()
                    return {'success': False, 'error': 'Payment currency mismatch'}, 400
                user = db.session.get(User, payment.user_id)
                if user:
                    payment.status = 'verified'
                    payment.provider_payment_id = data_obj.get('payment_intent') or data_obj.get('subscription') or data_obj.get('id')
                    sub = SubscriptionService.activate_paid_plan(user, payment.plan_id, 'stripe', payment.provider_payment_id)
                    payment.subscription_id = sub.subscription_id
                    if payment.promo_code_id:
                        from services.promo_service import PromoService
                        PromoService.record_redemption(
                            payment.promo_code_id, user.id, payment.payment_uid, payment.plan_id,
                            payment.currency, int(payment.discount_cents or 0), expected_amount,
                        )
        elif event['type'] == 'invoice.payment_failed':
            sub_ref = data_obj.get('subscription')
            if sub_ref:
                sub = UserSubscription.query.filter_by(provider_reference_id=sub_ref).first()
                if sub:
                    sub.status = 'past_due'
                    sub.payment_status = 'failed'
        elif event['type'] == 'charge.refunded':
            pi_id = data_obj.get('payment_intent')
            if pi_id:
                payment = Payment.query.filter_by(provider='stripe', provider_payment_id=pi_id).first()
                if payment and payment.status != 'refunded':
                    expected_paid = _expected_payable_cents(payment)
                    try:
                        amount_refunded = int(data_obj.get('amount_refunded') if data_obj.get('amount_refunded') is not None else expected_paid)
                    except (TypeError, ValueError):
                        amount_refunded = expected_paid
                    amount_refunded = max(0, amount_refunded)
                    new_total_ref = min(expected_paid, amount_refunded) if expected_paid > 0 else amount_refunded
                    payment.refunded_amount_cents = new_total_ref
                    payment.refunded_at = datetime.now(timezone.utc)
                    user = db.session.get(User, payment.user_id)
                    if expected_paid <= 0 or new_total_ref >= expected_paid:
                        payment.status = 'refunded'
                        payment.refund_status = 'full'
                        payment.failure_reason = 'Refunded via Stripe webhook'
                        db.session.flush()
                        if user:
                            SubscriptionService.activate_free_plan(user, reason='stripe_charge_refunded')
                    else:
                        payment.status = 'partially_refunded'
                        payment.refund_status = 'partial'
                        payment.failure_reason = 'Partially refunded via Stripe webhook'
                    if user:
                        log_audit('PAYMENT_REFUNDED', user_id=user.id, actor_email=user.email,
                                  resource_type='payment', resource_id=payment.payment_uid,
                                  details={'provider': 'stripe', 'event_type': 'charge.refunded', 'payment_intent': pi_id, 'refunded_amount_cents': payment.refunded_amount_cents})
        elif event['type'] == 'customer.subscription.deleted':
            sub_ref = data_obj.get('id')
            if sub_ref:
                sub = UserSubscription.query.filter_by(provider_reference_id=sub_ref).first()
                if sub and sub.status != 'cancelled':
                    user = db.session.get(User, sub.user_id)
                    if user:
                        SubscriptionService.activate_free_plan(user, reason='stripe_subscription_deleted')
                        log_audit('SUBSCRIPTION_DELETED_WEBHOOK', user_id=user.id, actor_email=user.email,
                                  resource_type='subscription', resource_id=sub.subscription_id,
                                  details={'provider': 'stripe', 'sub_ref': sub_ref})

        db.session.commit()
        return {'success': True}, 200

    @staticmethod
    def verify_google_play_purchase(user: User, product_id: str, purchase_token: str, order_id: str = '') -> tuple[dict, int]:
        """Verify Google Play Billing Library 8 subscription purchase token server-side via AndroidPublisher API."""
        product_id = (product_id or '').strip()
        purchase_token = (purchase_token or '').strip()
        order_id = (order_id or '').strip()

        plan_id = GOOGLE_PLAY_PRODUCTS.get(product_id)
        if not plan_id:
            return {'success': False, 'error': 'Invalid Google Play subscription product ID'}, 400
        if not purchase_token or len(purchase_token) < 12:
            return {'success': False, 'error': 'Valid Google Play purchase token is required'}, 400

        existing_payment = Payment.query.filter_by(provider='google_play', provider_payment_id=purchase_token).first()
        if existing_payment:
            if existing_payment.user_id != user.id:
                return {'success': False, 'error': 'Purchase token is already linked to another account'}, 403
            if existing_payment.status == 'verified':
                return {
                    'success': True,
                    'duplicate': True,
                    'redirect_url': '/dashboard',
                    'entitlements': EntitlementService.resolve_user_entitlements(user),
                }, 200

        sa_info = _load_play_service_account()
        if not sa_info or not sa_info.get('private_key') or not sa_info.get('client_email'):
            return {
                'success': False,
                'error': 'Google Play verification is currently unavailable.',
                'code': 'PLAY_BILLING_NOT_CONFIGURED',
            }, 503

        package_name = (os.getenv('GOOGLE_PLAY_PACKAGE_NAME') or 'com.istaron.rupeesfinance').strip()
        try:
            now_ts = int(time.time())
            header = _b64url(json.dumps({'alg': 'RS256', 'typ': 'JWT'}).encode('utf-8'))
            claims = _b64url(json.dumps({
                'iss': sa_info['client_email'],
                'scope': 'https://www.googleapis.com/auth/androidpublisher',
                'aud': 'https://oauth2.googleapis.com/token',
                'iat': now_ts,
                'exp': now_ts + 3600,
            }).encode('utf-8'))
            signing_input = f'{header}.{claims}'.encode('ascii')
            private_key = serialization.load_pem_private_key(sa_info['private_key'].encode('utf-8'), password=None)
            sig = private_key.sign(signing_input, padding.PKCS1v15(), hashes.SHA256())
            assertion = f'{header}.{claims}.{_b64url(sig)}'

            token_resp = httpx.post(
                'https://oauth2.googleapis.com/token',
                data={'grant_type': 'urn:ietf:params:oauth:grant-type:jwt-bearer', 'assertion': assertion},
                timeout=15.0,
            )
            access_token = (token_resp.json() or {}).get('access_token')
            if token_resp.status_code >= 400 or not access_token:
                return {'success': False, 'error': 'Unable to authenticate with Google Play Developer API'}, 502

            play_url = f'https://androidpublisher.googleapis.com/androidpublisher/v3/applications/{package_name}/purchases/subscriptionsv2/tokens/{purchase_token}'
            play_resp = httpx.get(
                play_url,
                headers={'Authorization': f'Bearer {access_token}'},
                timeout=15.0,
            )
            if play_resp.status_code >= 400:
                return {'success': False, 'error': 'Google Play purchase verification rejected'}, 400

            sub_data = play_resp.json() or {}
            state = sub_data.get('subscriptionState', '')
            if state not in ('SUBSCRIPTION_STATE_ACTIVE', 'SUBSCRIPTION_STATE_IN_GRACE_PERIOD'):
                return {'success': False, 'error': f'Subscription is not active ({state or "unknown"})'}, 400

            line_items = sub_data.get('lineItems') or []
            matched_product = any(item.get('productId') == product_id for item in line_items) if line_items else True
            if not matched_product:
                return {'success': False, 'error': 'Verified product does not match requested plan'}, 400

            plan = db.session.get(SubscriptionPlan, plan_id)
            payment = Payment(
                payment_uid=f"pay_{secrets.token_hex(10)}",
                user_id=user.id,
                plan_id=plan_id,
                amount_cents=(plan.price_usd * 100) if plan else (600 if plan_id == 'pro' else 1900),
                currency='USD',
                status='verified',
                provider='google_play',
                provider_order_id=order_id or sub_data.get('latestOrderId') or product_id,
                provider_payment_id=purchase_token,
                invoice_number=f"INV-{secrets.token_hex(4).upper()}",
            )
            db.session.add(payment)
            sub = SubscriptionService.activate_paid_plan(user, plan_id, 'google_play', purchase_token)
            payment.subscription_id = sub.subscription_id
            db.session.commit()

            log_audit('GOOGLE_PLAY_VERIFIED', user_id=user.id, actor_email=user.email,
                      resource_type='payment', resource_id=payment.payment_uid,
                      details={'product_id': product_id, 'plan_id': plan_id})
            return {
                'success': True,
                'redirect_url': '/dashboard',
                'entitlements': EntitlementService.resolve_user_entitlements(user),
            }, 200
        except Exception:
            db.session.rollback()
            return {'success': False, 'error': 'Google Play verification failed. Please retry.'}, 502

    @staticmethod
    def sync_plan_price_with_providers(plan: SubscriptionPlan) -> dict:
        """Honest provider sync: Razorpay orders use live DB price dynamically; Stripe syncs only when configured."""
        status = {
            'razorpay': {
                'status': 'dynamic_order_pricing' if (current_app.config.get('RAZORPAY_KEY_ID') and current_app.config.get('RAZORPAY_KEY_SECRET')) else 'not_configured',
                'note': 'Razorpay orders read updated INR paise from the database for new purchases without altering active subscriptions.',
            },
            'stripe': {'status': 'not_configured', 'note': 'Stripe is not configured; local DB price updated only.'},
        }
        stripe_secret = current_app.config.get('STRIPE_SECRET_KEY')
        if stripe_secret and plan.id in ('pro', 'premium') and plan.price_usd > 0:
            try:
                stripe.api_key = stripe_secret
                price_obj = stripe.Price.create(
                    unit_amount=int(plan.price_usd) * 100,
                    currency='usd',
                    recurring={'interval': 'month'},
                    product_data={'name': f'Rupees Finance Tracker — {plan.name}'},
                )
                plan.stripe_price_id = price_obj.id
                status['stripe'] = {'status': 'synced', 'stripe_price_id': price_obj.id}
            except Exception as exc:
                status['stripe'] = {'status': 'sync_failed', 'error': str(exc)[:200]}
        return status

    @staticmethod
    def initiate_refund(payment: Payment, amount_cents: int | None, reason: str, admin_user: User) -> tuple[dict, int]:
        """Initiate a real refund via official provider API (fail closed 503 if unconfigured — never simulate)."""
        from datetime import datetime, timezone
        try:
            locked_payment = Payment.query.filter_by(id=payment.id).with_for_update().first()
            if locked_payment:
                payment = locked_payment
        except SQLAlchemyError:
            db.session.rollback()

        if payment.status not in ('verified', 'partially_refunded'):
            return {'success': False, 'error': f'Cannot refund payment in status "{payment.status}".'}, 400
        net_paid = _expected_payable_cents(payment)
        already_ref = int(payment.refunded_amount_cents or 0)
        refundable = max(0, net_paid - already_ref)
        try:
            ref_amt = refundable if amount_cents is None else int(amount_cents)
        except (ValueError, TypeError):
            return {'success': False, 'error': 'Invalid refund amount.'}, 400
        if ref_amt <= 0 or ref_amt > refundable:
            return {'success': False, 'error': f'Refund amount must be between 1 and {refundable} minor units.'}, 400

        if payment.provider == 'razorpay':
            key_id = current_app.config.get('RAZORPAY_KEY_ID')
            key_secret = current_app.config.get('RAZORPAY_KEY_SECRET')
            if not key_id or not key_secret:
                return {'success': False, 'error': 'Razorpay credentials not configured; refund cannot be simulated.', 'code': 'PAYMENT_GATEWAY_NOT_CONFIGURED'}, 503
            if not payment.provider_payment_id:
                return {'success': False, 'error': 'Missing provider payment reference for refund.'}, 400
            try:
                resp = httpx.post(
                    f'https://api.razorpay.com/v1/payments/{payment.provider_payment_id}/refund',
                    auth=(key_id, key_secret),
                    json={'amount': ref_amt, 'notes': {'reason': (reason or '')[:120], 'admin': admin_user.public_id}},
                    timeout=15.0,
                )
                body = resp.json()
                if resp.status_code >= 400 or 'id' not in body:
                    return {'success': False, 'error': 'Razorpay rejected refund request.'}, 502
                ref_id = body['id']
            except Exception:
                return {'success': False, 'error': 'Unable to reach Razorpay refund API.'}, 502
        elif payment.provider == 'stripe':
            stripe_secret = current_app.config.get('STRIPE_SECRET_KEY')
            if not stripe_secret:
                return {'success': False, 'error': 'Stripe credentials not configured; refund cannot be simulated.', 'code': 'PAYMENT_GATEWAY_NOT_CONFIGURED'}, 503
            if not payment.provider_payment_id:
                return {'success': False, 'error': 'Missing Stripe payment reference for refund.'}, 400
            try:
                stripe.api_key = stripe_secret
                ref_obj = stripe.Refund.create(payment_intent=payment.provider_payment_id, amount=ref_amt)
                ref_id = ref_obj.id
            except Exception:
                return {'success': False, 'error': 'Stripe rejected refund request.'}, 502
        else:
            return {'success': False, 'error': f'Provider "{payment.provider}" refunds must be handled through the provider console.'}, 400

        prev_status = payment.status
        payment.refunded_amount_cents = already_ref + ref_amt
        payment.provider_refund_id = ref_id
        payment.refunded_at = datetime.now(timezone.utc)
        if payment.refunded_amount_cents >= net_paid:
            payment.status = 'refunded'
            payment.refund_status = 'full'
        else:
            payment.status = 'partially_refunded'
            payment.refund_status = 'partial'
        db.session.commit()

        log_audit(
            'ADMIN_REFUND_INITIATED',
            user_id=admin_user.id, actor_email=admin_user.email,
            resource_type='payment', resource_id=payment.payment_uid,
            reason=reason, previous_value={'status': prev_status, 'refunded_cents': already_ref},
            new_value={'status': payment.status, 'refunded_cents': payment.refunded_amount_cents, 'refund_id': ref_id},
        )
        return {'success': True, 'payment_uid': payment.payment_uid, 'refund_id': ref_id, 'status': payment.status, 'refunded_amount_cents': payment.refunded_amount_cents}, 200
