"""Centralized server-side feature entitlement and RBAC service"""
import threading
import time
from datetime import datetime, timedelta, timezone
from functools import wraps
from flask import current_app, g, has_app_context, jsonify, request, session
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload

from core.security import decode_access_token
from db.database import db
from db.migrations import FEATURE_MATRIX
from db.models import AdminEmailGrant, FeatureEntitlement, User, UserSession, UserSubscription

ALL_FEATURES = list(FEATURE_MATRIX['free'].keys())

_FEATURE_CACHE_TTL_SECONDS = 60.0
_feature_cache_lock = threading.Lock()
_feature_cache: dict[tuple[str, str], tuple[float, dict[str, bool]]] = {}


def clear_feature_entitlement_cache() -> None:
    """Clear cached static plan-feature matrix entries."""
    with _feature_cache_lock:
        _feature_cache.clear()


def _get_plan_features(plan_id: str) -> dict[str, bool]:
    """Return plan->feature map using a short-lived TTL cache scoped by DB URL."""
    db_key = str(db.engine.url)
    cache_key = (db_key, plan_id)
    now = time.monotonic()
    with _feature_cache_lock:
        cached = _feature_cache.get(cache_key)
        if cached and cached[0] > now:
            return cached[1]

    rows = FeatureEntitlement.query.filter_by(plan_id=plan_id).all()
    features = {row.feature_key: bool(row.enabled) for row in rows}
    for key in ALL_FEATURES:
        features.setdefault(key, FEATURE_MATRIX.get(plan_id, {}).get(key, False))

    with _feature_cache_lock:
        _feature_cache[cache_key] = (now + _FEATURE_CACHE_TTL_SECONDS, features)
    return features


def get_owner_identity() -> tuple[str, str]:
    """Return normalized (owner_email, owner_user_id) strictly from server-side config."""
    if has_app_context():
        owner_email = (
            current_app.config.get('OWNER_EMAIL')
            or current_app.config.get('ADMIN_EMAIL')
            or ''
        ).strip().lower()
        owner_uid = (current_app.config.get('OWNER_USER_ID') or '').strip()
    else:
        owner_email = ''
        owner_uid = ''
    return owner_email, owner_uid


def get_configured_admin_emails() -> set[str]:
    """Return the single configured owner email set (never multiple admins)."""
    owner_email, _ = get_owner_identity()
    return {owner_email} if owner_email else set()


