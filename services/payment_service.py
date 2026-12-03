"""Payment gateway integration service (Razorpay, Stripe, and Google Play Billing verification)"""
import base64
import hashlib
import hmac
import json
import os
import secrets
import time
import httpx
import stripe
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from flask import current_app

from core.audit import log_audit
from db.database import db
from db.models import Payment, SubscriptionPlan, User, WebhookEvent
from services.entitlement_service import EntitlementService
from services.subscription_service import SubscriptionService

GOOGLE_PLAY_PRODUCTS = {
    'rupees_pro_monthly': 'pro',
    'rupees_premium_monthly': 'premium',
}


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode('ascii')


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
                'error': 'Google Play Developer verification credentials are not configured on the server.',
                'code': 'PLAY_BILLING_NOT_CONFIGURED',
                'missing_env': ['GOOGLE_PLAY_SERVICE_ACCOUNT_JSON'],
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
        except Exception as e:
            db.session.rollback()
            return {'success': False, 'error': f'Google Play verification failed: {str(e)}'}, 502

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
                'error': 'Google Play Developer verification credentials are not configured on the server.',
                'code': 'PLAY_BILLING_NOT_CONFIGURED',
                'missing_env': ['GOOGLE_PLAY_SERVICE_ACCOUNT_JSON'],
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
        except Exception as e:
            db.session.rollback()
            return {'success': False, 'error': f'Google Play verification failed: {str(e)}'}, 502
