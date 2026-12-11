"""Budget planning module with structured household allocation for India"""
import json
import os
import re
import threading
from datetime import datetime

_BUDGET_LOCK = threading.Lock()


def _safe_user_key(user_id: str) -> str:
    return re.sub(r'[^A-Za-z0-9_.-]', '_', str(user_id or 'user'))


class IndianBudgetPlanner:
    def __init__(self, user_id, data_dir='user_data'):
        self.user_id = _safe_user_key(user_id)
        self.data_dir = data_dir
        self.data_file = os.path.join(data_dir, f'{self.user_id}_budgets.json')
        os.makedirs(data_dir, exist_ok=True)
        self.budgets = self.load_budgets()

    def load_budgets(self):
        """Load budgets from file"""
        if os.path.exists(self.data_file):
            try:
                with open(self.data_file, 'r', encoding='utf-8') as f:
                    content = f.read().strip()
                    data = json.loads(content) if content else {}
                    return data if isinstance(data, dict) else {}
            except Exception:
                return {}
        return {}

    def save_budgets(self):
        """Save budgets to file"""
        try:
            with _BUDGET_LOCK:
                os.makedirs(self.data_dir, exist_ok=True)
                with open(self.data_file, 'w', encoding='utf-8') as f:
                    json.dump(self.budgets, f, indent=2)
            return True
        except Exception:
            return False

    def create_budget(self, month_year, category_budgets):
        """Create monthly budget"""
        cleaned = {str(k): round(float(v), 2) for k, v in category_budgets.items() if float(v) >= 0}
        self.budgets[month_year] = {
            'categories': cleaned,
            'created_at': datetime.now().isoformat(),
            'total_budget': round(sum(cleaned.values()), 2)
        }
        return self.save_budgets()

    def get_budget_progress(self, month_year, actual_expenses):
        """Get budget vs actual comparison"""
        if month_year not in self.budgets:
            return None

        budget = self.budgets[month_year]
        progress = {}

        for category, budget_amount in budget['categories'].items():
            actual = actual_expenses.get(category, 0)
            percentage = (actual / budget_amount * 100) if budget_amount > 0 else 0

            progress[category] = {
                'budget': round(budget_amount, 2),
                'actual': round(actual, 2),
                'remaining': round(budget_amount - actual, 2),
                'percentage': round(percentage, 1),
                'overspent': actual > budget_amount
            }

        total_budget = budget['total_budget']
        total_actual = sum(actual_expenses.values())

        return {
            'month': month_year,
            'total_budget': round(total_budget, 2),
            'total_actual': round(total_actual, 2),
            'total_remaining': round(total_budget - total_actual, 2),
            'total_percentage': round((total_actual / total_budget * 100), 1) if total_budget > 0 else 0,
            'category_progress': progress
        }

    @staticmethod
    def compute_budget_suggestions(income, savings_target_percent=20):
        """Pure Decimal budget allocation calculation without filesystem I/O."""
        from decimal import Decimal
        from core.finance_tracker import round_decimal, to_decimal

        inc = to_decimal(income)
        pct = to_decimal(savings_target_percent)
        savings_target = round_decimal(inc * (pct / Decimal('100')), 2)
        expenses_target = inc - savings_target

        return {
            'Essentials': {
                'Rent/EMI': float(round_decimal(expenses_target * Decimal('0.30'), 2)),
                'Groceries': float(round_decimal(expenses_target * Decimal('0.18'), 2)),
                'Utilities': float(round_decimal(expenses_target * Decimal('0.09'), 2)),
                'Transportation': float(round_decimal(expenses_target * Decimal('0.08'), 2)),
                'Insurance': float(round_decimal(expenses_target * Decimal('0.05'), 2)),
            },
            'Lifestyle': {
                'Dining Out': float(round_decimal(expenses_target * Decimal('0.09'), 2)),
                'Entertainment': float(round_decimal(expenses_target * Decimal('0.07'), 2)),
                'Shopping': float(round_decimal(expenses_target * Decimal('0.07'), 2)),
                'Travel': float(round_decimal(expenses_target * Decimal('0.07'), 2)),
            },
            'Savings & Investments': {
                'Mutual Fund SIP': float(round_decimal(savings_target * Decimal('0.50'), 2)),
                'Stock Investments': float(round_decimal(savings_target * Decimal('0.30'), 2)),
                'Emergency Fund': float(round_decimal(savings_target * Decimal('0.20'), 2)),
            },
        }

    def get_budget_suggestions(self, income, savings_target_percent=20):
        """Get recommended budget allocation for Indian households"""
        return self.compute_budget_suggestions(income, savings_target_percent)
