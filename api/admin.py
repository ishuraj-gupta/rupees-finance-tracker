"""Private Owner-Only Administrator Control Center API endpoints."""
import json
import os
import secrets
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from flask import Blueprint, current_app, jsonify, request, send_file

from core.audit import log_audit
from core.finance_tracker import round_money, to_decimal
from core.security import csrf_protect, get_json_dict, rate_limit
from db.database import db
from db.models import (
    AdminEmailGrant,
    AdminExportArtifact,
    AdminPreference,
    AnnouncementCampaign,
    AuditLog,
    BackupRecord,
    FeatureEntitlement,
    LegalHold,
    MFARecoveryCode,
    Payment,
    PlanPriceHistory,
    PromoCode,
    PromoRedemption,
    Role,
    SubscriptionPlan,
    SupportAccessGrant,
    User,
    UserSession,
    UserSubscription,
)
from services.admin_service import AdminService
from services.entitlement_service import (
    EntitlementService,
    clear_feature_entitlement_cache,
    get_authenticated_user,
    get_owner_identity,
    require_admin,
    require_recent_auth,
)
from services.payment_service import PaymentService
from services.promo_service import serialize_promo
from services.retention_service import RetentionService
from services.subscription_service import SubscriptionService

admin_bp = Blueprint('admin', __name__)


def _parse_iso(val):
    if not val:
        return None
    try:
        dt = datetime.fromisoformat(str(val).replace('Z', '+00:00'))
        return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt
    except Exception:
        return None


def _parse_int(val, default=None, allow_none: bool = False):
    if val in (None, ''):
        if allow_none:
            return None
        if default is not None:
            return default
        raise ValueError('Integer value required.')
    if isinstance(val, bool):
        raise ValueError('Boolean is not a valid integer.')
    return int(val)


# =============================================================================
# 1. Overview, Analytics & Security Monitoring
# =============================================================================

@admin_bp.route('/admin/overview', methods=['GET'])
@require_admin
@rate_limit(120, 60, 'admin_api')
def api_admin_overview():
    return jsonify(AdminService.get_overview(
        range_key=request.args.get('range', '30d'),
        start_str=request.args.get('start', ''),
        end_str=request.args.get('end', ''),
    ))


@admin_bp.route('/admin/analytics', methods=['GET'])
@require_admin
@rate_limit(120, 60, 'admin_api')
def api_admin_analytics():
    return jsonify(AdminService.get_analytics(
        range_key=request.args.get('range', '30d'),
        start_str=request.args.get('start', ''),
        end_str=request.args.get('end', ''),
    ))


@admin_bp.route('/admin/security', methods=['GET'])
@require_admin
@rate_limit(120, 60, 'admin_api')
def api_admin_security():
    return jsonify(AdminService.get_security_monitoring(
        severity=request.args.get('severity', ''),
        category=request.args.get('category', ''),
    ))


# =============================================================================
# 2. User Management & Controlled Exceptional Support Access
# =============================================================================

@admin_bp.route('/admin/users', methods=['GET'])
@require_admin
@rate_limit(120, 60, 'admin_api')
def api_admin_users():
    try:
        limit = max(1, min(200, int(request.args.get('limit', 50))))
        offset = max(0, int(request.args.get('offset', 0)))
    except (TypeError, ValueError):
        limit, offset = 50, 0
    q_text = (request.args.get('q') or '').strip()
    plan_filter = (request.args.get('plan') or '').strip().lower()
    status_filter = (request.args.get('status') or '').strip().lower()
    verified_filter = (request.args.get('verified') or '').strip().lower()
    sort_by = (request.args.get('sort') or 'created_desc').strip().lower()

    query = User.query
    if q_text:
        term = f"%{q_text}%"
        query = query.filter((User.username.ilike(term)) | (User.email.ilike(term)) | (User.public_id.ilike(term)))
    if status_filter == 'active':
        query = query.filter(User.is_active.is_(True))
    elif status_filter == 'suspended':
        query = query.filter(User.is_active.is_(False))
    if verified_filter in ('true', '1', 'yes'):
        query = query.filter(User.email_verified.is_(True))
    elif verified_filter in ('false', '0', 'no'):
        query = query.filter(User.email_verified.is_(False))

    sort_map = {
        'created_asc': User.created_at.asc(),
        'created_desc': User.created_at.desc(),
        'login_desc': User.last_login.desc(),
        'email_asc': User.email.asc(),
    }
    query = query.order_by(sort_map.get(sort_by, User.created_at.desc()))

    def _serialize_user(u, ent):
        pay_cnt = Payment.query.filter_by(user_id=u.id, status='verified').count()
        return {
            'public_id': u.public_id,
            'username': u.username,
            'email': u.email,
            'role': ent['role'],
            'is_active': bool(u.is_active),
            'email_verified': bool(u.email_verified),
            'plan_id': ent['subscription_plan_id'],
            'subscription_status': ent['subscription_status'],
            'verified_payments_count': pay_cnt,
            'created_at': u.created_at.isoformat() if u.created_at else None,
            'last_login': u.last_login.isoformat() if u.last_login else None,
        }

    if plan_filter:
        all_candidates = query.all()
        matched = []
        for u in all_candidates:
            ent = EntitlementService.resolve_user_entitlements(u)
            if ent['subscription_plan_id'] == plan_filter:
                matched.append((u, ent))
        total = len(matched)
        page_pairs = matched[offset:offset + limit]
        rows = [_serialize_user(u, ent) for u, ent in page_pairs]
    else:
        total = query.count()
        users = query.offset(offset).limit(limit).all()
        rows = [_serialize_user(u, EntitlementService.resolve_user_entitlements(u)) for u in users]
    return jsonify({'success': True, 'total': total, 'limit': limit, 'offset': offset, 'users': rows})


