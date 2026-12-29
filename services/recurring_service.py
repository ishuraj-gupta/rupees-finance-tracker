"""Recurring transaction rules service (auto-posts due Salary, Rent, SIPs idempotently)."""
import calendar
import secrets
from datetime import date, datetime, timedelta
from decimal import Decimal
from sqlalchemy.exc import SQLAlchemyError

from core.finance_tracker import round_decimal, to_decimal
from db.database import db
from db.models import RecurringTransaction, User
from services.entitlement_service import get_authenticated_user
from services.transaction_service import TransactionService


def _advance_due_date(cur_d: date, frequency: str, preferred_day: int) -> date:
    if frequency == 'weekly':
        return cur_d + timedelta(days=7)
    # monthly: move to next calendar month, clamped to month-end
    y = cur_d.year + (1 if cur_d.month == 12 else 0)
    m = 1 if cur_d.month == 12 else cur_d.month + 1
    max_d = calendar.monthrange(y, m)[1]
    return date(y, m, min(max(1, preferred_day), max_d))


def _serialize_rule(r: RecurringTransaction) -> dict:
    return {
        'rule_uid': r.rule_uid,
        'type': r.type,
        'amount': float(round_decimal(to_decimal(r.amount), 2)),
        'category': r.category,
        'description': r.description or '',
        'frequency': r.frequency,
        'day_of_month': r.day_of_month,
        'next_run_date': r.next_run_date,
        'last_run_date': r.last_run_date,
        'is_active': bool(r.is_active),
    }


class RecurringService:
    """User-scoped scheduled recurring transaction service."""

    @staticmethod
    def _current_user() -> User | None:
        return get_authenticated_user()

    @classmethod
    def list_rules(cls, user: User | None = None) -> list[dict]:
        user = user or cls._current_user()
        if not user:
            return []
        rows = (
            RecurringTransaction.query
            .filter_by(user_id=user.id)
            .order_by(RecurringTransaction.is_active.desc(), RecurringTransaction.next_run_date.asc())
            .all()
        )
        return [_serialize_rule(r) for r in rows]

    @classmethod
    def create_rule(cls, data: dict, user: User | None = None) -> dict:
        user = user or cls._current_user()
        if not user:
            return {'success': False, 'error': 'Not authenticated'}

        tx_type = str(data.get('type') or '').strip().lower()
        if tx_type not in ('income', 'expense'):
            return {'success': False, 'error': 'Invalid transaction type.'}
        try:
            amt = round_decimal(to_decimal(data.get('amount', '')), 2)
        except (ValueError, TypeError):
            return {'success': False, 'error': 'Invalid amount.'}
        if amt <= Decimal('0'):
            return {'success': False, 'error': 'Amount must be greater than zero.'}

        category = str(data.get('category') or '').strip()[:80]
        if not category:
            return {'success': False, 'error': 'Category is required.'}
        description = str(data.get('description') or '').strip()[:255]
        freq = str(data.get('frequency') or 'monthly').strip().lower()
        if freq not in ('weekly', 'monthly'):
            return {'success': False, 'error': 'Frequency must be weekly or monthly.'}

        start_str = str(data.get('next_run_date') or datetime.now().strftime('%Y-%m-%d')).strip()[:10]
        try:
            parsed = datetime.strptime(start_str, '%Y-%m-%d').date()
        except ValueError:
            return {'success': False, 'error': 'Invalid start date (YYYY-MM-DD).'}

        rule = RecurringTransaction(
            rule_uid=f"rec_{secrets.token_hex(8)}",
            user_id=user.id,
            type=tx_type,
            amount=amt,
            category=category,
            description=description,
            frequency=freq,
            day_of_month=parsed.day,
            next_run_date=parsed.strftime('%Y-%m-%d'),
            is_active=True,
        )
        db.session.add(rule)
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            return {'success': False, 'error': 'Unable to save recurring rule.'}
        return {'success': True, 'rule': _serialize_rule(rule)}

    @classmethod
    def toggle_rule(cls, rule_uid: str, user: User | None = None) -> dict:
        user = user or cls._current_user()
        if not user:
            return {'success': False, 'error': 'Not authenticated'}
        rule = RecurringTransaction.query.filter_by(rule_uid=rule_uid, user_id=user.id).first()
        if not rule:
            return {'success': False, 'error': 'Recurring rule not found.'}
        rule.is_active = not bool(rule.is_active)
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            return {'success': False, 'error': 'Unable to update rule.'}
        return {'success': True, 'rule': _serialize_rule(rule)}

    @classmethod
    def delete_rule(cls, rule_uid: str, user: User | None = None) -> dict:
        user = user or cls._current_user()
        if not user:
            return {'success': False, 'error': 'Not authenticated'}
        rule = RecurringTransaction.query.filter_by(rule_uid=rule_uid, user_id=user.id).first()
        if not rule:
            return {'success': False, 'error': 'Recurring rule not found.'}
        db.session.delete(rule)
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            return {'success': False, 'error': 'Unable to delete rule.'}
        return {'success': True}

    @classmethod
    def process_due_rules(cls, user: User | None = None) -> int:
        user = user or cls._current_user()
        if not user:
            return 0
        today = datetime.now().date()
        today_s = today.strftime('%Y-%m-%d')
        due_rules = (
            RecurringTransaction.query
            .filter(
                RecurringTransaction.user_id == user.id,
                RecurringTransaction.is_active.is_(True),
                RecurringTransaction.next_run_date <= today_s,
            )
            .all()
        )
        if not due_rules:
            return 0

        tx_svc = TransactionService()
        posted = 0
        for rule in due_rules:
            try:
                cur_d = datetime.strptime(rule.next_run_date, '%Y-%m-%d').date()
            except ValueError:
                continue
            # Catch up at most 12 cycles per request to avoid runaway loops
            steps = 0
            while cur_d <= today and steps < 12:
                due_s = cur_d.strftime('%Y-%m-%d')
                res = tx_svc.add_transaction(
                    {
                        'type': rule.type,
                        'amount': str(rule.amount),
                        'category': rule.category,
                        'date': due_s,
                        'description': rule.description or f"Recurring {rule.category}",
                        'client_request_id': f"rec:{rule.rule_uid}:{due_s}"[:64],
                    },
                    user=user,
                    source='recurring',
                )
                if res.get('success') and not res.get('deduplicated'):
                    posted += 1
                rule.last_run_date = due_s
                cur_d = _advance_due_date(cur_d, rule.frequency, rule.day_of_month)
                steps += 1
            rule.next_run_date = cur_d.strftime('%Y-%m-%d')

        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
        return posted