class EntitlementService:
    """Authoritative backend entitlement resolution."""

    @staticmethod
    def is_primary_owner(user: User | None) -> bool:
        """Strict single-owner check matching configured OWNER_EMAIL (and OWNER_USER_ID if pinned)."""
        if not user or not bool(getattr(user, 'is_active', False)):
            return False
        owner_email, owner_uid = get_owner_identity()
        if not owner_email:
            return False
        user_email = (user.email or '').strip().lower()
        if user_email != owner_email:
            return False
        if owner_uid and (user.public_id or '').strip() != owner_uid:
            return False
        return True

    @staticmethod
    def is_admin_user(user: User | None) -> bool:
        """True for the primary owner OR an active account explicitly granted admin via AdminEmailGrant."""
        if not user or not bool(getattr(user, 'is_active', False)):
            return False
        if EntitlementService.is_primary_owner(user):
            return True
        user_email = (user.email or '').strip().lower()
        if not user_email:
            return False
        grant = AdminEmailGrant.query.filter_by(
            email=user_email,
            grant_type='admin',
            is_active=True,
        ).first()
        return grant is not None

    @staticmethod
    def get_active_subscription(user: User, create_fallback_if_missing: bool = True) -> tuple[UserSubscription | None, str | None]:
        """Return (active subscription, optional expiry notice), applying Free fallback when paid plans lapse."""
        sub = (
            UserSubscription.query
            .filter_by(user_id=user.id)
            .order_by(UserSubscription.updated_at.desc(), UserSubscription.id.desc())
            .first()
        )
        now = datetime.now(timezone.utc)
        user_email = (user.email or '').strip().lower()
        free_grant = (
            AdminEmailGrant.query.filter_by(email=user_email, grant_type='free_premium', is_active=True).first()
            if user_email else None
        )
        if free_grant and (not sub or sub.plan_id != 'premium' or sub.status != 'active'):
            if sub and sub.status == 'active' and sub.plan_id != 'premium':
                sub.status = 'expired'
                db.session.flush()
            granted_sub = UserSubscription(
                subscription_id=f"sub_adm_free_{user.id}_{int(now.timestamp())}",
                user_id=user.id,
                plan_id='premium',
                status='active',
                billing_cycle='monthly',
                payment_status='admin_grant',
                payment_provider='admin_grant',
            )
            db.session.add(granted_sub)
            try:
                db.session.commit()
            except IntegrityError:
                db.session.rollback()
            return granted_sub, None

        if not sub:
            if not create_fallback_if_missing:
                return None, None
            sub = UserSubscription(
                subscription_id=f"sub_free_{user.id}",
                user_id=user.id,
                plan_id='free',
                status='active',
                billing_cycle='monthly',
                payment_status='free',
                payment_provider='none',
            )
            db.session.add(sub)
            try:
                db.session.commit()
            except IntegrityError:
                db.session.rollback()
                sub = (
                    UserSubscription.query
                    .filter_by(user_id=user.id)
                    .order_by(UserSubscription.updated_at.desc(), UserSubscription.id.desc())
                    .first()
                )
            return sub, None

        if sub.plan_id != 'free' and sub.renewal_date:
            renewal_dt = sub.renewal_date
            if renewal_dt.tzinfo is None:
                renewal_dt = renewal_dt.replace(tzinfo=timezone.utc)
            if renewal_dt < now and (sub.cancel_at_period_end or sub.status in ('active', 'cancelled', 'past_due')):
                old_plan = sub.plan_id
                sub.status = 'expired'
                db.session.flush()
                fallback = UserSubscription(
                    subscription_id=f"sub_free_{user.id}_{int(now.timestamp())}",
                    user_id=user.id,
                    plan_id='free',
                    status='active',
                    billing_cycle='monthly',
                    payment_status='free',
                    payment_provider='none',
                )
                db.session.add(fallback)
                db.session.commit()
                return fallback, f'Your {old_plan.title()} subscription has ended and reverted to the Free plan.'

        if sub.status in ('expired', 'failed', 'cancelled') and sub.plan_id != 'free':
            old_plan = sub.plan_id
            fallback = UserSubscription(
                subscription_id=f"sub_free_{user.id}_{int(now.timestamp())}",
                user_id=user.id,
                plan_id='free',
                status='active',
                billing_cycle='monthly',
                payment_status='free',
                payment_provider='none',
            )
            db.session.add(fallback)
            db.session.commit()
            return fallback, f'Your {old_plan.title()} subscription is inactive; Free plan is active.'

        return sub, None

    @classmethod
    def resolve_user_entitlements(cls, user: User) -> dict:
        is_admin = cls.is_admin_user(user)
        plan_selected = bool(user.plan_selection_completed) or is_admin

        if not plan_selected:
            return {
                'is_admin': False,
                'role': user.role.name if user.role else 'user',
                'plan_selection_completed': False,
                'plan_id': 'pending',
                'subscription_plan_id': 'pending',
                'subscription_status': 'pending_selection',
                'subscription_notice': None,
                'subscription': None,
                'features': {key: False for key in ALL_FEATURES},
            }

        sub, notice = cls.get_active_subscription(user, create_fallback_if_missing=True)
        effective_plan = 'premium' if is_admin else (sub.plan_id if sub and sub.status == 'active' else 'free')

        features = dict(_get_plan_features(effective_plan))

        if is_admin:
            features = {key: True for key in ALL_FEATURES}

        return {
            'is_admin': is_admin,
            'role': 'admin' if is_admin else (user.role.name if user.role else 'user'),
            'plan_selection_completed': True,
            'plan_id': effective_plan,
            'subscription_plan_id': sub.plan_id if sub else 'free',
            'subscription_status': 'unlimited' if is_admin else (sub.status if sub else 'active'),
            'subscription_notice': notice,
            'subscription': {
                'subscription_id': sub.subscription_id,
                'plan_id': sub.plan_id,
                'status': sub.status,
                'billing_cycle': sub.billing_cycle,
                'start_date': sub.start_date.isoformat() if sub.start_date else None,
                'renewal_date': sub.renewal_date.isoformat() if sub.renewal_date else None,
                'payment_status': sub.payment_status,
                'payment_provider': sub.payment_provider,
                'cancel_at_period_end': bool(sub.cancel_at_period_end),
            } if sub else None,
            'features': features,
        }

    @classmethod
    def has_feature(cls, user: User, feature_key: str) -> bool:
        ent = cls.resolve_user_entitlements(user)
        if ent['is_admin']:
            return True
        if not ent['plan_selection_completed']:
            return False
        return bool(ent['features'].get(feature_key, False))