@admin_bp.route('/admin/users/<public_id>', methods=['GET'])
@require_admin
@rate_limit(120, 60, 'admin_api')
def api_admin_user_detail(public_id):
    target = User.query.filter_by(public_id=public_id).first()
    if not target:
        return jsonify({'success': False, 'error': 'User not found'}), 404
    ent = EntitlementService.resolve_user_entitlements(target)
    subs = UserSubscription.query.filter_by(user_id=target.id).order_by(UserSubscription.created_at.desc()).limit(20).all()
    pays = Payment.query.filter_by(user_id=target.id).order_by(Payment.created_at.desc()).limit(20).all()
    now = datetime.now(timezone.utc)
    active_sessions = UserSession.query.filter(
        UserSession.user_id == target.id, UserSession.revoked_at.is_(None), UserSession.expires_at > now
    ).count()
    # Strictly NO private transactions, budgets, goals, or bank records exposed here!
    return jsonify({
        'success': True,
        'user': {
            'public_id': target.public_id,
            'username': target.username,
            'email': target.email,
            'role': ent['role'],
            'is_active': bool(target.is_active),
            'email_verified': bool(target.email_verified),
            'auth_provider': target.auth_provider,
            'mfa_enabled': bool(target.mfa_enabled),
            'active_sessions': active_sessions,
            'created_at': target.created_at.isoformat() if target.created_at else None,
            'last_login': target.last_login.isoformat() if target.last_login else None,
            'plan_id': ent['subscription_plan_id'],
            'subscription_status': ent['subscription_status'],
        },
        'subscription_history': [
            {
                'subscription_id': s.subscription_id,
                'plan_id': s.plan_id,
                'status': s.status,
                'payment_provider': s.payment_provider,
                'start_date': s.start_date.isoformat() if s.start_date else None,
                'renewal_date': s.renewal_date.isoformat() if s.renewal_date else None,
            }
            for s in subs
        ],
        'payment_summary': [
            {
                'payment_uid': p.payment_uid,
                'amount': round_money(to_decimal(p.amount_cents) / Decimal('100'), 2),
                'currency': p.currency,
                'status': p.status,
                'provider': p.provider,
                'created_at': p.created_at.isoformat() if p.created_at else None,
            }
            for p in pays
        ],
        'privacy_notice': 'Private customer transactions, budgets, and goals are hidden by default. Use Exceptional Support Access for documented investigations.',
    })


@admin_bp.route('/admin/users/<public_id>/suspend', methods=['POST'])
@require_admin
@require_recent_auth(15)
@csrf_protect
@rate_limit(30, 60, 'admin_mut')
def api_admin_suspend_user(public_id):
    owner = get_authenticated_user()
    target = User.query.filter_by(public_id=public_id).first()
    if not target:
        return jsonify({'success': False, 'error': 'User not found'}), 404
    if EntitlementService.is_admin_user(target):
        return jsonify({'success': False, 'error': 'Owner account cannot be suspended.'}), 400
    data = get_json_dict()
    reason = str(data.get('reason') or '').strip()
    if not reason:
        return jsonify({'success': False, 'error': 'Suspension reason is required.'}), 400

    prev = {'is_active': bool(target.is_active)}
    target.is_active = False
    target.session_version = int(target.session_version or 1) + 1
    UserSession.query.filter_by(user_id=target.id, revoked_at=None).update({'revoked_at': datetime.now(timezone.utc)})
    db.session.commit()
    log_audit('ADMIN_USER_SUSPENDED', user_id=owner.id, actor_email=owner.email,
              resource_type='user', resource_id=target.public_id, reason=reason,
              previous_value=prev, new_value={'is_active': False})
    return jsonify({'success': True, 'is_active': False})


@admin_bp.route('/admin/users/<public_id>/reactivate', methods=['POST'])
@require_admin
@require_recent_auth(15)
@csrf_protect
@rate_limit(30, 60, 'admin_mut')
def api_admin_reactivate_user(public_id):
    owner = get_authenticated_user()
    target = User.query.filter_by(public_id=public_id).first()
    if not target:
        return jsonify({'success': False, 'error': 'User not found'}), 404
    data = get_json_dict()
    reason = str(data.get('reason') or 'Owner reactivation').strip()
    prev = {'is_active': bool(target.is_active)}
    target.is_active = True
    target.failed_login_attempts = 0
    target.locked_until = None
    db.session.commit()
    log_audit('ADMIN_USER_REACTIVATED', user_id=owner.id, actor_email=owner.email,
              resource_type='user', resource_id=target.public_id, reason=reason,
              previous_value=prev, new_value={'is_active': True})
    return jsonify({'success': True, 'is_active': True})


@admin_bp.route('/admin/users/<public_id>/revoke-sessions', methods=['POST'])
@require_admin
@require_recent_auth(15)
@csrf_protect
@rate_limit(30, 60, 'admin_mut')
def api_admin_revoke_user_sessions(public_id):
    owner = get_authenticated_user()
    target = User.query.filter_by(public_id=public_id).first()
    if not target:
        return jsonify({'success': False, 'error': 'User not found'}), 404
    data = get_json_dict()
    reason = str(data.get('reason') or 'Owner security revocation').strip()
    now = datetime.now(timezone.utc)
    revoked = UserSession.query.filter_by(user_id=target.id, revoked_at=None).update({'revoked_at': now})
    target.session_version = int(target.session_version or 1) + 1
    db.session.commit()
    log_audit('ADMIN_USER_SESSIONS_REVOKED', user_id=owner.id, actor_email=owner.email,
              resource_type='user', resource_id=target.public_id, reason=reason,
              details={'revoked_count': int(revoked or 0)})
    return jsonify({'success': True, 'revoked_sessions': int(revoked or 0)})


@admin_bp.route('/admin/users/<public_id>/subscription', methods=['POST'])
@require_admin
@require_recent_auth(15)
@csrf_protect
@rate_limit(30, 60, 'admin_mut')
def api_admin_set_subscription(public_id):
    admin_user = get_authenticated_user()
    target = User.query.filter_by(public_id=public_id).first()
    if not target:
        return jsonify({'success': False, 'error': 'User not found'}), 404

    data = get_json_dict()
    plan_id = str(data.get('plan_id', '')).lower()
    if plan_id not in ('free', 'pro', 'premium'):
        return jsonify({'success': False, 'error': 'Plan must be free, pro, or premium'}), 400

    if plan_id == 'free':
        SubscriptionService.activate_free_plan(target, reason='admin_override')
    else:
        SubscriptionService.activate_paid_plan(target, plan_id, 'admin_grant', f'adm_{admin_user.public_id}')

    log_audit('ADMIN_SUBSCRIPTION_UPDATED', user_id=admin_user.id, actor_email=admin_user.email,
              resource_type='user', resource_id=target.public_id,
              reason=str(data.get('reason') or 'admin_override'),
              details={'target_username': target.username, 'new_plan': plan_id})

    return jsonify({'success': True, 'plan_id': plan_id})


@admin_bp.route('/admin/users/<public_id>/mfa/reset', methods=['POST'])
@require_admin
@require_recent_auth(15)
@csrf_protect
@rate_limit(20, 60, 'admin_mut')
def api_admin_reset_mfa(public_id):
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


@admin_bp.route('/admin/support-access', methods=['GET'])
@require_admin
@rate_limit(60, 60, 'admin_api')
def api_admin_list_support_access():
    grants = SupportAccessGrant.query.order_by(SupportAccessGrant.granted_at.desc()).limit(100).all()
    return jsonify({
        'success': True,
        'grants': [
            {
                'grant_uid': g.grant_uid,
                'target_public_id': g.target_public_id,
                'scope': g.scope,
                'reason': g.reason,
                'status': g.status,
                'granted_at': g.granted_at.isoformat() if g.granted_at else None,
                'expires_at': g.expires_at.isoformat() if g.expires_at else None,
                'closed_note': g.closed_note,
                'accessed_records': json.loads(g.accessed_records_json or '[]'),
            }
            for g in grants
        ],
    })


