"""Subscription lifecycle, billing history, and plan catalog service"""
import secrets
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from core.audit import log_audit
from core.finance_tracker import round_money, to_decimal
from db.database import db
from db.models import Payment, SubscriptionPlan, User, UserSubscription
from services.entitlement_service import EntitlementService


class SubscriptionService:
    """Manage user subscriptions across Free ($0), Pro ($6), and Premium ($19)."""

    @staticmethod
    def list_plans() -> list[dict]:
        plans = SubscriptionPlan.query.filter_by(is_active=True).order_by(SubscriptionPlan.price_usd.asc()).all()
        return [
            {
                'id': p.id,
                'name': p.name,
                'price_usd': p.price_usd,
                'price_inr_paise': p.price_inr_paise,
                'price_inr': round_money(to_decimal(p.price_inr_paise) / Decimal('100'), 2),
                'billing_cycle': p.billing_cycle,
                'description': p.description,
            }
            for p in plans
        ]

    @staticmethod
    def activate_free_plan(user: User, reason: str = 'user_selected') -> dict:
        now = datetime.now(timezone.utc)
        existing = UserSubscription.query.filter_by(user_id=user.id, status='active').all()
        for sub in existing:
            if sub.plan_id != 'free':
                sub.status = 'cancelled'
                sub.cancelled_at = now
        db.session.flush()

        current_free = UserSubscription.query.filter_by(user_id=user.id, plan_id='free', status='active').first()
        if not current_free:
            current_free = UserSubscription(
                subscription_id=f"sub_{secrets.token_hex(10)}",
                user_id=user.id,
                plan_id='free',
                status='active',
                billing_cycle='monthly',
                start_date=now,
                renewal_date=None,
                payment_status='free',
                payment_provider='none',
            )
            db.session.add(current_free)
        user.plan_selection_completed = True
        db.session.commit()

        log_audit('SUBSCRIPTION_FREE_ACTIVATED', user_id=user.id, actor_email=user.email,
                  resource_type='subscription', resource_id=current_free.subscription_id,
                  details={'reason': reason})
        return {
            'success': True,
            'redirect_url': '/dashboard',
            'entitlements': EntitlementService.resolve_user_entitlements(user),
        }

    @staticmethod
    def activate_paid_plan(user: User, plan_id: str, provider: str, provider_reference_id: str) -> UserSubscription:
        """Activate a verified paid plan (must only be called after verified payment/webhook or admin override)."""
        if plan_id not in ('pro', 'premium'):
            raise ValueError('Invalid paid plan')

        now = datetime.now(timezone.utc)
        active_subs = UserSubscription.query.filter_by(user_id=user.id, status='active').all()
        for s in active_subs:
            s.status = 'superseded'

        sub = UserSubscription(
            subscription_id=f"sub_{secrets.token_hex(10)}",
            user_id=user.id,
            plan_id=plan_id,
            status='active',
            billing_cycle='monthly',
            start_date=now,
            renewal_date=now + timedelta(days=30),
            payment_status='paid',
            payment_provider=provider,
            provider_reference_id=provider_reference_id,
            cancel_at_period_end=False,
        )
        db.session.add(sub)
        user.plan_selection_completed = True
        db.session.commit()

        log_audit('SUBSCRIPTION_ACTIVATED', user_id=user.id, actor_email=user.email,
                  resource_type='subscription', resource_id=sub.subscription_id,
                  details={'plan_id': plan_id, 'provider': provider})
        return sub

    @staticmethod
    def cancel_subscription(user: User, immediate: bool = False) -> dict:
        sub, _ = EntitlementService.get_active_subscription(user)
        if not sub or sub.plan_id == 'free':
            return {'success': False, 'error': 'Free plan does not require cancellation'}

        now = datetime.now(timezone.utc)
        if immediate:
            sub.status = 'cancelled'
            sub.cancelled_at = now
            sub.cancel_at_period_end = False
            db.session.commit()
            SubscriptionService.activate_free_plan(user, reason='immediate_cancellation')
            message = 'Subscription cancelled immediately and reverted to Free plan.'
        else:
            sub.cancel_at_period_end = True
            sub.cancelled_at = now
            db.session.commit()
            message = 'Subscription will remain active until the end of the current billing period, then revert to Free.'

        log_audit('SUBSCRIPTION_CANCELLED', user_id=user.id, actor_email=user.email,
                  resource_type='subscription', resource_id=sub.subscription_id,
                  details={'immediate': immediate})

        return {
            'success': True,
            'message': message,
            'entitlements': EntitlementService.resolve_user_entitlements(user),
        }

    @staticmethod
    def get_billing_history(user: User) -> dict:
        payments = Payment.query.filter_by(user_id=user.id).order_by(Payment.created_at.desc()).all()
        subs = UserSubscription.query.filter_by(user_id=user.id).order_by(UserSubscription.created_at.desc()).all()
        return {
            'invoices': [
                {
                    'payment_uid': p.payment_uid,
                    'invoice_number': p.invoice_number,
                    'plan_id': p.plan_id,
                    'amount': round_money(to_decimal(p.amount_cents) / Decimal('100'), 2),
                    'currency': p.currency,
                    'status': p.status,
                    'provider': p.provider,
                    'provider_payment_id': p.provider_payment_id,
                    'failure_reason': p.failure_reason,
                    'created_at': p.created_at.isoformat() if p.created_at else None,
                }
                for p in payments
            ],
            'subscriptions': [
                {
                    'subscription_id': s.subscription_id,
                    'plan_id': s.plan_id,
                    'status': s.status,
                    'payment_status': s.payment_status,
                    'payment_provider': s.payment_provider,
                    'start_date': s.start_date.isoformat() if s.start_date else None,
                    'renewal_date': s.renewal_date.isoformat() if s.renewal_date else None,
                    'cancel_at_period_end': bool(s.cancel_at_period_end),
                }
                for s in subs
            ],
        }
