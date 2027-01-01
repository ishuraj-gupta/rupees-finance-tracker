"""Server-side promo code validation, discount math, and campaign redemption tracking."""
import json
from datetime import datetime, timezone
from decimal import Decimal

from core.finance_tracker import round_decimal, to_decimal
from db.database import db
from db.models import PromoCode, PromoRedemption, SubscriptionPlan, User


def _aware(dt):
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def serialize_promo(p: PromoCode) -> dict:
    try:
        plans = json.loads(p.applicable_plans_json or '[]')
    except Exception:
        plans = []
    try:
        restricted = json.loads(p.restricted_user_ids_json or '[]')
    except Exception:
        restricted = []
    now = datetime.now(timezone.utc)
    exp = _aware(p.expires_at)
    status = 'inactive'
    if p.is_active:
        if exp and exp < now:
            status = 'expired'
        elif p.max_redemptions is not None and p.total_redemptions >= p.max_redemptions:
            status = 'exhausted'
        else:
            status = 'active'
    remaining = None if p.max_redemptions is None else max(0, int(p.max_redemptions) - int(p.total_redemptions))
    return {
        'id': p.id,
        'code': p.code,
        'description': p.description,
        'campaign_name': p.campaign_name,
        'discount_type': p.discount_type,
        'discount_value': p.discount_value,
        'currency': p.currency,
        'applicable_plans': plans,
        'min_purchase_cents': p.min_purchase_cents,
        'max_discount_cents': p.max_discount_cents,
        'starts_at': p.starts_at.isoformat() if p.starts_at else None,
        'expires_at': p.expires_at.isoformat() if p.expires_at else None,
        'max_redemptions': p.max_redemptions,
        'per_user_limit': p.per_user_limit,
        'one_time_use': bool(p.one_time_use),
        'allow_stacking': bool(p.allow_stacking),
        'restricted_user_ids': restricted,
        'total_redemptions': int(p.total_redemptions or 0),
        'remaining_uses': remaining,
        'is_active': bool(p.is_active),
        'status': status,
        'created_by_email': p.created_by_email,
        'created_at': p.created_at.isoformat() if p.created_at else None,
    }


class PromoService:
    """Strict server-side promo code validation and redemption ledger."""

    @staticmethod
    def validate_promo(code: str, user: User, plan: SubscriptionPlan, currency: str = 'INR') -> tuple[bool, dict]:
        norm = (code or '').strip().upper()
        if not norm:
            return False, {'error': 'Promo code is required.', 'code': 'PROMO_EMPTY'}
        if not plan or plan.id not in ('pro', 'premium'):
            return False, {'error': 'Promo codes apply only to paid plans.', 'code': 'PROMO_PLAN_INVALID'}

        promo = PromoCode.query.filter(db.func.upper(PromoCode.code) == norm).first()
        if not promo:
            return False, {'error': 'Invalid promo code.', 'code': 'PROMO_NOT_FOUND'}
        if not promo.is_active:
            return False, {'error': 'This promo code is inactive.', 'code': 'PROMO_INACTIVE'}

        now = datetime.now(timezone.utc)
        starts = _aware(promo.starts_at)
        expires = _aware(promo.expires_at)
        if starts and starts > now:
            return False, {'error': 'This promo code is not active yet.', 'code': 'PROMO_NOT_STARTED'}
        if expires and expires < now:
            return False, {'error': 'This promo code has expired.', 'code': 'PROMO_EXPIRED'}

        try:
            eligible_plans = [str(x).lower() for x in json.loads(promo.applicable_plans_json or '[]')]
        except Exception:
            eligible_plans = []
        if eligible_plans and plan.id not in eligible_plans:
            return False, {'error': f'Promo code is not valid for the {plan.name} plan.', 'code': 'PROMO_PLAN_NOT_ELIGIBLE'}

        try:
            restricted_uids = [str(x) for x in json.loads(promo.restricted_user_ids_json or '[]')]
        except Exception:
            restricted_uids = []
        if restricted_uids and user.public_id not in restricted_uids:
            return False, {'error': 'This promo code is not available for your account.', 'code': 'PROMO_USER_RESTRICTED'}

        if promo.max_redemptions is not None and int(promo.total_redemptions or 0) >= int(promo.max_redemptions):
            return False, {'error': 'This promo code has reached its redemption limit.', 'code': 'PROMO_EXHAUSTED'}

        user_uses = PromoRedemption.query.filter_by(promo_code_id=promo.id, user_id=user.id).count()
        user_cap = 1 if promo.one_time_use else max(1, int(promo.per_user_limit or 1))
        if user_uses >= user_cap:
            return False, {'error': 'You have already reached the usage limit for this promo code.', 'code': 'PROMO_USER_LIMIT'}

        cur = (currency or 'INR').upper()
        base_cents = int(plan.price_inr_paise) if cur == 'INR' else int(plan.price_usd) * 100
        if promo.min_purchase_cents and base_cents < int(promo.min_purchase_cents):
            return False, {'error': 'Minimum purchase amount not met for this promo code.', 'code': 'PROMO_MIN_AMOUNT'}

        if promo.discount_type == 'percent':
            pct = min(Decimal('100'), max(Decimal('0'), to_decimal(promo.discount_value)))
            discount_dec = round_decimal(Decimal(base_cents) * pct / Decimal('100'), 0)
            discount_cents = int(discount_dec)
        elif promo.discount_type == 'fixed':
            if promo.currency and promo.currency.upper() != cur:
                return False, {'error': f'This fixed promo code applies to {promo.currency.upper()} orders only.', 'code': 'PROMO_CURRENCY_MISMATCH'}
            discount_cents = max(0, int(promo.discount_value))
        else:
            return False, {'error': 'Unsupported discount type.', 'code': 'PROMO_INVALID_TYPE'}

        if promo.max_discount_cents is not None and promo.max_discount_cents > 0:
            discount_cents = min(discount_cents, int(promo.max_discount_cents))
        discount_cents = min(discount_cents, base_cents)
        net_cents = max(0, base_cents - discount_cents)

        return True, {
            'promo_id': promo.id,
            'code': promo.code,
            'discount_type': promo.discount_type,
            'discount_value': promo.discount_value,
            'currency': cur,
            'base_amount_cents': base_cents,
            'discount_cents': discount_cents,
            'net_amount_cents': net_cents,
        }

    @staticmethod
    def record_redemption(promo_code_id: int | None, user_id: int, payment_uid: str, plan_id: str,
                          currency: str, discount_cents: int, net_cents: int) -> None:
        if not promo_code_id:
            return
        if PromoRedemption.query.filter_by(payment_uid=payment_uid).first():
            return
        promo = db.session.get(PromoCode, promo_code_id)
        if not promo:
            return
        db.session.add(PromoRedemption(
            promo_code_id=promo.id,
            user_id=user_id,
            payment_uid=payment_uid,
            plan_id=plan_id,
            currency=currency,
            discount_amount_cents=max(0, int(discount_cents or 0)),
            net_amount_cents=max(0, int(net_cents or 0)),
        ))
        promo.total_redemptions = int(promo.total_redemptions or 0) + 1
        if promo.max_redemptions is not None and promo.total_redemptions >= int(promo.max_redemptions):
            promo.is_active = False
        db.session.flush()
