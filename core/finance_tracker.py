"""Core Indian Finance Tracker with transaction management"""
import json
import math
import os
import re
import threading
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from collections import defaultdict, OrderedDict


def to_decimal(value, default: str = '0') -> Decimal:
    """Convert numeric input to a finite Decimal safely."""
    if isinstance(value, Decimal):
        d = value
    elif value is None or value == '':
        d = Decimal(default)
    else:
        try:
            d = Decimal(str(value).replace(',', '').strip())
        except (InvalidOperation, ValueError, TypeError) as exc:
            raise ValueError('Invalid numeric amount') from exc
    if not d.is_finite():
        raise ValueError('Numeric value must be finite')
    return d


def round_money(value, places: int = 2) -> float:
    """Quantize monetary values with financial ROUND_HALF_UP precision."""
    q = Decimal('1') if places <= 0 else Decimal(f"0.{'0' * (places - 1)}1")
    return float(to_decimal(value).quantize(q, rounding=ROUND_HALF_UP))


def round_decimal(value, places: int = 2) -> Decimal:
    """Quantize a Decimal value with ROUND_HALF_UP."""
    q = Decimal('1') if places <= 0 else Decimal(f"0.{'0' * (places - 1)}1")
    return to_decimal(value).quantize(q, rounding=ROUND_HALF_UP)

_TRACKER_LOCK = threading.Lock()

# Indian Categories Configuration
INDIAN_CATEGORIES = {
    'income': [
        'Salary', 'Business Income', 'Freelance', 'Rental Income',
        'Investments', 'Dividends', 'Interest', 'Bonus',
        'Gifts', 'Refunds', 'Other Income'
    ],
    'expense': [
        # Essential
        'Rent/EMI', 'Groceries', 'Electricity Bill', 'Water Bill',
        'Gas Cylinder', 'Mobile Recharge', 'Internet Bill',
        'Transportation', 'Fuel', 'Medical Expenses',

        # Lifestyle
        'Dining Out', 'Entertainment', 'Shopping', 'Clothing',
        'Education', 'Books', 'Subscription Services',

        # Indian Specific
        'Domestic Help', 'Society Maintenance', 'Insurance Premium',
        'Mutual Fund SIP', 'Stock Investments', 'Gold Purchase',
        'Festival Expenses', 'Wedding Expenses', 'Donations',

        # Miscellaneous
        'Repairs & Maintenance', 'Travel', 'Personal Care',
        'Gifts', 'Other Expenses'
    ]
}

# GST Rates for common items (for tax calculation in India)
GST_RATES = {
    'Groceries': 0,             # Essential groceries (mostly GST exempt)
    'Restaurants': 5,
    'Dining Out': 5,            # Restaurant services (5% GST)
    'Mobile Recharge': 18,
    'Internet Bill': 18,
    'Electricity Bill': 0,      # Exempt
    'Water Bill': 0,            # Exempt
    'Rent/EMI': 0,              # Residential rent / loan EMI exempt
    'Insurance Premium': 0,     # Excluded / financial protection tracking
    'Mutual Fund SIP': 0,       # Investment exempt
    'Stock Investments': 0,     # Securities exempt
    'Education': 0,             # Exempt
    'Medical Expenses': 0,      # Healthcare exempt
    'Donations': 0,             # Exempt
    'Gifts': 0,                 # Exempt
    'Domestic Help': 0,         # Household service exempt
    'Society Maintenance': 0,   # Exempt
    'Gold Purchase': 3,         # Bullion & jewellery 3% GST slab
    'Shopping': 12,
    'Clothing': 5,
    'Entertainment': 18,
    'Fuel': 28,
    'Travel': 5,
    'default': 18
}


def _safe_user_key(user_id: str) -> str:
    return re.sub(r'[^A-Za-z0-9_.-]', '_', str(user_id or 'user'))


def _current_fy_bounds(now: datetime | None = None):
    now = now or datetime.now()
    if now.month >= 4:
        start = datetime(now.year, 4, 1)
        end = datetime(now.year + 1, 3, 31)
    else:
        start = datetime(now.year - 1, 4, 1)
        end = datetime(now.year, 3, 31)
    label = f"{start.year}-{end.year % 100:02d}"
    return start, end, label