@admin_bp.route('/admin/support-access', methods=['POST'])
@require_admin
@require_recent_auth(15)
@csrf_protect
@rate_limit(20, 60, 'admin_mut')
def api_admin_create_support_access():
    owner = get_authenticated_user()
    data = get_json_dict()
    try:
        dur_mins = _parse_int(data.get('duration_minutes'), default=15)
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'duration_minutes must be a valid integer.'}), 400
    payload, status = AdminService.create_support_access_grant(
        owner=owner,
        target_public_id=str(data.get('target_public_id') or ''),
        reason=str(data.get('reason') or ''),
        scope=str(data.get('scope') or 'account_summary'),
        duration_minutes=dur_mins,
        confirm=bool(data.get('confirm', False)),
    )
    return jsonify(payload), status


@admin_bp.route('/admin/support-access/<grant_uid>/records', methods=['GET'])
@require_admin
@require_recent_auth(15)
@rate_limit(60, 60, 'admin_api')
def api_admin_read_support_records(grant_uid):
    owner = get_authenticated_user()
    payload, status = AdminService.read_support_records(owner, grant_uid)
    return jsonify(payload), status


@admin_bp.route('/admin/support-access/<grant_uid>/close', methods=['POST'])
@require_admin
@csrf_protect
@rate_limit(30, 60, 'admin_mut')
def api_admin_close_support_access(grant_uid):
    owner = get_authenticated_user()
    grant = SupportAccessGrant.query.filter_by(grant_uid=grant_uid).first()
    if not grant:
        return jsonify({'success': False, 'error': 'Support grant not found.'}), 404
    data = get_json_dict()
    grant.status = 'closed'
    grant.revoked_at = datetime.now(timezone.utc)
    grant.closed_note = str(data.get('note') or 'Closed by owner')[:500]
    db.session.commit()
    log_audit('SUPPORT_ACCESS_CLOSED', user_id=owner.id, actor_email=owner.email,
              resource_type='support_access', resource_id=grant.grant_uid, reason=grant.closed_note)
    return jsonify({'success': True, 'status': 'closed'})


# =============================================================================
# 3. Subscription Plans, Pricing & Active Subscribers
# =============================================================================

@admin_bp.route('/admin/plans', methods=['GET'])
@require_admin
@rate_limit(120, 60, 'admin_api')
def api_admin_plans():
    plans = SubscriptionPlan.query.order_by(SubscriptionPlan.price_usd.asc()).all()
    out = []
    for p in plans:
        ents = FeatureEntitlement.query.filter_by(plan_id=p.id).all()
        active_subs = UserSubscription.query.filter_by(plan_id=p.id, status='active').count()
        out.append({
            'id': p.id,
            'name': p.name,
            'price_usd': p.price_usd,
            'price_inr_paise': p.price_inr_paise,
            'price_inr': round_money(to_decimal(p.price_inr_paise) / Decimal('100'), 2),
            'promo_price_usd': p.promo_price_usd,
            'promo_price_inr_paise': p.promo_price_inr_paise,
            'billing_cycle': p.billing_cycle,
            'description': p.description,
            'is_active': bool(p.is_active),
            'stripe_price_id': p.stripe_price_id,
            'active_subscribers': active_subs,
            'features': {e.feature_key: bool(e.enabled) for e in ents},
        })
    return jsonify({'success': True, 'plans': out})


@admin_bp.route('/admin/plans/<plan_id>', methods=['PUT'])
@require_admin
@require_recent_auth(15)
@csrf_protect
@rate_limit(20, 60, 'admin_mut')
def api_admin_update_plan(plan_id):
    owner = get_authenticated_user()
    plan = db.session.get(SubscriptionPlan, plan_id)
    if not plan:
        return jsonify({'success': False, 'error': 'Plan not found.'}), 404
    data = get_json_dict()
    if not data.get('confirm'):
        return jsonify({'success': False, 'error': 'Explicit confirmation is required before modifying plan pricing or availability.'}), 400
    reason = str(data.get('reason') or '').strip()
    if len(reason) < 5:
        return jsonify({'success': False, 'error': 'Please provide a documented reason for this change.'}), 400

    prev = {
        'price_usd': plan.price_usd,
        'price_inr_paise': plan.price_inr_paise,
        'billing_cycle': plan.billing_cycle,
        'description': plan.description,
        'is_active': bool(plan.is_active),
    }

    try:
        if 'price_usd' in data:
            val = _parse_int(data['price_usd'])
            if val < 0:
                return jsonify({'success': False, 'error': 'price_usd cannot be negative.'}), 400
            plan.price_usd = val
        if 'price_inr_paise' in data:
            val = _parse_int(data['price_inr_paise'])
            if val < 0:
                return jsonify({'success': False, 'error': 'price_inr_paise cannot be negative.'}), 400
            plan.price_inr_paise = val
        if 'promo_price_usd' in data:
            pv = _parse_int(data['promo_price_usd'], allow_none=True)
            if pv is not None and pv < 0:
                return jsonify({'success': False, 'error': 'promo_price_usd cannot be negative.'}), 400
            plan.promo_price_usd = pv
        if 'promo_price_inr_paise' in data:
            pv = _parse_int(data['promo_price_inr_paise'], allow_none=True)
            if pv is not None and pv < 0:
                return jsonify({'success': False, 'error': 'promo_price_inr_paise cannot be negative.'}), 400
            plan.promo_price_inr_paise = pv
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'Price fields must be valid integers.'}), 400
    if 'billing_cycle' in data and str(data['billing_cycle']) in ('monthly', 'yearly'):
        plan.billing_cycle = str(data['billing_cycle'])
    if 'description' in data:
        plan.description = str(data['description'])[:255]
    if 'is_active' in data:
        plan.is_active = bool(data['is_active'])

    if isinstance(data.get('features'), dict):
        for fkey, enabled in data['features'].items():
            row = FeatureEntitlement.query.filter_by(plan_id=plan.id, feature_key=str(fkey)).first()
            if row:
                row.enabled = bool(enabled)
        clear_feature_entitlement_cache()

    sync_status = PaymentService.sync_plan_price_with_providers(plan)
    hist = PlanPriceHistory(
        plan_id=plan.id,
        previous_price_usd=prev['price_usd'],
        new_price_usd=plan.price_usd,
        previous_price_inr_paise=prev['price_inr_paise'],
        new_price_inr_paise=plan.price_inr_paise,
        billing_cycle=plan.billing_cycle,
        currency='USD/INR',
        changed_by_email=owner.email,
        reason=reason,
        provider_sync_status_json=json.dumps(sync_status),
    )
    db.session.add(hist)
    db.session.commit()

    log_audit(
        'ADMIN_PLAN_UPDATED', user_id=owner.id, actor_email=owner.email,
        resource_type='subscription_plan', resource_id=plan.id, reason=reason,
        previous_value=prev,
        new_value={'price_usd': plan.price_usd, 'price_inr_paise': plan.price_inr_paise, 'is_active': bool(plan.is_active)},
    )
    return jsonify({
        'success': True,
        'plan_id': plan.id,
        'provider_sync': sync_status,
        'note': 'Applies to new purchases only. Existing active subscriptions are unchanged.',
    })


