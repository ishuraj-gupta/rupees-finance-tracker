"""Administrator API endpoints with strict backend RBAC"""
from flask import Blueprint, current_app, jsonify, request

from core.audit import log_audit
from core.security import csrf_protect
from db.models import AuditLog, FinancialAccount, Payment, User, UserSubscription
from services.entitlement_service import EntitlementService, get_authenticated_user, require_admin
from services.payment_service import PaymentService
from services.subscription_service import SubscriptionService

admin_bp = Blueprint('admin', __name__)


@admin_bp.route('/admin/overview', methods=['GET'])
@require_admin
def api_admin_overview():
    users = User.query.all()
    plan_counts = {'free': 0, 'pro': 0, 'premium': 0}
    active_paid = 0
    expired_subs = 0

    for u in users:
        sub, _ = EntitlementService.get_active_subscription(u, create_fallback_if_missing=False)
        plan_key = sub.plan_id if sub else 'free'
        plan_counts[plan_key] = plan_counts.get(plan_key, 0) + 1
        if sub and sub.plan_id in ('pro', 'premium') and sub.status == 'active':
            active_paid += 1

    expired_subs = UserSubscription.query.filter_by(status='expired').count()
    verified_payments = Payment.query.filter_by(status='verified').all()
    total_revenue_usd = sum(p.amount_cents / 100 for p in verified_payments if p.currency == 'USD')
    total_revenue_inr = sum(p.amount_cents / 100 for p in verified_payments if p.currency == 'INR')

    gateways = PaymentService.gateway_status()
    ai_configured = bool(current_app.config.get('GEMINI_API_KEY') or current_app.config.get('OPENAI_API_KEY'))
    aa_configured = bool(current_app.config.get('AA_BASE_URL') and current_app.config.get('AA_CLIENT_ID'))

    return jsonify({
        'success': True,
        'metrics': {
            'total_users': len(users),
            'free_users': plan_counts['free'],
            'pro_subscribers': plan_counts['pro'],
            'premium_subscribers': plan_counts['premium'],
            'active_paid_subscriptions': active_paid,
            'expired_subscriptions': expired_subs,
            'verified_payments_count': len(verified_payments),
            'revenue_usd': round(total_revenue_usd, 2),
            'revenue_inr': round(total_revenue_inr, 2),
            'connected_financial_accounts': FinancialAccount.query.filter_by(status='connected').count(),
        },
        'system_health': {
            'database': 'healthy',
            'configured_admin_email': current_app.config.get('ADMIN_EMAIL'),
            'razorpay_configured': gateways['razorpay']['configured'],
            'stripe_configured': gateways['stripe']['configured'],
            'ai_provider_configured': ai_configured,
            'aa_provider_configured': aa_configured,
        },
    })


@admin_bp.route('/admin/users', methods=['GET'])
@require_admin
def api_admin_users():
    users = User.query.order_by(User.created_at.desc()).all()
    rows = []
    for u in users:
        ent = EntitlementService.resolve_user_entitlements(u)
        rows.append({
            'public_id': u.public_id,
            'username': u.username,
            'email': u.email,
            'role': ent['role'],
            'plan_id': ent['subscription_plan_id'],
            'subscription_status': ent['subscription_status'],
            'created_at': u.created_at.isoformat() if u.created_at else None,
            'last_login': u.last_login.isoformat() if u.last_login else None,
        })
    return jsonify({'success': True, 'users': rows})


@admin_bp.route('/admin/users/<public_id>/subscription', methods=['POST'])
@require_admin
@csrf_protect
def api_admin_set_subscription(public_id):
    admin_user = get_authenticated_user()
    target = User.query.filter_by(public_id=public_id).first()
    if not target:
        return jsonify({'success': False, 'error': 'User not found'}), 404

    data = request.get_json(silent=True) or {}
    plan_id = str(data.get('plan_id', '')).lower()
    if plan_id not in ('free', 'pro', 'premium'):
        return jsonify({'success': False, 'error': 'Plan must be free, pro, or premium'}), 400

    if plan_id == 'free':
        SubscriptionService.activate_free_plan(target, reason='admin_override')
    else:
        SubscriptionService.activate_paid_plan(target, plan_id, 'admin_grant', f'adm_{admin_user.public_id}')

    log_audit('ADMIN_SUBSCRIPTION_UPDATED', user_id=admin_user.id, actor_email=admin_user.email,
              resource_type='user', resource_id=target.public_id,
              details={'target_username': target.username, 'new_plan': plan_id})

    return jsonify({'success': True, 'plan_id': plan_id})


@admin_bp.route('/admin/audit-logs', methods=['GET'])
@require_admin
def api_admin_audit_logs():
    logs = AuditLog.query.order_by(AuditLog.created_at.desc()).limit(100).all()
    return jsonify({
        'success': True,
        'logs': [
            {
                'id': l.id,
                'actor_email': l.actor_email,
                'action': l.action,
                'resource_type': l.resource_type,
                'resource_id': l.resource_id,
                'details': l.details_json,
                'ip_address': l.ip_address,
                'created_at': l.created_at.isoformat() if l.created_at else None,
            }
            for l in logs
        ],
    })