def get_authenticated_user() -> User | None:
    if hasattr(g, 'current_user') and g.current_user is not None:
        return g.current_user

    # 1. Check HttpOnly JWT cookie or Authorization: Bearer token first
    auth_hdr = request.headers.get('Authorization', '') if request else ''
    raw_jwt = ''
    from_bearer = False
    if auth_hdr.startswith('Bearer '):
        raw_jwt = auth_hdr[7:].strip()
        from_bearer = True
    elif request:
        raw_jwt = request.cookies.get('rf_access_token', '')

    if raw_jwt:
        claims = decode_access_token(raw_jwt)
        if claims:
            sess_uid = claims.get('sid')
            uid = claims.get('uid')
            if not sess_uid or not uid:
                return None
            row = (
                db.session.query(User, UserSession)
                .options(joinedload(User.role))
                .join(UserSession, UserSession.user_id == User.id)
                .filter(User.id == uid, UserSession.session_uid == sess_uid)
                .first()
            )
            now = datetime.now(timezone.utc)
            if row:
                user, user_sess = row
                if (
                    user.is_active
                    and int(user.session_version or 1) == int(claims.get('sv') or 0)
                    and user_sess.revoked_at is None
                    and ((user_sess.expires_at.replace(tzinfo=timezone.utc) if user_sess.expires_at.tzinfo is None else user_sess.expires_at) > now)
                ):
                    g.current_user = user
                    g.current_session = user_sess
                    g.auth_claims = claims
                    return user
            return None
        if from_bearer:
            return None

    # 2. Fall back to signed Flask session while enforcing session_version & revocation
    db_uid = session.get('db_user_id')
    username = session.get('username')
    if not db_uid and not username:
        return None
    if db_uid:
        user = User.query.options(joinedload(User.role)).filter_by(id=db_uid).first()
    else:
        user = User.query.options(joinedload(User.role)).filter_by(username=username).first()
    if not user or not user.is_active:
        session.clear()
        return None

    sess_sv = session.get('session_version')
    if sess_sv is not None and int(sess_sv) != int(user.session_version or 1):
        session.clear()
        return None

    sess_uid = session.get('session_uid')
    if sess_uid:
        user_sess = UserSession.query.filter_by(session_uid=sess_uid, user_id=user.id).first()
        now = datetime.now(timezone.utc)
        if not user_sess or user_sess.revoked_at is not None:
            session.clear()
            return None
        exp = user_sess.expires_at.replace(tzinfo=timezone.utc) if user_sess.expires_at.tzinfo is None else user_sess.expires_at
        if exp <= now:
            session.clear()
            return None
        g.current_session = user_sess

    g.current_user = user
    return user


def has_recent_reauth(user: User, max_age_minutes: int = 15) -> bool:
    """Verify the user authenticated or reauthenticated within the recent window."""
    sess = getattr(g, 'current_session', None)
    ts = (sess.last_reauth_at if sess else None) or user.last_reauth_at or user.last_login
    if not ts:
        return False
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - ts) <= timedelta(minutes=max_age_minutes)


def require_recent_auth(max_age_minutes: int = 15):
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            user = get_authenticated_user()
            if not user:
                return jsonify({'success': False, 'error': 'Authentication required', 'code': 'UNAUTHORIZED'}), 401
            if not has_recent_reauth(user, max_age_minutes=max_age_minutes):
                return jsonify({
                    'success': False,
                    'error': 'Recent authentication required. Reauthenticate to continue.',
                    'code': 'REAUTH_REQUIRED',
                }), 403
            return fn(*args, **kwargs)
        return wrapper
    return decorator


def require_auth(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        user = get_authenticated_user()
        if not user:
            return jsonify({'success': False, 'error': 'Authentication required', 'code': 'UNAUTHORIZED'}), 401
        return fn(*args, **kwargs)
    return wrapper


def require_feature(feature_key: str, required_plan: str = 'pro'):
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            user = get_authenticated_user()
            if not user:
                return jsonify({'success': False, 'error': 'Authentication required', 'code': 'UNAUTHORIZED'}), 401
            if not user.plan_selection_completed and not EntitlementService.is_admin_user(user):
                return jsonify({
                    'success': False,
                    'error': 'Please select a subscription plan first.',
                    'code': 'PLAN_SELECTION_REQUIRED',
                    'redirect_url': '/pricing',
                }), 403
            if not EntitlementService.has_feature(user, feature_key):
                return jsonify({
                    'success': False,
                    'error': f'This feature requires the {required_plan.title()} plan.',
                    'code': 'SUBSCRIPTION_REQUIRED',
                    'feature': feature_key,
                    'required_plan': required_plan,
                }), 403
            return fn(*args, **kwargs)
        return wrapper
    return decorator


def require_admin(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        user = get_authenticated_user()
        if not user:
            return jsonify({'success': False, 'error': 'Authentication required', 'code': 'UNAUTHORIZED'}), 401
        if not EntitlementService.is_admin_user(user):
            return jsonify({'success': False, 'error': 'Administrator access required', 'code': 'ADMIN_REQUIRED'}), 403
        if user.mfa_enabled:
            sess = getattr(g, 'current_session', None)
            claims = getattr(g, 'auth_claims', None) or {}
            mfa_ok = bool(claims.get('mfa')) or bool(sess and sess.mfa_verified) or bool(session.get('mfa_verified'))
            if not mfa_ok:
                return jsonify({
                    'success': False,
                    'error': 'Administrator TOTP MFA verification is required.',
                    'code': 'MFA_REQUIRED',
                }), 403
        return fn(*args, **kwargs)
    return wrapper