@admin_bp.route('/admin/plans/history', methods=['GET'])
@require_admin
@rate_limit(120, 60, 'admin_api')
def api_admin_plan_history():
    rows = PlanPriceHistory.query.order_by(PlanPriceHistory.created_at.desc()).limit(100).all()
    return jsonify({
        'success': True,
        'history': [
            {
                'id': r.id,
                'plan_id': r.plan_id,
                'previous_price_usd': r.previous_price_usd,
                'new_price_usd': r.new_price_usd,
                'previous_price_inr': round_money(to_decimal(r.previous_price_inr_paise) / Decimal('100'), 2),
                'new_price_inr': round_money(to_decimal(r.new_price_inr_paise) / Decimal('100'), 2),
                'billing_cycle': r.billing_cycle,
                'changed_by_email': r.changed_by_email,
                'reason': r.reason,
                'provider_sync': json.loads(r.provider_sync_status_json or '{}'),
                'created_at': r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ],
    })


@admin_bp.route('/admin/subscriptions', methods=['GET'])
@require_admin
@rate_limit(120, 60, 'admin_api')
def api_admin_subscriptions():
    status_f = (request.args.get('status') or '').strip().lower()
    plan_f = (request.args.get('plan') or '').strip().lower()
    q = UserSubscription.query
    if status_f:
        q = q.filter(UserSubscription.status == status_f)
    if plan_f:
        q = q.filter(UserSubscription.plan_id == plan_f)
    subs = q.order_by(UserSubscription.updated_at.desc()).limit(200).all()
    return jsonify({
        'success': True,
        'subscriptions': [
            {
                'subscription_id': s.subscription_id,
                'user_public_id': s.user.public_id if s.user else '',
                'plan_id': s.plan_id,
                'status': s.status,
                'billing_cycle': s.billing_cycle,
                'payment_status': s.payment_status,
                'payment_provider': s.payment_provider,
                'start_date': s.start_date.isoformat() if s.start_date else None,
                'renewal_date': s.renewal_date.isoformat() if s.renewal_date else None,
                'cancel_at_period_end': bool(s.cancel_at_period_end),
                'cancelled_at': s.cancelled_at.isoformat() if s.cancelled_at else None,
            }
            for s in subs
        ],
    })


# =============================================================================
# 4. Promo Code Management
# =============================================================================

@admin_bp.route('/admin/promos', methods=['GET'])
@require_admin
@rate_limit(120, 60, 'admin_api')
def api_admin_list_promos():
    promos = PromoCode.query.order_by(PromoCode.created_at.desc()).all()
    return jsonify({'success': True, 'promos': [serialize_promo(p) for p in promos]})


@admin_bp.route('/admin/promos', methods=['POST'])
@require_admin
@require_recent_auth(15)
@csrf_protect
@rate_limit(30, 60, 'admin_mut')
def api_admin_create_promo():
    owner = get_authenticated_user()
    data = get_json_dict()
    code = str(data.get('code') or '').strip().upper()[:64]
    if not code or len(code) < 3:
        return jsonify({'success': False, 'error': 'Promo code must be at least 3 characters.'}), 400
    if PromoCode.query.filter(db.func.upper(PromoCode.code) == code).first():
        return jsonify({'success': False, 'error': 'Promo code already exists.'}), 409
    dtype = str(data.get('discount_type') or 'percent').lower()
    if dtype not in ('percent', 'fixed'):
        return jsonify({'success': False, 'error': 'discount_type must be percent or fixed.'}), 400
    try:
        dval = _parse_int(data.get('discount_value'), default=0)
        min_pur = max(0, _parse_int(data.get('min_purchase_cents'), default=0))
        max_disc = _parse_int(data.get('max_discount_cents'), allow_none=True)
        max_red = _parse_int(data.get('max_redemptions'), allow_none=True)
        if max_red is None:
            max_red = 1
        if max_red < 1:
            return jsonify({'success': False, 'error': 'max_redemptions must be at least 1.'}), 400
        per_user = max(1, _parse_int(data.get('per_user_limit'), default=1))
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'Numeric promo fields must be valid integers.'}), 400
    if dval <= 0 or (dtype == 'percent' and dval > 100):
        return jsonify({'success': False, 'error': 'Invalid discount value.'}), 400

    p = PromoCode(
        code=code,
        description=str(data.get('description') or '')[:255],
        campaign_name=str(data.get('campaign_name') or '')[:128],
        discount_type=dtype,
        discount_value=dval,
        currency=str(data.get('currency') or 'INR').upper()[:8],
        applicable_plans_json=json.dumps([x for x in (data.get('applicable_plans') or ['pro', 'premium']) if x in ('pro', 'premium')]),
        min_purchase_cents=min_pur,
        max_discount_cents=max_disc,
        starts_at=_parse_iso(data.get('starts_at')),
        expires_at=_parse_iso(data.get('expires_at')),
        max_redemptions=max_red,
        per_user_limit=per_user,
        one_time_use=bool(data.get('one_time_use', True)),
        allow_stacking=False,
        restricted_user_ids_json=json.dumps(data.get('restricted_user_ids') or []),
        is_active=bool(data.get('is_active', True)),
        created_by_email=owner.email,
    )
    db.session.add(p)
    db.session.commit()
    log_audit('ADMIN_PROMO_CREATED', user_id=owner.id, actor_email=owner.email,
              resource_type='promo_code', resource_id=p.code, new_value=serialize_promo(p))
    return jsonify({'success': True, 'promo': serialize_promo(p)}), 201


@admin_bp.route('/admin/promos/<int:promo_id>', methods=['PUT'])
@require_admin
@require_recent_auth(15)
@csrf_protect
@rate_limit(30, 60, 'admin_mut')
def api_admin_update_promo(promo_id):
    owner = get_authenticated_user()
    p = db.session.get(PromoCode, promo_id)
    if not p:
        return jsonify({'success': False, 'error': 'Promo code not found.'}), 404
    prev = serialize_promo(p)
    data = get_json_dict()
    if 'description' in data:
        p.description = str(data['description'])[:255]
    if 'is_active' in data:
        p.is_active = bool(data['is_active'])
    if 'expires_at' in data:
        p.expires_at = _parse_iso(data.get('expires_at'))
    if 'max_redemptions' in data:
        try:
            p.max_redemptions = _parse_int(data.get('max_redemptions'), allow_none=True)
        except (TypeError, ValueError):
            return jsonify({'success': False, 'error': 'max_redemptions must be an integer or null.'}), 400
    db.session.commit()
    log_audit('ADMIN_PROMO_UPDATED', user_id=owner.id, actor_email=owner.email,
              resource_type='promo_code', resource_id=p.code, previous_value=prev, new_value=serialize_promo(p))
    return jsonify({'success': True, 'promo': serialize_promo(p)})