class IndianFinanceTracker:
    def __init__(self, user_id, data_dir='user_data'):
        self.user_id = _safe_user_key(user_id)
        self.data_dir = data_dir
        self.data_file = os.path.join(data_dir, f'{self.user_id}_finance.json')
        self.transactions = []

        os.makedirs(data_dir, exist_ok=True)
        self.load_data()

    def load_data(self):
        """Load Indian financial data"""
        if os.path.exists(self.data_file):
            try:
                with open(self.data_file, 'r', encoding='utf-8') as f:
                    content = f.read().strip()
                    data = json.loads(content) if content else {}
                    self.transactions = data.get('transactions', [])
            except Exception as e:
                print(f"Error loading data: {e}")
                self.transactions = []
        else:
            self.transactions = []
            self.save_data()

    def save_data(self):
        """Save data with Indian formatting"""
        try:
            with _TRACKER_LOCK:
                os.makedirs(self.data_dir, exist_ok=True)
                with open(self.data_file, 'w', encoding='utf-8') as f:
                    json.dump({
                        'transactions': self.transactions,
                        'last_updated': datetime.now().isoformat(),
                        'currency': 'INR',
                        'user_id': self.user_id
                    }, f, indent=2, default=str)
            return True
        except Exception as e:
            print(f"Error saving data: {e}")
            return False

    def add_transaction(self, data):
        """Add transaction with Indian context"""
        try:
            tx_type = data.get('type')
            if tx_type not in ('income', 'expense'):
                return {'success': False, 'error': 'Invalid transaction type'}

            amount_str = str(data.get('amount', '')).replace(',', '').strip()
            amount = float(amount_str)
            if not math.isfinite(amount) or amount <= 0:
                return {'success': False, 'error': 'Amount must be greater than zero'}

            category = str(data.get('category', '')).strip()
            if not category:
                return {'success': False, 'error': 'Category is required'}

            date_str = str(data.get('date') or datetime.now().strftime('%Y-%m-%d')).strip()
            parsed_date = datetime.strptime(date_str[:10], '%Y-%m-%d')

            existing_ids = {t.get('id') for t in self.transactions}
            transaction_id = int(datetime.now().timestamp() * 1000)
            while transaction_id in existing_ids:
                transaction_id += 1

            transaction = {
                'id': transaction_id,
                'type': tx_type,
                'amount': round(amount, 2),
                'category': category,
                'date': parsed_date.strftime('%Y-%m-%d'),
                'description': str(data.get('description') or '').strip(),
                'timestamp': datetime.now().isoformat(),
                'month': parsed_date.strftime('%Y-%m'),
                'year': parsed_date.strftime('%Y'),
                'currency': 'INR'
            }

            if transaction['type'] == 'expense':
                gst_rate = GST_RATES.get(transaction['category'], GST_RATES['default'])
                if gst_rate > 0:
                    transaction['gst_amount'] = round((amount * gst_rate) / 100, 2)
                    transaction['gst_rate'] = gst_rate

            self.transactions.append(transaction)
            self.save_data()
            return {'success': True, 'transaction': transaction}
        except ValueError:
            return {'success': False, 'error': 'Invalid amount or date format'}
        except Exception as e:
            return {'success': False, 'error': str(e)}

    def delete_transaction(self, transaction_id):
        """Delete transaction"""
        original_count = len(self.transactions)
        self.transactions = [t for t in self.transactions if t.get('id') != transaction_id]

        if len(self.transactions) < original_count:
            self.save_data()
            return {'success': True}
        return {'success': False, 'error': 'Transaction not found'}

    def get_transactions(self, filters=None):
        """Get filtered transactions"""
        filtered = self.transactions

        if filters:
            if filters.get('type'):
                filtered = [t for t in filtered if t.get('type') == filters['type']]
            if filters.get('month'):
                filtered = [
                    t for t in filtered
                    if (t.get('month') or str(t.get('date', ''))[:7]) == filters['month']
                ]
            if filters.get('year'):
                filtered = [
                    t for t in filtered
                    if (t.get('year') or str(t.get('date', ''))[:4]) == filters['year']
                ]

        return sorted(
            filtered,
            key=lambda x: (x.get('date', ''), x.get('id', 0)),
            reverse=True
        )

    def calculate_statistics(self):
        """Calculate Indian financial statistics"""
        if not self.transactions:
            return self.get_empty_stats()

        financial_year_start, financial_year_end, fy_label = _current_fy_bounds()

        income_transactions = [t for t in self.transactions if t.get('type') == 'income']
        expense_transactions = [t for t in self.transactions if t.get('type') == 'expense']

        total_income = sum(t['amount'] for t in income_transactions)
        total_expense = sum(t['amount'] for t in expense_transactions)
        total_savings = total_income - total_expense

        def _parse_tx_date(tx):
            return datetime.strptime(str(tx.get('date', ''))[:10], '%Y-%m-%d')

        fy_income = 0.0
        fy_expense = 0.0
        for t in self.transactions:
            try:
                tx_dt = _parse_tx_date(t)
                if financial_year_start <= tx_dt <= financial_year_end:
                    if t['type'] == 'income':
                        fy_income += t['amount']
                    else:
                        fy_expense += t['amount']
            except Exception:
                continue
        fy_savings = fy_income - fy_expense

        six_months_ago = datetime.now() - timedelta(days=180)
        recent_transactions = []
        for t in self.transactions:
            try:
                if _parse_tx_date(t) >= six_months_ago:
                    recent_transactions.append(t)
            except Exception:
                continue

        monthly_data = defaultdict(lambda: {'income': 0.0, 'expense': 0.0})
        for t in recent_transactions:
            month = t.get('month') or str(t.get('date', ''))[:7]
            if t['type'] == 'income':
                monthly_data[month]['income'] += t['amount']
            else:
                monthly_data[month]['expense'] += t['amount']

        months_count = max(1, len(monthly_data))
        avg_monthly_income = sum(d['income'] for d in monthly_data.values()) / months_count
        avg_monthly_expense = sum(d['expense'] for d in monthly_data.values()) / months_count

        savings_rate = (total_savings / total_income * 100) if total_income > 0 else 0

        expense_by_category = defaultdict(float)
        for t in expense_transactions:
            expense_by_category[t['category']] += t['amount']

        income_by_category = defaultdict(float)
        for t in income_transactions:
            income_by_category[t['category']] += t['amount']

        gst_paid = sum(t.get('gst_amount', 0) for t in expense_transactions)

        emergency_fund_months = (total_savings / avg_monthly_expense) if avg_monthly_expense > 0 else 0
        savings_to_income_ratio = (total_savings / total_income) if total_income > 0 else 0

        return {
            'totals': {
                'income': round(total_income, 2),
                'expense': round(total_expense, 2),
                'savings': round(total_savings, 2),
                'gst_paid': round(gst_paid, 2)
            },
            'financial_year': {
                'income': round(fy_income, 2),
                'expense': round(fy_expense, 2),
                'savings': round(fy_savings, 2),
                'year': fy_label
            },
            'averages': {
                'monthly_income': round(avg_monthly_income, 2),
                'monthly_expense': round(avg_monthly_expense, 2),
                'monthly_savings': round(avg_monthly_income - avg_monthly_expense, 2)
            },
            'metrics': {
                'savings_rate': round(savings_rate, 1),
                'emergency_fund_months': round(emergency_fund_months, 1),
                'savings_ratio': round(savings_to_income_ratio, 2),
                'expense_ratio': round(total_expense / total_income, 2) if total_income > 0 else 0
            },
            'categories': {
                'expense': dict(sorted(expense_by_category.items(),
                                       key=lambda x: x[1], reverse=True)[:10]),
                'income': dict(sorted(income_by_category.items(),
                                      key=lambda x: x[1], reverse=True)[:5])
            },
            'transaction_counts': {
                'total': len(self.transactions),
                'income': len(income_transactions),
                'expense': len(expense_transactions)
            }
        }

    def get_empty_stats(self):
        """Return empty statistics structure"""
        _, _, fy_label = _current_fy_bounds()
        return {
            'totals': {'income': 0, 'expense': 0, 'savings': 0, 'gst_paid': 0},
            'financial_year': {'income': 0, 'expense': 0, 'savings': 0, 'year': fy_label},
            'averages': {'monthly_income': 0, 'monthly_expense': 0, 'monthly_savings': 0},
            'metrics': {'savings_rate': 0, 'emergency_fund_months': 0,
                        'savings_ratio': 0, 'expense_ratio': 0},
            'categories': {'expense': {}, 'income': {}},
            'transaction_counts': {'total': 0, 'income': 0, 'expense': 0}
        }

    def get_monthly_data(self, months=6):
        """Get monthly data for charts"""
        monthly_totals = defaultdict(lambda: {'income': 0.0, 'expense': 0.0, 'savings': 0.0})

        for t in self.transactions:
            month = t.get('month') or str(t.get('date', ''))[:7]
            if not re.match(r'^\d{4}-\d{2}$', month):
                continue
            if t['type'] == 'income':
                monthly_totals[month]['income'] += t['amount']
            else:
                monthly_totals[month]['expense'] += t['amount']

        for month in monthly_totals:
            monthly_totals[month]['savings'] = (
                monthly_totals[month]['income'] - monthly_totals[month]['expense']
            )

        sorted_months = sorted(monthly_totals.keys())[-months:]

        return {
            'months': [datetime.strptime(m, '%Y-%m').strftime('%b %y') for m in sorted_months],
            'income': [monthly_totals[m]['income'] for m in sorted_months],
            'expense': [monthly_totals[m]['expense'] for m in sorted_months],
            'savings': [monthly_totals[m]['savings'] for m in sorted_months]
        }

    def get_daily_data(self, days=30):
        """Get daily balance data"""
        daily_balance = OrderedDict()
        end_date = datetime.now()
        start_date = end_date - timedelta(days=days - 1)

        current_date = start_date
        while current_date <= end_date:
            date_str = current_date.strftime('%Y-%m-%d')
            daily_balance[date_str] = 0
            current_date += timedelta(days=1)

        running_balance = 0
        for date_str in daily_balance.keys():
            day_transactions = [
                t for t in self.transactions
                if t['date'] == date_str
            ]

            for t in day_transactions:
                if t['type'] == 'income':
                    running_balance += t['amount']
                else:
                    running_balance -= t['amount']

            daily_balance[date_str] = running_balance

        display_dates = [
            datetime.strptime(d, '%Y-%m-%d').strftime('%d %b')
            for d in daily_balance.keys()
        ]

        return {
            'dates': display_dates,
            'balances': list(daily_balance.values())
        }

    @staticmethod
    def get_categories():
        """Get Indian categories"""
        return INDIAN_CATEGORIES

    @staticmethod
    def get_gst_rates():
        """Get GST rates"""
        return GST_RATES
