"""Centralized server-side feature entitlement and RBAC service"""
from datetime import datetime, timezone
from functools import wraps
from flask import current_app, g, has_app_context, jsonify, session

from db.database import db
from db.migrations import FEATURE_MATRIX
from db.models import FeatureEntitlement, Role, User, UserSubscription

ALL_FEATURES = list(FEATURE_MATRIX['free'].keys())


def get_configured_admin_emails() -> set[str]:
    emails = set()
    if has_app_context():
        primary = (current_app.config.get('ADMIN_EMAIL') or '').strip().lower()
        extra = (current_app.config.get('ADMIN_EMAILS') or '').strip()
    else:
        primary = 'ishurajgupta618@gamil.com'
        extra = ''
    if primary:
        emails.add(primary)
    for part in extra.split(','):
        if part.strip():
            emails.add(part.strip().lower())
    return emails


class EntitlementService:
    """Authoritative backend entitlement resolution."""

    @staticmethod
    def is_admin_user(user: User | None) -> bool:
        if not user:
            return False
        if user.role and user.role.name == 'admin':
            return True
        if (user.email or '').strip().lower() in get_configured_admin_emails():
            return True
        return False

    @staticmethod
    def get_active_subscription(user: User) -> UserSubscription:
        """Return current active subscription, expiring lapsed paid plans to Free safely."""
        sub = (
            UserSubscription.query
            .filter_by(user_id=user.id)
            .order_by(UserSubscription.updated_at.desc(), UserSubscription.id.desc())
            .first()
        )
        now = datetime.now(timezone.utc)

        if not sub:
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
            db.session.commit()
            return sub

        # Handle expired paid subscriptions or period-end cancellations
        if sub.plan_id != 'free' and sub.renewal_date:
            renewal_dt = sub.renewal_date
            if renewal_dt.tzinfo is None:
                renewal_dt = renewal_dt.replace(tzinfo=timezone.utc)
            if renewal_dt < now and (sub.cancel_at_period_end or sub.status in ('active', 'cancelled', 'past_due')):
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
                return fallback

        if sub.status in ('expired', 'failed') and sub.plan_id != 'free':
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
            return fallback

        return sub

    @classmethod
    def resolve_user_entitlements(cls, user: User) -> dict:
        is_admin = cls.is_admin_user(user)
        sub = cls.get_active_subscription(user)
        effective_plan = 'premium' if is_admin else (sub.plan_id if sub.status == 'active' else 'free')

        rows = FeatureEntitlement.query.filter_by(plan_id=effective_plan).all()
        features = {row.feature_key: bool(row.enabled) for row in rows}
        for key in ALL_FEATURES:
            features.setdefault(key, FEATURE_MATRIX.get(effective_plan, {}).get(key, False))

        if is_admin:
            features = {key: True for key in ALL_FEATURES}

        return {
            'is_admin': is_admin,
            'role': 'admin' if is_admin else (user.role.name if user.role else 'user'),
            'plan_id': effective_plan,
            'subscription_plan_id': sub.plan_id,
            'subscription_status': 'unlimited' if is_admin else sub.status,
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
            },
            'features': features,
        }

    @classmethod
    def has_feature(cls, user: User, feature_key: str) -> bool:
        ent = cls.resolve_user_entitlements(user)
        if ent['is_admin']:
            return True
        return bool(ent['features'].get(feature_key, False))


def get_authenticated_user() -> User | None:
    if hasattr(g, 'current_user') and g.current_user is not None:
        return g.current_user
    username = session.get('username')
    if not username:
        return None
    user = User.query.filter_by(username=username).first()
    if not user:
        session.clear()
        return None
    g.current_user = user
    return user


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
        return fn(*args, **kwargs)
    return wrapper