@admin_bp.route('/admin/promos/<int:promo_id>/toggle', methods=['POST'])
@require_admin
@require_recent_auth(15)
@csrf_protect
@rate_limit(30, 60, 'admin_mut')
def api_admin_toggle_promo(promo_id):
    owner = get_authenticated_user()
    p = db.session.get(PromoCode, promo_id)
    if not p:
        return jsonify({'success': False, 'error': 'Promo code not found.'}), 404
    p.is_active = not bool(p.is_active)
    db.session.commit()
    log_audit('ADMIN_PROMO_TOGGLED', user_id=owner.id, actor_email=owner.email,
              resource_type='promo_code', resource_id=p.code, new_value={'is_active': p.is_active})
    return jsonify({'success': True, 'promo': serialize_promo(p)})


@admin_bp.route('/admin/promos/<int:promo_id>/redemptions', methods=['GET'])
@require_admin
@rate_limit(60, 60, 'admin_api')
def api_admin_promo_redemptions(promo_id):
    reds = PromoRedemption.query.filter_by(promo_code_id=promo_id).order_by(PromoRedemption.redeemed_at.desc()).all()
    return jsonify({
        'success': True,
        'redemptions': [
            {
                'id': r.id,
                'payment_uid': r.payment_uid,
                'plan_id': r.plan_id,
                'currency': r.currency,
                'discount_amount': round_money(to_decimal(r.discount_amount_cents) / Decimal('100'), 2),
                'net_amount': round_money(to_decimal(r.net_amount_cents) / Decimal('100'), 2),
                'redeemed_at': r.redeemed_at.isoformat() if r.redeemed_at else None,
            }
            for r in reds
        ],
    })


# =============================================================================
# 5. Payments & Official Refunds
# =============================================================================

@admin_bp.route('/admin/payments', methods=['GET'])
@require_admin
@rate_limit(120, 60, 'admin_api')
def api_admin_payments():
    q = Payment.query
    status_f = (request.args.get('status') or '').strip().lower()
    provider_f = (request.args.get('provider') or '').strip().lower()
    plan_f = (request.args.get('plan') or '').strip().lower()
    if status_f:
        q = q.filter(Payment.status == status_f)
    if provider_f:
        q = q.filter(Payment.provider == provider_f)
    if plan_f:
        q = q.filter(Payment.plan_id == plan_f)
    rows = q.order_by(Payment.created_at.desc()).limit(200).all()
    return jsonify({
        'success': True,
        'payments': [
            {
                'payment_uid': p.payment_uid,
                'subscription_id': p.subscription_id,
                'invoice_number': p.invoice_number,
                'plan_id': p.plan_id,
                'amount': round_money(to_decimal(p.amount_cents) / Decimal('100'), 2),
                'discount': round_money(to_decimal(p.discount_cents or 0) / Decimal('100'), 2),
                'refunded': round_money(to_decimal(p.refunded_amount_cents or 0) / Decimal('100'), 2),
                'currency': p.currency,
                'status': p.status,
                'refund_status': p.refund_status or 'none',
                'provider': p.provider,
                'payment_method_category': p.payment_method_category,
                'provider_payment_id': p.provider_payment_id,
                'failure_reason': p.failure_reason,
                'created_at': p.created_at.isoformat() if p.created_at else None,
            }
            for p in rows
        ],
    })


@admin_bp.route('/admin/payments/<payment_uid>', methods=['GET'])
@require_admin
@rate_limit(60, 60, 'admin_api')
def api_admin_payment_detail(payment_uid):
    p = Payment.query.filter_by(payment_uid=payment_uid).first()
    if not p:
        return jsonify({'success': False, 'error': 'Payment not found.'}), 404
    return jsonify({
        'success': True,
        'payment': {
            'payment_uid': p.payment_uid,
            'subscription_id': p.subscription_id,
            'invoice_number': p.invoice_number,
            'plan_id': p.plan_id,
            'amount_cents': p.amount_cents,
            'discount_cents': p.discount_cents or 0,
            'refunded_amount_cents': p.refunded_amount_cents or 0,
            'currency': p.currency,
            'status': p.status,
            'refund_status': p.refund_status or 'none',
            'provider': p.provider,
            'provider_order_id': p.provider_order_id,
            'provider_payment_id': p.provider_payment_id,
            'provider_refund_id': p.provider_refund_id,
            'failure_reason': p.failure_reason,
            'created_at': p.created_at.isoformat() if p.created_at else None,
            'refunded_at': p.refunded_at.isoformat() if p.refunded_at else None,
        },
    })


@admin_bp.route('/admin/payments/<payment_uid>/refund', methods=['POST'])
@require_admin
@require_recent_auth(15)
@csrf_protect
@rate_limit(10, 60, 'admin_mut')
def api_admin_refund_payment(payment_uid):
    owner = get_authenticated_user()
    data = get_json_dict()
    if not data.get('confirm'):
        return jsonify({'success': False, 'error': 'Explicit owner confirmation is required to initiate a refund.'}), 400
    p = Payment.query.filter_by(payment_uid=payment_uid).first()
    if not p:
        return jsonify({'success': False, 'error': 'Payment not found.'}), 404
    try:
        amt_cents = _parse_int(data.get('amount_cents'), allow_none=True)
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'amount_cents must be a valid integer.'}), 400
    reason = str(data.get('reason') or 'Owner-initiated refund').strip()
    payload, status = PaymentService.initiate_refund(p, amt_cents, reason, owner)
    return jsonify(payload), status


# =============================================================================
# 6. Advertisements & Announcements Management
# =============================================================================

def _ser_campaign(c: AnnouncementCampaign) -> dict:
    ctr = round((c.clicks / c.impressions * 100.0), 2) if c.impressions else 0.0
    return {
        'campaign_uid': c.campaign_uid,
        'title': c.title,
        'body': c.body,
        'campaign_type': c.campaign_type,
        'image_url': c.image_url,
        'cta_label': c.cta_label,
        'cta_url': c.cta_url,
        'promo_code_id': c.promo_code_id,
        'target_segment': c.target_segment,
        'status': c.status,
        'starts_at': c.starts_at.isoformat() if c.starts_at else None,
        'ends_at': c.ends_at.isoformat() if c.ends_at else None,
        'impressions': int(c.impressions or 0),
        'clicks': int(c.clicks or 0),
        'ctr_pct': ctr,
        'created_at': c.created_at.isoformat() if c.created_at else None,
    }


@admin_bp.route('/admin/campaigns', methods=['GET'])
@require_admin
@rate_limit(60, 60, 'admin_api')
def api_admin_list_campaigns():
    rows = AnnouncementCampaign.query.order_by(AnnouncementCampaign.created_at.desc()).all()
    return jsonify({'success': True, 'campaigns': [_ser_campaign(c) for c in rows]})


