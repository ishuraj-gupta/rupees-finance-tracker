"""Payment gateway integration service (Razorpay for India + Stripe for international)"""
import hashlib
import hmac
import json
import secrets
import httpx
import stripe
from flask import current_app

from core.audit import log_audit
from db.database import db
from db.models import Payment, SubscriptionPlan, User, WebhookEvent
from services.entitlement_service import EntitlementService
from services.subscription_service import SubscriptionService


class PaymentService:
    """Server-verified payment checkout and idempotent webhook processing."""

    @staticmethod
    def gateway_status() -> dict:
        rzp_ready = bool(current_app.config.get('RAZORPAY_KEY_ID') and current_app.config.get('RAZORPAY_KEY_SECRET'))
        stripe_ready = bool(current_app.config.get('STRIPE_SECRET_KEY'))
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
        }

    @staticmethod
    def create_checkout(user: User, plan_id: str, provider: str = 'razorpay', success_url: str = '', cancel_url: str = '') -> tuple[dict, int]:
        if plan_id == 'free':
            return SubscriptionService.activate_free_plan(user, reason='downgrade_to_free'), 200

        plan = db.session.get(SubscriptionPlan, plan_id)
        if not plan or plan_id not in ('pro', 'premium'):
            return {'success': False, 'error': 'Invalid subscription plan'}, 400

        provider = (provider or 'razorpay').lower()
        if provider not in ('razorpay', 'stripe'):
            return {'success': False, 'error': 'Unsupported payment provider'}, 400

        invoice_number = f"INV-{secrets.token_hex(4).upper()}"
        payment_uid = f"pay_{secrets.token_hex(10)}"

        if provider == 'razorpay':
            key_id = current_app.config.get('RAZORPAY_KEY_ID')
            key_secret = current_app.config.get('RAZORPAY_KEY_SECRET')
            if not key_id or not key_secret:
                return {
                    'success': False,
                    'error': 'Razorpay credentials are not configured on the server.',
                    'code': 'PAYMENT_GATEWAY_NOT_CONFIGURED',
                    'provider': 'razorpay',
                    'missing_env': ['RAZORPAY_KEY_ID', 'RAZORPAY_KEY_SECRET', 'RAZORPAY_WEBHOOK_SECRET'],
                }, 503

            try:
                resp = httpx.post(
                    'https://api.razorpay.com/v1/orders',
                    auth=(key_id, key_secret),
                    json={
                        'amount': plan.price_inr_paise,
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
                    amount_cents=plan.price_inr_paise,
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
                    'amount': plan.price_inr_paise,
                    'currency': 'INR',
                    'payment_uid': payment_uid,
                    'invoice_number': invoice_number,
                }, 200
            except Exception as exc:
                return {'success': False, 'error': f'Razorpay request failed: {exc}'}, 502

        # Stripe Checkout
        stripe_secret = current_app.config.get('STRIPE_SECRET_KEY')
        if not stripe_secret:
            return {
                'success': False,
                'error': 'Stripe credentials are not configured on the server.',
                'code': 'PAYMENT_GATEWAY_NOT_CONFIGURED',
                'provider': 'stripe',
                'missing_env': ['STRIPE_SECRET_KEY', 'STRIPE_PUBLISHABLE_KEY', 'STRIPE_WEBHOOK_SECRET'],
            }, 503

        try:
            stripe.api_key = stripe_secret
            amount_cents = plan.price_usd * 100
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
                success_url=success_url or 'https://localhost:5000/dashboard#subscription',
                cancel_url=cancel_url or 'https://localhost:5000/pricing',
            )
            payment = Payment(
                payment_uid=payment_uid,
                user_id=user.id,
                plan_id=plan_id,
                amount_cents=amount_cents,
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
        except Exception as exc:
            return {'success': False, 'error': f'Stripe checkout failed: {exc}'}, 502

    @staticmethod
    def verify_razorpay_payment(user: User, order_id: str, payment_id: str, signature: str) -> tuple[dict, int]:
        """Cryptographically verify Razorpay payment signature before granting entitlement."""
        key_secret = current_app.config.get('RAZORPAY_KEY_SECRET')
        if not key_secret:
            return {'success': False, 'error': 'Razorpay secret not configured', 'code': 'PAYMENT_GATEWAY_NOT_CONFIGURED'}, 503

        if not order_id or not payment_id or not signature:
            return {'success': False, 'error': 'Missing Razorpay verification parameters'}, 400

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

        payload = json.loads(raw_body.decode('utf-8') or '{}')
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

        entity = (((payload.get('payload') or {}).get('payment') or {}).get('entity') or {})
        order_id = entity.get('order_id')
        payment_id = entity.get('id')
        payment = Payment.query.filter_by(provider='razorpay', provider_order_id=order_id).first() if order_id else None

        if payment:
            user = db.session.get(User, payment.user_id)
            if event_type == 'payment.captured' and user:
                if payment.status != 'verified':
                    payment.status = 'verified'
                    payment.provider_payment_id = payment_id
                    sub = SubscriptionService.activate_paid_plan(user, payment.plan_id, 'razorpay', payment_id or order_id)
                    payment.subscription_id = sub.subscription_id
            elif event_type == 'payment.failed':
                payment.status = 'failed'
                payment.failure_reason = entity.get('error_description') or 'Payment failed'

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

        data_obj = (event.get('data') or {}).get('object') or {}
        if event['type'] == 'checkout.session.completed':
            meta = data_obj.get('metadata') or {}
            payment = Payment.query.filter_by(payment_uid=meta.get('payment_uid')).first()
            if payment and payment.status != 'verified':
                user = db.session.get(User, payment.user_id)
                if user:
                    payment.status = 'verified'
                    payment.provider_payment_id = data_obj.get('payment_intent') or data_obj.get('subscription') or data_obj.get('id')
                    sub = SubscriptionService.activate_paid_plan(user, payment.plan_id, 'stripe', payment.provider_payment_id)
                    payment.subscription_id = sub.subscription_id
        elif event['type'] == 'invoice.payment_failed':
            sub_ref = data_obj.get('subscription')
            if sub_ref:
                from db.models import UserSubscription
                sub = UserSubscription.query.filter_by(provider_reference_id=sub_ref).first()
                if sub:
                    sub.status = 'past_due'
                    sub.payment_status = 'failed'

        db.session.commit()
        return {'success': True}, 200
