from db.database import db
from db.models import PromoCode, Role, SubscriptionPlan, User
from services.promo_service import PromoService


def test_default_promo_is_single_use_globally(app):
    with app.app_context():
        plan = db.session.get(SubscriptionPlan, 'pro')
        role = Role.query.first()
        u1 = User(public_id='pub_promo_u1', username='promo_u1', email='promo_u1@example.com', password_hash='x', role_id=role.id, is_active=True)
        u2 = User(public_id='pub_promo_u2', username='promo_u2', email='promo_u2@example.com', password_hash='x', role_id=role.id, is_active=True)
        db.session.add_all([u1, u2])
        db.session.flush()

        p = PromoCode(
            code='ONCE100',
            discount_type='percent',
            discount_value=20,
            currency='INR',
            max_redemptions=1,
            per_user_limit=1,
            one_time_use=True,
            is_active=True,
        )
        db.session.add(p)
        db.session.commit()

        ok1, res1 = PromoService.validate_promo('ONCE100', u1, plan, currency='INR')
        assert ok1 is True
        assert res1['net_amount_cents'] < res1['base_amount_cents']

        PromoService.record_redemption(
            p.id, u1.id, 'pay_once_1', 'pro', 'INR',
            res1['discount_cents'], res1['net_amount_cents'],
        )
        db.session.commit()

        # Re-check: promo is now exhausted and deactivated; a second user cannot reuse it
        db.session.refresh(p)
        assert p.total_redemptions == 1
        assert p.is_active is False

        ok2, _ = PromoService.validate_promo('ONCE100', u2, plan, currency='INR')
        assert ok2 is False