@admin_bp.route('/admin/campaigns', methods=['POST'])
@require_admin
@csrf_protect
@rate_limit(30, 60, 'admin_mut')
def api_admin_create_campaign():
    owner = get_authenticated_user()
    data = get_json_dict()
    try:
        clean = AdminService.sanitize_campaign_payload(data)
    except ValueError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    status = str(data.get('status') or 'draft').lower()
    if status not in ('draft', 'scheduled', 'published', 'unpublished'):
        status = 'draft'
    try:
        promo_cid = _parse_int(data.get('promo_code_id'), allow_none=True)
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'promo_code_id must be a valid integer.'}), 400
    c = AnnouncementCampaign(
        campaign_uid=f"cmp_{secrets.token_hex(8)}",
        promo_code_id=promo_cid,
        status=status,
        starts_at=_parse_iso(data.get('starts_at')),
        ends_at=_parse_iso(data.get('ends_at')),
        created_by_email=owner.email,
        **clean,
    )
    db.session.add(c)
    db.session.commit()
    log_audit('ADMIN_CAMPAIGN_CREATED', user_id=owner.id, actor_email=owner.email,
              resource_type='campaign', resource_id=c.campaign_uid, new_value={'title': c.title, 'status': c.status})
    return jsonify({'success': True, 'campaign': _ser_campaign(c)}), 201


@admin_bp.route('/admin/campaigns/<campaign_uid>/status', methods=['POST'])
@require_admin
@csrf_protect
@rate_limit(30, 60, 'admin_mut')
def api_admin_campaign_status(campaign_uid):
    owner = get_authenticated_user()
    c = AnnouncementCampaign.query.filter_by(campaign_uid=campaign_uid).first()
    if not c:
        return jsonify({'success': False, 'error': 'Campaign not found.'}), 404
    new_status = str((get_json_dict()).get('status') or '').lower()
    if new_status not in ('draft', 'scheduled', 'published', 'unpublished'):
        return jsonify({'success': False, 'error': 'Invalid campaign status.'}), 400
    prev = c.status
    c.status = new_status
    db.session.commit()
    log_audit('ADMIN_CAMPAIGN_STATUS_UPDATED', user_id=owner.id, actor_email=owner.email,
              resource_type='campaign', resource_id=c.campaign_uid, previous_value={'status': prev}, new_value={'status': new_status})
    return jsonify({'success': True, 'campaign': _ser_campaign(c)})


@admin_bp.route('/admin/campaigns/<campaign_uid>', methods=['DELETE'])
@require_admin
@csrf_protect
@rate_limit(30, 60, 'admin_mut')
def api_admin_delete_campaign(campaign_uid):
    owner = get_authenticated_user()
    c = AnnouncementCampaign.query.filter_by(campaign_uid=campaign_uid).first()
    if not c:
        return jsonify({'success': False, 'error': 'Campaign not found.'}), 404
    db.session.delete(c)
    db.session.commit()
    log_audit('ADMIN_CAMPAIGN_DELETED', user_id=owner.id, actor_email=owner.email,
              resource_type='campaign', resource_id=campaign_uid)
    return jsonify({'success': True})


# =============================================================================
# 7. Immutable Audit Logs (Read-Only!)
# =============================================================================

@admin_bp.route('/admin/audit-logs', methods=['GET'])
@require_admin
@rate_limit(60, 60, 'admin_api')
def api_admin_audit_logs():
    owner = get_authenticated_user()
    try:
        limit = max(1, min(200, int(request.args.get('limit', 100))))
    except (TypeError, ValueError):
        limit = 100
    action_f = (request.args.get('action') or '').strip().upper()
    q = AuditLog.query
    if action_f:
        q = q.filter(AuditLog.action == action_f)
    logs = q.order_by(AuditLog.created_at.desc()).limit(limit).all()
    log_audit('ADMIN_AUDIT_LOG_ACCESSED', user_id=owner.id, actor_email=owner.email,
              resource_type='audit_log', details={'filter': action_f, 'returned': len(logs)})
    return jsonify({
        'success': True,
        'logs': [
            {
                'id': l.id,
                'actor_email': l.actor_email,
                'action': l.action,
                'resource_type': l.resource_type,
                'resource_id': l.resource_id,
                'reason': l.reason,
                'previous_value': l.previous_value_json,
                'new_value': l.new_value_json,
                'status': l.status or 'success',
                'request_id': l.request_id,
                'details': l.details_json,
                'ip_address': l.ip_address,
                'created_at': l.created_at.isoformat() if l.created_at else None,
            }
            for l in logs
        ],
    })


@admin_bp.route('/admin/audit-logs', methods=['PUT', 'PATCH', 'DELETE'])
@admin_bp.route('/admin/audit-logs/<int:log_id>', methods=['PUT', 'PATCH', 'DELETE'])
@require_admin
def api_admin_audit_immutable(log_id=None):
    return jsonify({'success': False, 'error': 'Admin audit logs are immutable and cannot be modified or deleted.'}), 405


# =============================================================================
# 8. Private Temporary Exports (CSV / PDF, 24h TTL)
# =============================================================================

@admin_bp.route('/admin/exports', methods=['GET'])
@require_admin
@rate_limit(60, 60, 'admin_api')
def api_admin_list_exports():
    rows = AdminExportArtifact.query.filter(AdminExportArtifact.deleted_at.is_(None)).order_by(AdminExportArtifact.created_at.desc()).all()
    return jsonify({
        'success': True,
        'exports': [
            {
                'export_uid': e.export_uid,
                'report_type': e.report_type,
                'file_format': e.file_format,
                'row_count': e.row_count,
                'size_bytes': e.size_bytes,
                'download_count': e.download_count,
                'expires_at': e.expires_at.isoformat() if e.expires_at else None,
                'created_at': e.created_at.isoformat() if e.created_at else None,
                'download_url': f'/api/admin/exports/{e.export_uid}/download',
            }
            for e in rows
        ],
    })


@admin_bp.route('/admin/exports', methods=['POST'])
@require_admin
@csrf_protect
@rate_limit(20, 60, 'admin_mut')
def api_admin_create_export():
    owner = get_authenticated_user()
    data = get_json_dict()
    payload, status = RetentionService.create_admin_export(
        report_type=str(data.get('report_type') or ''),
        file_format=str(data.get('file_format') or 'csv'),
        admin_user=owner,
    )
    return jsonify(payload), status


