"""Administrator API endpoints with strict backend RBAC"""
from decimal import Decimal

from flask import Blueprint, current_app, jsonify, request
from sqlalchemy import func

from core.audit import log_audit
from core.finance_tracker import round_money, to_decimal
from core.security import csrf_protect
from db.database import db
from db.models import AuditLog, FinancialAccount, MFARecoveryCode, Payment, User, UserSession, UserSubscription
from services.entitlement_service import EntitlementService, get_authenticated_user, require_admin, require_recent_auth
from services.payment_service import PaymentService
from services.subscription_service import SubscriptionService

admin_bp = Blueprint('admin', __name__)


@admin_bp.route('/admin/overview', methods=['GET'])
@require_admin
def api_admin_overview():
    total_users = User.query.count()
    active_sub_rows = (
        db.session.query(UserSubscription.plan_id, func.count(func.distinct(UserSubscription.user_id)))
        .filter(UserSubscription.status == 'active')
        .group_by(UserSubscription.plan_id)
        .all()
    )
    active_by_plan = {plan_id: int(cnt) for plan_id, cnt in active_sub_rows}
    pro_count = active_by_plan.get('pro', 0)
    premium_count = active_by_plan.get('premium', 0)
    free_count = max(0, total_users - pro_count - premium_count)
    active_paid = pro_count + premium_count

    expired_subs = UserSubscription.query.filter_by(status='expired').count()
    verified_payments_count = Payment.query.filter_by(status='verified').count()
    rev_rows = (
        db.session.query(Payment.currency, func.coalesce(func.sum(Payment.amount_cents), 0))
        .filter(Payment.status == 'verified')
        .group_by(Payment.currency)
        .all()
    )
    rev_map = {cur: int(cents) for cur, cents in rev_rows}
    total_revenue_usd = round_money(to_decimal(rev_map.get('USD', 0)) / Decimal('100'), 2)
    total_revenue_inr = round_money(to_decimal(rev_map.get('INR', 0)) / Decimal('100'), 2)

    gateways = PaymentService.gateway_status()
    ai_configured = bool(current_app.config.get('GEMINI_API_KEY') or current_app.config.get('OPENAI_API_KEY'))
    aa_configured = bool(current_app.config.get('AA_BASE_URL') and current_app.config.get('AA_CLIENT_ID'))

    return jsonify({
        'success': True,
        'metrics': {
            'total_users': total_users,
            'free_users': free_count,
            'pro_subscribers': pro_count,
            'premium_subscribers': premium_count,
            'active_paid_subscriptions': active_paid,
            'expired_subscriptions': expired_subs,
            'verified_payments_count': verified_payments_count,
            'revenue_usd': total_revenue_usd,
            'revenue_inr': total_revenue_inr,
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
    try:
        limit = max(1, min(200, int(request.args.get('limit', 100))))
        offset = max(0, int(request.args.get('offset', 0)))
    except (TypeError, ValueError):
        limit, offset = 100, 0
    q_text = (request.args.get('q') or '').strip()

    query = User.query
    if q_text:
        term = f"%{q_text}%"
        query = query.filter((User.username.ilike(term)) | (User.email.ilike(term)))

    total = query.count()
    users = query.order_by(User.created_at.desc()).offset(offset).limit(limit).all()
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
    return jsonify({'success': True, 'total': total, 'limit': limit, 'offset': offset, 'users': rows})


@admin_bp.route('/admin/users/<public_id>/subscription', methods=['POST'])
@require_admin
@require_recent_auth(15)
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


@admin_bp.route('/admin/users/<public_id>/mfa/reset', methods=['POST'])
@require_admin
@require_recent_auth(15)
@csrf_protect
def api_admin_reset_mfa(public_id):
    from datetime import datetime, timezone
    admin_user = get_authenticated_user()
    target = User.query.filter_by(public_id=public_id).first()
    if not target:
        return jsonify({'success': False, 'error': 'User not found'}), 404

    target.mfa_enabled = False
    target.totp_secret_enc = None
    target.session_version = int(target.session_version or 1) + 1
    MFARecoveryCode.query.filter_by(user_id=target.id).delete()
    UserSession.query.filter_by(user_id=target.id, revoked_at=None).update({'revoked_at': datetime.now(timezone.utc)})
    db.session.commit()

    log_audit('ADMIN_MFA_RESET', user_id=admin_user.id, actor_email=admin_user.email,
              resource_type='user', resource_id=target.public_id,
              details={'target_username': target.username})
    return jsonify({'success': True, 'message': 'MFA reset and target sessions revoked.'})


@admin_bp.route('/admin/audit-logs', methods=['GET'])
@require_admin
def api_admin_audit_logs():
    try:
        limit = max(1, min(200, int(request.args.get('limit', 100))))
    except (TypeError, ValueError):
        limit = 100
    logs = AuditLog.query.order_by(AuditLog.created_at.desc()).limit(limit).all()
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
