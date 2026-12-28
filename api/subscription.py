"""Subscription, billing history, payment checkout, and signed webhook endpoints"""
from flask import Blueprint, jsonify, request

from core.security import csrf_protect, get_json_dict, rate_limit
from db.migrations import FEATURE_MATRIX
from services.entitlement_service import EntitlementService, get_authenticated_user, require_auth
from services.payment_service import PaymentService
from services.subscription_service import SubscriptionService

subscription_bp = Blueprint('subscription', __name__)


@subscription_bp.route('/plans', methods=['GET'])
def api_list_plans():
    return jsonify({
        'plans': SubscriptionService.list_plans(),
        'feature_matrix': FEATURE_MATRIX,
        'gateways': PaymentService.gateway_status(),
    })


@subscription_bp.route('/entitlements', methods=['GET'])
@subscription_bp.route('/subscription', methods=['GET'])
@require_auth
def api_get_entitlements():
    user = get_authenticated_user()
    return jsonify({
        'success': True,
        'entitlements': EntitlementService.resolve_user_entitlements(user),
        'gateways': PaymentService.gateway_status(),
    })


@subscription_bp.route('/subscription/activate-free', methods=['POST'])
@require_auth
@csrf_protect
def api_activate_free():
    user = get_authenticated_user()
    return jsonify(SubscriptionService.activate_free_plan(user))


@subscription_bp.route('/subscription/checkout', methods=['POST'])
@require_auth
@csrf_protect
@rate_limit(15, 60, 'checkout')
def api_checkout():
    user = get_authenticated_user()
    data = get_json_dict()
    payload, status = PaymentService.create_checkout(
        user,
        plan_id=str(data.get('plan_id', '')),
        provider=str(data.get('provider', 'razorpay')),
        success_url=str(data.get('success_url', '')),
        cancel_url=str(data.get('cancel_url', '')),
        promo_code=str(data.get('promo_code', '')),
    )
    return jsonify(payload), status


@subscription_bp.route('/subscription/validate-promo', methods=['POST'])
@require_auth
@csrf_protect
@rate_limit(20, 60, 'promo_validate')
def api_validate_promo():
    from db.database import db
    from db.models import SubscriptionPlan
    from services.promo_service import PromoService
    user = get_authenticated_user()
    data = get_json_dict()
    plan = db.session.get(SubscriptionPlan, str(data.get('plan_id', '')).lower())
    ok, result = PromoService.validate_promo(
        str(data.get('code', '')), user, plan, currency=str(data.get('currency', 'INR')),
    )
    return jsonify({'success': ok, **result}), (200 if ok else 400)


@subscription_bp.route('/subscription/verify-razorpay', methods=['POST'])
@require_auth
@csrf_protect
def api_verify_razorpay():
    user = get_authenticated_user()
    data = get_json_dict()
    payload, status = PaymentService.verify_razorpay_payment(
        user,
        order_id=str(data.get('razorpay_order_id', '')),
        payment_id=str(data.get('razorpay_payment_id', '')),
        signature=str(data.get('razorpay_signature', '')),
    )
    return jsonify(payload), status


@subscription_bp.route('/subscription/verify-google-play', methods=['POST'])
@subscription_bp.route('/subscription/restore-google-play', methods=['POST'])
@require_auth
@csrf_protect
def api_verify_google_play():
    user = get_authenticated_user()
    data = get_json_dict()
    payload, status = PaymentService.verify_google_play_purchase(
        user,
        product_id=str(data.get('product_id', '')),
        purchase_token=str(data.get('purchase_token', '')),
        order_id=str(data.get('order_id', '')),
    )
    return jsonify(payload), status


@subscription_bp.route('/subscription/cancel', methods=['POST'])
@require_auth
@csrf_protect
@rate_limit(10, 60, 'cancel_sub')
def api_cancel_subscription():
    user = get_authenticated_user()
    data = get_json_dict()
    result = SubscriptionService.cancel_subscription(user, immediate=bool(data.get('immediate', False)))
    return jsonify(result), (200 if result.get('success') else 400)


@subscription_bp.route('/subscription/billing-history', methods=['GET'])
@require_auth
def api_billing_history():
    user = get_authenticated_user()
    return jsonify({'success': True, **SubscriptionService.get_billing_history(user)})


@subscription_bp.route('/webhooks/razorpay', methods=['POST'])
def api_razorpay_webhook():
    raw_body = request.get_data()
    sig = request.headers.get('X-Razorpay-Signature', '')
    event_id = request.headers.get('X-Razorpay-Event-Id')
    payload, status = PaymentService.handle_razorpay_webhook(raw_body, sig, event_id=event_id)
    return jsonify(payload), status


@subscription_bp.route('/webhooks/stripe', methods=['POST'])
def api_stripe_webhook():
    raw_body = request.get_data()
    sig = request.headers.get('Stripe-Signature', '')
    payload, status = PaymentService.handle_stripe_webhook(raw_body, sig)
    return jsonify(payload), status