@admin_bp.route('/admin/exports/<export_uid>/download', methods=['GET'])
@require_admin
@rate_limit(60, 60, 'admin_api')
def api_admin_download_export(export_uid):
    owner = get_authenticated_user()
    art = AdminExportArtifact.query.filter_by(export_uid=export_uid).first()
    if not art or art.deleted_at is not None:
        return jsonify({'success': False, 'error': 'Export not found or expired.'}), 404
    exp = art.expires_at.replace(tzinfo=timezone.utc) if art.expires_at.tzinfo is None else art.expires_at
    if exp <= datetime.now(timezone.utc) or not os.path.isfile(art.file_path):
        return jsonify({'success': False, 'error': 'Export has expired.'}), 410
    art.download_count = int(art.download_count or 0) + 1
    db.session.commit()
    log_audit('ADMIN_EXPORT_DOWNLOADED', user_id=owner.id, actor_email=owner.email,
              resource_type='admin_export', resource_id=export_uid)
    import io
    with open(art.file_path, 'rb') as f:
        buf = io.BytesIO(f.read())
    buf.seek(0)
    mime = 'text/csv' if art.file_format == 'csv' else 'application/pdf'
    return send_file(buf, mimetype=mime, as_attachment=True, download_name=f'rupees_{art.report_type}_{art.export_uid}.{art.file_format}')


# =============================================================================
# 9. Data Retention, Legal Holds & Backups
# =============================================================================

@admin_bp.route('/admin/retention', methods=['GET'])
@require_admin
@rate_limit(60, 60, 'admin_api')
def api_admin_retention():
    return jsonify({'success': True, **RetentionService.get_retention_overview()})


@admin_bp.route('/admin/retention/policies/<category>', methods=['PUT'])
@require_admin
@require_recent_auth(15)
@csrf_protect
@rate_limit(20, 60, 'admin_mut')
def api_admin_update_retention(category):
    owner = get_authenticated_user()
    data = get_json_dict()
    if not data.get('confirm'):
        return jsonify({'success': False, 'error': 'Explicit confirmation required to change a retention policy.'}), 400
    payload, status = RetentionService.update_policy(
        category=category,
        retention_days=data.get('retention_days'),
        admin_user=owner,
        reason=str(data.get('reason') or 'Owner retention adjustment'),
    )
    return jsonify(payload), status


@admin_bp.route('/admin/retention/cleanup', methods=['POST'])
@require_admin
@require_recent_auth(15)
@csrf_protect
@rate_limit(10, 60, 'admin_mut')
def api_admin_run_cleanup():
    owner = get_authenticated_user()
    data = get_json_dict()
    if not data.get('confirm'):
        return jsonify({'success': False, 'error': 'Explicit confirmation required to trigger retention cleanup.'}), 400
    return jsonify(RetentionService.run_retention_cleanup(triggered_by=owner.email))


@admin_bp.route('/admin/retention/legal-holds', methods=['GET'])
@require_admin
@rate_limit(60, 60, 'admin_api')
def api_admin_list_legal_holds():
    holds = LegalHold.query.order_by(LegalHold.created_at.desc()).all()
    return jsonify({
        'success': True,
        'legal_holds': [
            {
                'hold_uid': h.hold_uid,
                'category': h.category,
                'record_ref': h.record_ref,
                'reason': h.reason,
                'responsible_owner': h.responsible_owner,
                'review_date': h.review_date,
                'release_condition': h.release_condition,
                'status': h.status,
                'created_at': h.created_at.isoformat() if h.created_at else None,
                'released_at': h.released_at.isoformat() if h.released_at else None,
            }
            for h in holds
        ],
    })


@admin_bp.route('/admin/retention/legal-holds', methods=['POST'])
@require_admin
@require_recent_auth(15)
@csrf_protect
@rate_limit(20, 60, 'admin_mut')
def api_admin_create_legal_hold():
    owner = get_authenticated_user()
    data = get_json_dict()
    reason = str(data.get('reason') or '').strip()
    cat = str(data.get('category') or '').strip()
    if not cat or len(reason) < 5:
        return jsonify({'success': False, 'error': 'Category and documented reason are required.'}), 400
    hold = LegalHold(
        hold_uid=f"hold_{secrets.token_hex(6)}",
        category=cat,
        record_ref=str(data.get('record_ref') or '').strip() or None,
        reason=reason[:500],
        responsible_owner=owner.email,
        review_date=str(data.get('review_date') or '')[:10] or None,
        release_condition=str(data.get('release_condition') or '')[:255],
        status='active',
    )
    db.session.add(hold)
    db.session.commit()
    log_audit('LEGAL_HOLD_CREATED', user_id=owner.id, actor_email=owner.email,
              resource_type='legal_hold', resource_id=hold.hold_uid, reason=reason, new_value={'category': cat})
    return jsonify({'success': True, 'hold_uid': hold.hold_uid}), 201


@admin_bp.route('/admin/retention/legal-holds/<hold_uid>/release', methods=['POST'])
@require_admin
@require_recent_auth(15)
@csrf_protect
@rate_limit(20, 60, 'admin_mut')
def api_admin_release_legal_hold(hold_uid):
    owner = get_authenticated_user()
    hold = LegalHold.query.filter_by(hold_uid=hold_uid).first()
    if not hold:
        return jsonify({'success': False, 'error': 'Legal hold not found.'}), 404
    hold.status = 'released'
    hold.released_at = datetime.now(timezone.utc)
    db.session.commit()
    log_audit('LEGAL_HOLD_RELEASED', user_id=owner.id, actor_email=owner.email,
              resource_type='legal_hold', resource_id=hold_uid)
    return jsonify({'success': True, 'status': 'released'})


@admin_bp.route('/admin/retention/backups', methods=['GET'])
@require_admin
@rate_limit(60, 60, 'admin_api')
def api_admin_list_backups():
    rows = BackupRecord.query.order_by(BackupRecord.created_at.desc()).all()
    return jsonify({
        'success': True,
        'backups': [
            {
                'backup_uid': b.backup_uid,
                'storage_location': b.storage_location,
                'encrypted': bool(b.encrypted),
                'size_bytes': b.size_bytes,
                'status': b.status,
                'created_at': b.created_at.isoformat() if b.created_at else None,
                'expires_at': b.expires_at.isoformat() if b.expires_at else None,
            }
            for b in rows
        ],
    })


@admin_bp.route('/admin/retention/backups', methods=['POST'])
@require_admin
@csrf_protect
@rate_limit(20, 60, 'admin_mut')
def api_admin_register_backup():
    owner = get_authenticated_user()
    data = get_json_dict()
    try:
        size_bytes = max(0, _parse_int(data.get('size_bytes'), default=0))
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'size_bytes must be a valid integer.'}), 400
    days = int(current_app.config.get('BACKUP_RETENTION_DAYS', 35))
    now = datetime.now(timezone.utc)
    b = BackupRecord(
        backup_uid=f"bkp_{secrets.token_hex(6)}",
        storage_location=str(data.get('storage_location') or 'managed_provider')[:255],
        encrypted=bool(data.get('encrypted', True)),
        size_bytes=size_bytes,
        status='active',
        created_at=now,
        expires_at=now + timedelta(days=days),
    )
    db.session.add(b)
    db.session.commit()
    log_audit('BACKUP_RECORDED', user_id=owner.id, actor_email=owner.email,
              resource_type='backup', resource_id=b.backup_uid)
    return jsonify({'success': True, 'backup_uid': b.backup_uid, 'expires_at': b.expires_at.isoformat()}), 201


