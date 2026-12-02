"""Budget service"""
from collections import defaultdict
from finance_app.dependencies import get_user_budget_planner, get_user_tracker


class BudgetService:
    """Service for budget operations"""

    @staticmethod
    def get_budget_planner():
        """Get user's budget planner"""
        return get_user_budget_planner()

    @staticmethod
    def get_tracker():
        """Get user's finance tracker"""
        return get_user_tracker()

    def create_budget(self, month_year: str, category_budgets: dict) -> dict:
        """Create a monthly budget"""
        planner = self.get_budget_planner()
        if not planner:
            return {'success': False, 'error': 'Not authenticated'}

        success = planner.create_budget(month_year, category_budgets)
        total = sum(float(v) for v in category_budgets.values())
        return {
            'success': success,
            'month': month_year,
            'total_budget': round(total, 2)
        }

    def get_budget_progress(self, month_year: str) -> dict:
        """Get budget progress for a month"""
        planner = self.get_budget_planner()
        tracker = self.get_tracker()

        if not planner or not tracker:
            return {'success': False, 'error': 'Not authenticated'}

        transactions = tracker.get_transactions({'month': month_year})
        actual_expenses = defaultdict(float)

        for t in transactions:
            if t.get('type') == 'expense':
                actual_expenses[t['category']] += t['amount']

        progress = planner.get_budget_progress(month_year, dict(actual_expenses))

        if not progress:
            return {'success': False, 'error': 'No budget found for this month'}

        return {'success': True, 'progress': progress}

    def get_budget_suggestions(self, income: float, savings_target: int = 20) -> dict:
        """Get recommended budget allocation"""
        planner = self.get_budget_planner()
        if not planner:
            return {'success': False, 'error': 'Not authenticated'}

        if income <= 0:
            return {'success': False, 'error': 'Income must be greater than zero'}
        if savings_target < 0 or savings_target > 90:
            return {'success': False, 'error': 'Savings target must be between 0% and 90%'}

        suggestions = planner.get_budget_suggestions(income, savings_target)

        return {
            'success': True,
            'income': income,
            'savings_target_percent': savings_target,
            'suggestions': suggestions
        }
