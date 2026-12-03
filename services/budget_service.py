"""Database-backed monthly budget planning service (Free tier & shared)"""
import json
from collections import defaultdict

from core.budget_manager import IndianBudgetPlanner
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

        cleaned = {str(k): round(float(v), 2) for k, v in category_budgets.items() if float(v) >= 0}
        total = round(sum(cleaned.values()), 2)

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
        db.session.commit()

        return {
            'success': True,
            'month': month_year,
            'total_budget': total,
        }

    def get_budget_progress(self, month_year: str, user: User | None = None) -> dict:
        user = user or self._current_user()
        if not user:
            return {'success': False, 'error': 'Not authenticated'}

        budget = Budget.query.filter_by(user_id=user.id, month_year=month_year).first()
        if not budget:
            return {'success': False, 'error': 'No budget found for this month'}

        categories = json.loads(budget.categories_json or '{}')
        expenses = Transaction.query.filter_by(user_id=user.id, month=month_year, type='expense').all()
        actual_expenses = defaultdict(float)
        for t in expenses:
            actual_expenses[t.category] += t.amount

        progress = {}
        for category, budget_amount in categories.items():
            actual = actual_expenses.get(category, 0.0)
            pct = (actual / budget_amount * 100) if budget_amount > 0 else 0.0
            progress[category] = {
                'budget': round(budget_amount, 2),
                'actual': round(actual, 2),
                'remaining': round(budget_amount - actual, 2),
                'percentage': round(pct, 1),
                'overspent': actual > budget_amount,
            }

        total_budget = float(budget.total_budget or 0)
        total_actual = sum(actual_expenses.values())
        return {
            'success': True,
            'progress': {
                'month': month_year,
                'total_budget': round(total_budget, 2),
                'total_actual': round(total_actual, 2),
                'total_remaining': round(total_budget - total_actual, 2),
                'total_percentage': round((total_actual / total_budget * 100), 1) if total_budget > 0 else 0,
                'category_progress': progress,
            },
        }

    def get_budget_suggestions(self, income: float, savings_target: int = 20, user: User | None = None) -> dict:
        user = user or self._current_user()
        if not user:
            return {'success': False, 'error': 'Not authenticated'}
        if income <= 0:
            return {'success': False, 'error': 'Income must be greater than zero'}
        if savings_target < 0 or savings_target > 90:
            return {'success': False, 'error': 'Savings target must be between 0% and 90%'}

        planner = IndianBudgetPlanner(user.username)
        suggestions = planner.get_budget_suggestions(income, savings_target)
        return {
            'success': True,
            'income': income,
            'savings_target_percent': savings_target,
            'suggestions': suggestions,
        }