# =============================================================================
# 10. Owner Settings
# =============================================================================

@admin_bp.route('/admin/settings', methods=['GET'])
@require_admin
@rate_limit(60, 60, 'admin_api')
def api_admin_get_settings():
    owner = get_authenticated_user()
    pref = AdminPreference.query.filter_by(owner_user_id=owner.id).first()
    if not pref:
        pref = AdminPreference(owner_user_id=owner.id)
        db.session.add(pref)
        db.session.commit()
    _, owner_uid_pinned = get_owner_identity()
    return jsonify({
        'success': True,
        'owner': {
            'public_id': owner.public_id,
            'username': owner.username,
            'email': owner.email,
            'mfa_enabled': bool(owner.mfa_enabled),
            'owner_uid_pinned': bool(owner_uid_pinned),
        },
        'preferences': {
            'default_date_range': pref.default_date_range,
            'export_format': pref.export_format,
            'security_notifications': bool(pref.security_notifications),
            'activity_alerts': bool(pref.activity_alerts),
            'widgets': json.loads(pref.widgets_json or '[]'),
        },
    })


@admin_bp.route('/admin/settings', methods=['PUT'])
@require_admin
@csrf_protect
@rate_limit(20, 60, 'admin_mut')
def api_admin_update_settings():
    owner = get_authenticated_user()
    pref = AdminPreference.query.filter_by(owner_user_id=owner.id).first()
    if not pref:
        pref = AdminPreference(owner_user_id=owner.id)
        db.session.add(pref)
    data = get_json_dict()
    if data.get('default_date_range') in ('today', '7d', '30d', '90d', 'year'):
        pref.default_date_range = data['default_date_range']
    if data.get('export_format') in ('csv', 'pdf'):
        pref.export_format = data['export_format']
    if 'security_notifications' in data:
        pref.security_notifications = bool(data['security_notifications'])
    if 'activity_alerts' in data:
        pref.activity_alerts = bool(data['activity_alerts'])
    if isinstance(data.get('widgets'), list):
        pref.widgets_json = json.dumps([str(w)[:32] for w in data['widgets'][:10]])
    db.session.commit()
    log_audit('ADMIN_SETTINGS_UPDATED', user_id=owner.id, actor_email=owner.email,
              resource_type='admin_preference', resource_id=str(pref.id))
    return jsonify({'success': True})


@admin_bp.route('/admin/access-grants', methods=['GET'])
@require_admin
def api_admin_list_access_grants():
    actor = get_authenticated_user()
    rows = (
        AdminEmailGrant.query
        .filter_by(is_active=True)
        .order_by(AdminEmailGrant.created_at.desc())
        .all()
    )
    return jsonify({
        'success': True,
        'is_primary_owner': EntitlementService.is_primary_owner(actor),
        'admin_emails': [
            {'email': r.email, 'created_at': r.created_at.isoformat() if r.created_at else ''}
            for r in rows if r.grant_type == 'admin'
        ],
        'free_premium_emails': [
            {'email': r.email, 'created_at': r.created_at.isoformat() if r.created_at else ''}
            for r in rows if r.grant_type == 'free_premium'
        ],
    })


@admin_bp.route('/admin/access-grants', methods=['POST'])
@require_admin
@require_recent_auth(15)
@csrf_protect
@rate_limit(30, 60, 'admin_mut')
def api_admin_create_access_grant():
    actor = get_authenticated_user()
    data = get_json_dict()
    email = str(data.get('email') or '').strip().lower()
    grant_type = str(data.get('grant_type') or '').strip().lower()
    if '@' not in email or '.' not in email.split('@')[-1]:
        return jsonify({'success': False, 'error': 'Enter a valid email address.'}), 400
    if grant_type not in ('admin', 'free_premium'):
        return jsonify({'success': False, 'error': 'grant_type must be admin or free_premium.'}), 400
    if grant_type == 'admin' and not EntitlementService.is_primary_owner(actor):
        return jsonify({'success': False, 'error': 'Only the primary owner can grant admin access.'}), 403

    grant = AdminEmailGrant.query.filter_by(email=email, grant_type=grant_type).first()
    if grant:
        grant.is_active = True
        grant.granted_by_user_id = actor.id
    else:
        grant = AdminEmailGrant(
            email=email,
            grant_type=grant_type,
            granted_by_user_id=actor.id,
            is_active=True,
        )
        db.session.add(grant)

    target = User.query.filter(db.func.lower(User.email) == email).first()
    if target:
        if grant_type == 'admin':
            admin_role = Role.query.filter_by(name='admin').first()
            if admin_role:
                target.role_id = admin_role.id
        else:
            SubscriptionService.activate_paid_plan(
                target, 'premium', 'admin_grant', f'adm_free_{actor.public_id}'
            )

    db.session.commit()
    log_audit(
        'ADMIN_EMAIL_GRANT_CREATED',
        user_id=actor.id,
        actor_email=actor.email,
        resource_type='admin_email_grant',
        resource_id=email,
        details={'email': email, 'grant_type': grant_type, 'existing_user': bool(target)},
    )
    return jsonify({'success': True, 'email': email, 'grant_type': grant_type, 'existing_user': bool(target)})


@admin_bp.route('/admin/access-grants/revoke', methods=['POST'])
@require_admin
@require_recent_auth(15)
@csrf_protect
@rate_limit(30, 60, 'admin_mut')
def api_admin_revoke_access_grant():
    actor = get_authenticated_user()
    data = get_json_dict()
    email = str(data.get('email') or '').strip().lower()
    grant_type = str(data.get('grant_type') or '').strip().lower()
    owner_email, _ = get_owner_identity()
    if grant_type == 'admin' and email == owner_email:
        return jsonify({'success': False, 'error': 'Cannot revoke primary owner admin access.'}), 400
    if grant_type == 'admin' and not EntitlementService.is_primary_owner(actor):
        return jsonify({'success': False, 'error': 'Only the primary owner can revoke admin access.'}), 403

    grant = AdminEmailGrant.query.filter_by(email=email, grant_type=grant_type, is_active=True).first()
    if not grant:
        return jsonify({'success': False, 'error': 'Active grant not found.'}), 404
    grant.is_active = False

    target = User.query.filter(db.func.lower(User.email) == email).first()
    if target:
        if grant_type == 'admin':
            user_role = Role.query.filter_by(name='user').first()
            if user_role:
                target.role_id = user_role.id
        elif grant_type == 'free_premium':
            SubscriptionService.activate_free_plan(target, reason='admin_grant_revoked')

    db.session.commit()
    log_audit(
        'ADMIN_EMAIL_GRANT_REVOKED',
        user_id=actor.id,
        actor_email=actor.email,
        resource_type='admin_email_grant',
        resource_id=email,
        details={'email': email, 'grant_type': grant_type},
    )
    return jsonify({'success': True})
