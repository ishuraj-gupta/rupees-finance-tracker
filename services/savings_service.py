"""Savings Goals (Target Buckets) service with Decimal precision and immutable entry ledger."""
import secrets
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from core.audit import log_audit
from core.finance_tracker import round_decimal, to_decimal
from db.database import db
from db.models import SavingsGoal, SavingsGoalEntry, User

ALLOWED_PRIORITIES = ('high', 'medium', 'low')
ALLOWED_STATUSES = ('active', 'paused', 'completed', 'cancelled')
ALLOWED_ENTRY_TYPES = ('contribution', 'withdrawal', 'adjustment')
MAX_GOAL_AMOUNT = Decimal('100000000000')


class SavingsService:
    """Manage user-isolated Savings Goals and immutable contribution/withdrawal records."""

    @staticmethod
    def _parse_date(date_str: str | None) -> str | None:
        raw = (date_str or '').strip()
        if not raw:
            return None
        try:
            return datetime.strptime(raw, '%Y-%m-%d').strftime('%Y-%m-%d')
        except ValueError:
            return 'INVALID'

    @staticmethod
    def serialize_goal(goal: SavingsGoal) -> dict:
        today = datetime.now().date()
        target = to_decimal(goal.target_amount)
        current = to_decimal(goal.current_amount)
        remaining = max(Decimal('0'), target - current)
        pct = Decimal('0')
        if target > 0:
            pct = (current / target) * Decimal('100')
        pct_display = float(round_decimal(pct, 2))

        td_obj = None
        if goal.target_date:
            try:
                td_obj = datetime.strptime(goal.target_date, '%Y-%m-%d').date()
            except ValueError:
                td_obj = None

        is_completed = goal.status == 'completed' or (goal.status == 'active' and current >= target)
        is_overdue = (
            goal.status == 'active'
            and not is_completed
            and td_obj is not None
            and td_obj < today
        )
        effective_status = (
            'completed' if is_completed
            else ('overdue' if is_overdue else goal.status)
        )

        approaching = (
            effective_status == 'active'
            and td_obj is not None
            and today <= td_obj <= (today + timedelta(days=30))
        )

        req_monthly = None
        req_weekly = None
        if effective_status == 'active' and td_obj is not None and td_obj >= today and remaining > 0:
            rem_days = max(1, (td_obj - today).days)
            rem_weeks = max(Decimal('1'), Decimal(rem_days) / Decimal('7'))
            rem_months = max(Decimal('1'), Decimal(rem_days) / Decimal('30.4375'))
            req_monthly = float(round_decimal(remaining / rem_months, 2))
            req_weekly = float(round_decimal(remaining / rem_weeks, 2))

        return {
            'goal_uid': goal.goal_uid,
            'name': goal.name,
            'description': goal.description or '',
            'category': goal.category or 'General',
            'icon': goal.icon or 'target',
            'priority': goal.priority or 'medium',
            'target_amount': float(round_decimal(target, 2)),
            'current_amount': float(round_decimal(current, 2)),
            'remaining_amount': float(round_decimal(remaining, 2)),
            'progress_pct': pct_display,
            'bar_pct': min(100.0, max(0.0, pct_display)),
            'allow_overfunding': bool(goal.allow_overfunding),
            'target_date': goal.target_date,
            'status': goal.status,
            'effective_status': effective_status,
            'approaching_deadline': approaching,
            'required_monthly': req_monthly,
            'required_weekly': req_weekly,
            'notify_weekly': bool(goal.notify_weekly),
            'notify_monthly': bool(goal.notify_monthly),
            'notify_deadline': bool(goal.notify_deadline),
            'notify_completion': bool(goal.notify_completion),
            'notify_missed': bool(goal.notify_missed),
            'completed_at': goal.completed_at.isoformat() if goal.completed_at else None,
            'created_at': goal.created_at.isoformat() if goal.created_at else None,
        }

    @staticmethod
    def serialize_entry(entry: SavingsGoalEntry) -> dict:
        return {
            'entry_uid': entry.entry_uid,
            'entry_type': entry.entry_type,
            'amount': float(round_decimal(to_decimal(entry.amount), 2)),
            'entry_date': entry.entry_date,
            'payment_source': entry.payment_source or 'Bank Account',
            'description': entry.description or '',
            'reason': entry.reason or '',
            'created_at': entry.created_at.isoformat() if entry.created_at else None,
        }

    @classmethod
    def get_summary(cls, user: User, include_archived: bool = True) -> dict:
        q = SavingsGoal.query.filter_by(user_id=user.id).order_by(SavingsGoal.created_at.desc())
        goals = q.all()
        serialized = [cls.serialize_goal(g) for g in goals]
        if not include_archived:
            serialized = [g for g in serialized if g['effective_status'] not in ('completed', 'cancelled')]

        active = [g for g in serialized if g['effective_status'] in ('active', 'overdue')]
        total_target = sum((to_decimal(g['target_amount']) for g in active), Decimal('0'))
        total_saved = sum((to_decimal(g['current_amount']) for g in active), Decimal('0'))
        total_remaining = sum((to_decimal(g['remaining_amount']) for g in active), Decimal('0'))

        return {
            'success': True,
            'goals': serialized,
            'summary': {
                'active_count': sum(1 for g in serialized if g['effective_status'] == 'active'),
                'overdue_count': sum(1 for g in serialized if g['effective_status'] == 'overdue'),
                'completed_count': sum(1 for g in serialized if g['effective_status'] == 'completed'),
                'paused_count': sum(1 for g in serialized if g['effective_status'] == 'paused'),
                'approaching_count': sum(1 for g in serialized if g['approaching_deadline']),
                'total_target': float(round_decimal(total_target, 2)),
                'total_saved': float(round_decimal(total_saved, 2)),
                'total_remaining': float(round_decimal(total_remaining, 2)),
            },
        }

    @classmethod
    def create_goal(cls, user: User, data: dict) -> tuple[dict, int]:
        name = str(data.get('name') or '').strip()[:120]
        if not name:
            return {'success': False, 'error': 'Goal name is required.'}, 400

        try:
            target = to_decimal(data.get('target_amount'), default=Decimal('-1'))
            initial = to_decimal(data.get('initial_amount', 0), default=Decimal('-1'))
        except (ValueError, TypeError):
            return {'success': False, 'error': 'Invalid numeric amount.'}, 400

        if target <= 0 or target > MAX_GOAL_AMOUNT:
            return {'success': False, 'error': 'Target amount must be greater than zero.'}, 400

        if initial < 0 or initial > MAX_GOAL_AMOUNT:
            return {'success': False, 'error': 'Initial saved amount cannot be negative.'}, 400

        allow_overfunding = bool(data.get('allow_overfunding', False))
        if initial > target and not allow_overfunding:
            return {'success': False, 'error': 'Initial saved amount cannot exceed target amount unless overfunding is enabled.'}, 400

        target_date = cls._parse_date(data.get('target_date'))
        if target_date == 'INVALID':
            return {'success': False, 'error': 'Invalid target date. Use YYYY-MM-DD.'}, 400

        priority = str(data.get('priority') or 'medium').strip().lower()
        if priority not in ALLOWED_PRIORITIES:
            priority = 'medium'

        status = 'completed' if initial >= target else 'active'
        now = datetime.now(timezone.utc)
        goal = SavingsGoal(
            goal_uid=f"goal_{secrets.token_hex(8)}",
            user_id=user.id,
            name=name,
            description=str(data.get('description') or '').strip()[:500],
            category=str(data.get('category') or 'General').strip()[:64] or 'General',
            icon=str(data.get('icon') or 'target').strip()[:40] or 'target',
            priority=priority,
            target_amount=round_decimal(target, 2),
            current_amount=round_decimal(initial, 2),
            allow_overfunding=allow_overfunding,
            target_date=target_date,
            status=status,
            notify_weekly=bool(data.get('notify_weekly', False)),
            notify_monthly=bool(data.get('notify_monthly', False)),
            notify_deadline=bool(data.get('notify_deadline', True)),
            notify_completion=bool(data.get('notify_completion', True)),
            notify_missed=bool(data.get('notify_missed', False)),
            completed_at=now if status == 'completed' else None,
        )
        db.session.add(goal)
        db.session.flush()

        if initial > 0:
            db.session.add(SavingsGoalEntry(
                entry_uid=f"sge_{secrets.token_hex(8)}",
                goal_id=goal.id,
                user_id=user.id,
                entry_type='contribution',
                amount=round_decimal(initial, 2),
                entry_date=datetime.now().strftime('%Y-%m-%d'),
                payment_source='Initial Balance',
                description='Initial goal deposit',
            ))

        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            return {'success': False, 'error': 'Unable to create savings goal right now.'}, 500
        log_audit('SAVINGS_GOAL_CREATED', user_id=user.id, actor_email=user.email, resource_type='savings_goal', resource_id=goal.goal_uid)
        return {'success': True, 'goal': cls.serialize_goal(goal)}, 201

    @classmethod
    def update_goal(cls, user: User, goal_uid: str, data: dict) -> tuple[dict, int]:
        goal = SavingsGoal.query.filter_by(goal_uid=goal_uid, user_id=user.id).first()
        if not goal:
            return {'success': False, 'error': 'Savings goal not found.'}, 404

        if 'name' in data:
            name = str(data.get('name') or '').strip()[:120]
            if not name:
                return {'success': False, 'error': 'Goal name cannot be empty.'}, 400
            goal.name = name
        if 'description' in data:
            goal.description = str(data.get('description') or '').strip()[:500]
        if 'category' in data:
            goal.category = str(data.get('category') or 'General').strip()[:64] or 'General'
        if 'icon' in data:
            goal.icon = str(data.get('icon') or 'target').strip()[:40] or 'target'
        if 'priority' in data:
            pr = str(data.get('priority') or 'medium').strip().lower()
            if pr in ALLOWED_PRIORITIES:
                goal.priority = pr
        if 'allow_overfunding' in data:
            goal.allow_overfunding = bool(data.get('allow_overfunding'))
        if 'target_amount' in data:
            try:
                new_target = to_decimal(data.get('target_amount'), default=Decimal('-1'))
            except (ValueError, TypeError):
                return {'success': False, 'error': 'Invalid target amount.'}, 400
            if new_target <= 0 or new_target > MAX_GOAL_AMOUNT:
                return {'success': False, 'error': 'Target amount must be greater than zero.'}, 400
            if to_decimal(goal.current_amount) > new_target and not goal.allow_overfunding:
                return {'success': False, 'error': 'Target amount cannot be less than saved amount.'}, 400
            goal.target_amount = round_decimal(new_target, 2)
        if 'target_date' in data:
            td = cls._parse_date(data.get('target_date'))
            if td == 'INVALID':
                return {'success': False, 'error': 'Invalid target date. Use YYYY-MM-DD.'}, 400
            goal.target_date = td

        for pref in ('notify_weekly', 'notify_monthly', 'notify_deadline', 'notify_completion', 'notify_missed'):
            if pref in data:
                setattr(goal, pref, bool(data.get(pref)))

        if goal.status == 'active' and to_decimal(goal.current_amount) >= to_decimal(goal.target_amount):
            goal.status = 'completed'
            goal.completed_at = goal.completed_at or datetime.now(timezone.utc)

        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            return {'success': False, 'error': 'Unable to update savings goal right now.'}, 500
        return {'success': True, 'goal': cls.serialize_goal(goal)}, 200

    @classmethod
    def change_status(cls, user: User, goal_uid: str, new_status: str) -> tuple[dict, int]:
        goal = SavingsGoal.query.filter_by(goal_uid=goal_uid, user_id=user.id).first()
        if not goal:
            return {'success': False, 'error': 'Savings goal not found.'}, 404
        st = (new_status or '').strip().lower()
        if st not in ALLOWED_STATUSES:
            return {'success': False, 'error': 'Invalid status.'}, 400
        goal.status = st
        if st == 'completed' and not goal.completed_at:
            goal.completed_at = datetime.now(timezone.utc)
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            return {'success': False, 'error': 'Unable to update goal status right now.'}, 500
        log_audit('SAVINGS_GOAL_STATUS', user_id=user.id, actor_email=user.email, resource_type='savings_goal', resource_id=goal.goal_uid, details={'status': st})
        return {'success': True, 'goal': cls.serialize_goal(goal)}, 200

    @classmethod
    def add_entry(cls, user: User, goal_uid: str, data: dict) -> tuple[dict, int]:
        goal = SavingsGoal.query.filter_by(goal_uid=goal_uid, user_id=user.id).first()
        if not goal:
            return {'success': False, 'error': 'Savings goal not found.'}, 404
        if goal.status == 'cancelled':
            return {'success': False, 'error': 'Cannot modify a cancelled goal.'}, 400

        entry_type = str(data.get('entry_type') or 'contribution').strip().lower()
        if entry_type not in ALLOWED_ENTRY_TYPES:
            return {'success': False, 'error': 'Invalid entry type.'}, 400

        try:
            amt = to_decimal(data.get('amount'), default=Decimal('0'))
        except (ValueError, TypeError):
            return {'success': False, 'error': 'Invalid amount.'}, 400
        if entry_type in ('contribution', 'withdrawal') and amt <= 0:
            return {'success': False, 'error': 'Amount must be greater than zero.'}, 400
        if entry_type == 'adjustment' and amt == 0:
            return {'success': False, 'error': 'Adjustment amount cannot be zero.'}, 400
        if abs(amt) > MAX_GOAL_AMOUNT:
            return {'success': False, 'error': 'Amount exceeds supported limit.'}, 400

        entry_date = cls._parse_date(data.get('entry_date')) or datetime.now().strftime('%Y-%m-%d')
        if entry_date == 'INVALID':
            return {'success': False, 'error': 'Invalid date format. Use YYYY-MM-DD.'}, 400

        reason = str(data.get('reason') or '').strip()[:255]
        if entry_type in ('withdrawal', 'adjustment') and not reason:
            return {'success': False, 'error': f'A reason is required for {entry_type}s.'}, 400

        cid = str(data.get('client_request_id') or '').strip()[:64] or None
        if cid:
            existing = SavingsGoalEntry.query.filter_by(user_id=user.id, client_request_id=cid).first()
            if existing:
                return {'success': True, 'duplicate': True, 'goal': cls.serialize_goal(goal), 'entry': cls.serialize_entry(existing)}, 200

        try:
            locked_goal = SavingsGoal.query.filter_by(id=goal.id, user_id=user.id).with_for_update().first()
            if locked_goal:
                goal = locked_goal
        except SQLAlchemyError:
            db.session.rollback()

        current = to_decimal(goal.current_amount)
        target = to_decimal(goal.target_amount)
        delta = amt if entry_type == 'contribution' else (-amt if entry_type == 'withdrawal' else amt)
        new_balance = current + delta

        if new_balance < 0:
            return {'success': False, 'error': 'Withdrawal exceeds current saved balance.'}, 400
        if delta > 0 and new_balance > target and not goal.allow_overfunding:
            return {'success': False, 'error': 'Contribution would exceed goal target (enable overfunding to allow).'}, 400

        entry = SavingsGoalEntry(
            entry_uid=f"sge_{secrets.token_hex(8)}",
            goal_id=goal.id,
            user_id=user.id,
            entry_type=entry_type,
            amount=round_decimal(amt, 2),
            entry_date=entry_date,
            payment_source=str(data.get('payment_source') or 'Bank Account').strip()[:64] or 'Bank Account',
            description=str(data.get('description') or '').strip()[:255],
            reason=reason,
            client_request_id=cid,
        )
        goal.current_amount = round_decimal(new_balance, 2)
        if goal.status == 'active' and new_balance >= target:
            goal.status = 'completed'
            goal.completed_at = datetime.now(timezone.utc)

        db.session.add(entry)
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            return {'success': False, 'error': 'Duplicate entry submission.'}, 409
        except SQLAlchemyError:
            db.session.rollback()
            return {'success': False, 'error': 'Unable to save entry right now.'}, 500

        log_audit(
            'SAVINGS_GOAL_ENTRY',
            user_id=user.id,
            actor_email=user.email,
            resource_type='savings_goal',
            resource_id=goal.goal_uid,
            details={'entry_type': entry_type, 'amount': float(round_decimal(amt, 2))},
        )
        return {'success': True, 'goal': cls.serialize_goal(goal), 'entry': cls.serialize_entry(entry)}, 201

    @classmethod
    def list_entries(cls, user: User, goal_uid: str) -> tuple[dict, int]:
        goal = SavingsGoal.query.filter_by(goal_uid=goal_uid, user_id=user.id).first()
        if not goal:
            return {'success': False, 'error': 'Savings goal not found.'}, 404
        rows = (
            SavingsGoalEntry.query
            .filter_by(goal_id=goal.id, user_id=user.id)
            .order_by(SavingsGoalEntry.entry_date.desc(), SavingsGoalEntry.id.desc())
            .all()
        )
        return {
            'success': True,
            'goal': cls.serialize_goal(goal),
            'entries': [cls.serialize_entry(r) for r in rows],
        }, 200
