"""Database-backed monthly budget planning service (Free tier & shared)"""
import json
import re
from collections import defaultdict
from decimal import Decimal

from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from core.budget_manager import IndianBudgetPlanner
from core.finance_tracker import round_decimal, round_money, to_decimal
from db.database import db
from db.models import Budget, Transaction, User
from services.entitlement_service import get_authenticated_user


class BudgetService:
    """Service for monthly budget planning and progress tracking."""

    @staticmethod
    def _current_user() -> User | None:
        return get_authenticated_user()

    def create_budget(self, month_year: str, category_budgets: dict, user: User | None = None) -> dict:
        user = user or self._current_user()
        if not user:
            return {'success': False, 'error': 'Not authenticated'}

        month_year = str(month_year or '').strip()
        if not re.match(r'^\d{4}-(0[1-9]|1[0-2])$', month_year):
            return {'success': False, 'error': 'Invalid month format (expected YYYY-MM)'}
        if not isinstance(category_budgets, dict):
            return {'success': False, 'error': 'category_budgets must be an object'}

        cleaned_dec = {}
        for k, v in category_budgets.items():
            try:
                val = to_decimal(v)
            except ValueError:
                continue
            if val >= 0:
                cleaned_dec[str(k)] = round_decimal(val, 2)
        if not cleaned_dec:
            return {'success': False, 'error': 'Provide at least one valid non-negative category budget'}

        cleaned = {k: float(v) for k, v in cleaned_dec.items()}
        total = float(round_decimal(sum(cleaned_dec.values(), Decimal('0')), 2))

        existing = Budget.query.filter_by(user_id=user.id, month_year=month_year).first()
        if existing:
            existing.categories_json = json.dumps(cleaned)
            existing.total_budget = total
        else:
            db.session.add(Budget(
                user_id=user.id,
                month_year=month_year,
                categories_json=json.dumps(cleaned),
                total_budget=total,
            ))
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            existing = Budget.query.filter_by(user_id=user.id, month_year=month_year).first()
            if not existing:
                return {'success': False, 'error': 'Unable to save budget right now.'}
            existing.categories_json = json.dumps(cleaned)
            existing.total_budget = total
            try:
                db.session.commit()
            except SQLAlchemyError:
                db.session.rollback()
                return {'success': False, 'error': 'Unable to save budget right now.'}
        except SQLAlchemyError:
            db.session.rollback()
            return {'success': False, 'error': 'Unable to save budget right now.'}

        return {
            'success': True,
            'month': month_year,
            'total_budget': total,
            'categories': cleaned,
        }

    def update_category_limit(self, month_year: str, category: str, limit_val, user: User | None = None) -> dict:
        user = user or self._current_user()
        if not user:
            return {'success': False, 'error': 'Not authenticated'}
        month_year = str(month_year or '').strip()
        if not re.match(r'^\d{4}-(0[1-9]|1[0-2])$', month_year):
            return {'success': False, 'error': 'Invalid month format (expected YYYY-MM)'}
        category = str(category or '').strip()
        if not category:
            return {'success': False, 'error': 'Category is required'}
        try:
            new_limit = round_decimal(to_decimal(limit_val), 2)
        except (ValueError, TypeError):
            return {'success': False, 'error': 'Invalid budget amount'}
        if new_limit < 0:
            return {'success': False, 'error': 'Budget limit cannot be negative'}

        existing = Budget.query.filter_by(user_id=user.id, month_year=month_year).first()
        categories = json.loads(existing.categories_json) if existing else {}
        categories[category] = float(new_limit)
        total = float(round_decimal(sum((to_decimal(v) for v in categories.values()), Decimal('0')), 2))
        if existing:
            existing.categories_json = json.dumps(categories)
            existing.total_budget = total
        else:
            db.session.add(Budget(
                user_id=user.id,
                month_year=month_year,
                categories_json=json.dumps(categories),
                total_budget=total,
            ))
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            return {'success': False, 'error': 'Unable to update category budget.'}
        return {'success': True, 'month': month_year, 'category': category, 'limit': float(new_limit), 'total_budget': total}

    def get_budget_progress(self, month_year: str, user: User | None = None) -> dict:
        user = user or self._current_user()
        if not user:
            return {'success': False, 'error': 'Not authenticated'}

        budget = Budget.query.filter_by(user_id=user.id, month_year=month_year).first()
        if not budget:
            return {'success': False, 'error': 'No budget found for this month'}

        categories = json.loads(budget.categories_json or '{}')
        expenses = Transaction.query.filter_by(user_id=user.id, month=month_year, type='expense').all()
        actual_expenses = defaultdict(lambda: Decimal('0'))
        for t in expenses:
            actual_expenses[t.category] += to_decimal(t.amount)

        progress = {}
        for category, budget_amount in categories.items():
            b_dec = to_decimal(budget_amount)
            a_dec = actual_expenses.get(category, Decimal('0'))
            pct = (a_dec / b_dec * Decimal('100')) if b_dec > 0 else Decimal('0')
            progress[category] = {
                'budget': float(round_decimal(b_dec, 2)),
                'actual': float(round_decimal(a_dec, 2)),
                'remaining': float(round_decimal(b_dec - a_dec, 2)),
                'percentage': float(round_decimal(pct, 1)),
                'overspent': a_dec > b_dec,
            }

        total_budget = to_decimal(budget.total_budget or 0)
        total_actual = sum(actual_expenses.values(), Decimal('0'))
        total_pct = (total_actual / total_budget * Decimal('100')) if total_budget > 0 else Decimal('0')
        return {
            'success': True,
            'progress': {
                'month': month_year,
                'total_budget': float(round_decimal(total_budget, 2)),
                'total_actual': float(round_decimal(total_actual, 2)),
                'total_remaining': float(round_decimal(total_budget - total_actual, 2)),
                'total_percentage': float(round_decimal(total_pct, 1)) if total_budget > 0 else 0,
                'category_progress': progress,
            },
        }

    def get_budget_suggestions(self, income: float, savings_target: int = 20, user: User | None = None) -> dict:
        user = user or self._current_user()
        if not user:
            return {'success': False, 'error': 'Not authenticated'}
        try:
            inc = to_decimal(income)
            target = to_decimal(savings_target)
        except ValueError:
            return {'success': False, 'error': 'Invalid numeric input'}

        if inc <= 0:
            return {'success': False, 'error': 'Income must be greater than zero'}
        if target < 0 or target > 90:
            return {'success': False, 'error': 'Savings target must be between 0% and 90%'}

        suggestions = IndianBudgetPlanner.compute_budget_suggestions(inc, target)
        return {
            'success': True,
            'income': round_money(inc, 2),
            'savings_target_percent': int(target) if target == int(target) else float(target),
            'suggestions': suggestions,
        }
