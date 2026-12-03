"""Database-backed transaction, analytics, and financial reporting service"""
import math
import re
from collections import OrderedDict, defaultdict
from datetime import datetime, timedelta, timezone

from core.finance_tracker import GST_RATES, INDIAN_CATEGORIES, _current_fy_bounds
from db.database import db
from db.models import Transaction, User
from services.entitlement_service import get_authenticated_user


def _tx_to_dict(tx: Transaction) -> dict:
    return {
        'id': tx.id,
        'type': tx.type,
        'amount': round(float(tx.amount), 2),
        'category': tx.category,
        'date': tx.date,
        'description': tx.description or '',
        'timestamp': tx.created_at.isoformat() if tx.created_at else '',
        'month': tx.month,
        'year': tx.year,
        'currency': tx.currency or 'INR',
        'gst_amount': tx.gst_amount,
        'gst_rate': tx.gst_rate,
        'source': tx.source or 'manual',
    }


class TransactionService:
    """User-scoped transaction operations backed by SQLAlchemy."""

    @staticmethod
    def _current_user() -> User | None:
        return get_authenticated_user()

    def add_transaction(self, data: dict, user: User | None = None, source: str = 'manual') -> dict:
        user = user or self._current_user()
        if not user:
            return {'success': False, 'error': 'Not authenticated'}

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

            client_request_id = str(data.get('client_request_id') or '').strip()[:64] or None
            if client_request_id:
                existing = Transaction.query.filter_by(user_id=user.id, client_request_id=client_request_id).first()
                if existing:
                    return {'success': True, 'transaction': _tx_to_dict(existing), 'deduplicated': True}

            gst_amount = None
            gst_rate = None
            if tx_type == 'expense':
                rate = GST_RATES.get(category, GST_RATES['default'])
                if rate > 0:
                    gst_rate = float(rate)
                    gst_amount = round((amount * rate) / 100.0, 2)

            tx = Transaction(
                user_id=user.id,
                type=tx_type,
                amount=round(amount, 2),
                category=category[:64],
                date=parsed_date.strftime('%Y-%m-%d'),
                description=str(data.get('description') or '').strip()[:500],
                month=parsed_date.strftime('%Y-%m'),
                year=parsed_date.strftime('%Y'),
                currency='INR',
                gst_amount=gst_amount,
                gst_rate=gst_rate,
                source=source,
                client_request_id=client_request_id,
            )
            db.session.add(tx)
            db.session.commit()
            return {'success': True, 'transaction': _tx_to_dict(tx)}
        except ValueError:
            return {'success': False, 'error': 'Invalid amount or date format'}
        except Exception as e:
            db.session.rollback()
            return {'success': False, 'error': str(e)}

    def update_transaction(self, transaction_id: int, data: dict, user: User | None = None) -> dict:
        user = user or self._current_user()
        if not user:
            return {'success': False, 'error': 'Not authenticated'}

        tx = Transaction.query.filter_by(id=transaction_id, user_id=user.id).first()
        if not tx:
            return {'success': False, 'error': 'Transaction not found'}

        try:
            if 'type' in data:
                if data['type'] not in ('income', 'expense'):
                    return {'success': False, 'error': 'Invalid transaction type'}
                tx.type = data['type']

            if 'amount' in data:
                amount = float(str(data['amount']).replace(',', '').strip())
                if not math.isfinite(amount) or amount <= 0:
                    return {'success': False, 'error': 'Amount must be greater than zero'}
                tx.amount = round(amount, 2)

            if 'category' in data:
                cat = str(data['category'] or '').strip()
                if not cat:
                    return {'success': False, 'error': 'Category is required'}
                tx.category = cat[:64]

            if 'date' in data and data['date']:
                parsed_date = datetime.strptime(str(data['date'])[:10], '%Y-%m-%d')
                tx.date = parsed_date.strftime('%Y-%m-%d')
                tx.month = parsed_date.strftime('%Y-%m')
                tx.year = parsed_date.strftime('%Y')

            if 'description' in data:
                tx.description = str(data['description'] or '').strip()[:500]

            if tx.type == 'expense':
                rate = GST_RATES.get(tx.category, GST_RATES['default'])
                tx.gst_rate = float(rate) if rate > 0 else None
                tx.gst_amount = round((tx.amount * rate) / 100.0, 2) if rate > 0 else None
            else:
                tx.gst_rate = None
                tx.gst_amount = None

            db.session.commit()
            return {'success': True, 'transaction': _tx_to_dict(tx)}
        except ValueError:
            db.session.rollback()
            return {'success': False, 'error': 'Invalid amount or date format'}

    def delete_transaction(self, transaction_id: int, user: User | None = None) -> dict:
        user = user or self._current_user()
        if not user:
            return {'success': False, 'error': 'Not authenticated'}

        tx = Transaction.query.filter_by(id=transaction_id, user_id=user.id).first()
        if not tx:
            return {'success': False, 'error': 'Transaction not found'}

        db.session.delete(tx)
        db.session.commit()
        return {'success': True}

    def get_transactions(self, filters: dict | None = None, user: User | None = None) -> list:
        user = user or self._current_user()
        if not user:
            return []

        q = Transaction.query.filter_by(user_id=user.id)
        if filters:
            if filters.get('type') in ('income', 'expense'):
                q = q.filter(Transaction.type == filters['type'])
            if filters.get('month'):
                q = q.filter(Transaction.month == filters['month'])
            if filters.get('year'):
                q = q.filter(Transaction.year == filters['year'])
            if filters.get('category'):
                q = q.filter(Transaction.category == filters['category'])
            if filters.get('search'):
                term = f"%{filters['search'].strip()}%"
                q = q.filter((Transaction.description.ilike(term)) | (Transaction.category.ilike(term)))

        rows = q.order_by(Transaction.date.desc(), Transaction.id.desc()).all()
        return [_tx_to_dict(r) for r in rows]

    def get_stats(self, user: User | None = None) -> dict:
        user = user or self._current_user()
        if not user:
            return {}

        rows = Transaction.query.filter_by(user_id=user.id).all()
        fy_start, fy_end, fy_label = _current_fy_bounds()

        if not rows:
            return {
                'totals': {'income': 0, 'expense': 0, 'savings': 0, 'gst_paid': 0},
                'financial_year': {'income': 0, 'expense': 0, 'savings': 0, 'year': fy_label},
                'averages': {'monthly_income': 0, 'monthly_expense': 0, 'monthly_savings': 0},
                'metrics': {'savings_rate': 0, 'emergency_fund_months': 0, 'savings_ratio': 0, 'expense_ratio': 0},
                'categories': {'expense': {}, 'income': {}},
                'transaction_counts': {'total': 0, 'income': 0, 'expense': 0},
            }

        income_txs = [t for t in rows if t.type == 'income']
        expense_txs = [t for t in rows if t.type == 'expense']

        total_income = sum(t.amount for t in income_txs)
        total_expense = sum(t.amount for t in expense_txs)
        total_savings = total_income - total_expense

        fy_income = 0.0
        fy_expense = 0.0
        six_months_ago = datetime.now() - timedelta(days=180)
        monthly_recent = defaultdict(lambda: {'income': 0.0, 'expense': 0.0})

        for t in rows:
            try:
                tx_dt = datetime.strptime(str(t.date)[:10], '%Y-%m-%d')
                if fy_start <= tx_dt <= fy_end:
                    if t.type == 'income':
                        fy_income += t.amount
                    else:
                        fy_expense += t.amount
                if tx_dt >= six_months_ago:
                    if t.type == 'income':
                        monthly_recent[t.month]['income'] += t.amount
                    else:
                        monthly_recent[t.month]['expense'] += t.amount
            except Exception:
                continue

        months_count = max(1, len(monthly_recent))
        avg_monthly_income = sum(d['income'] for d in monthly_recent.values()) / months_count
        avg_monthly_expense = sum(d['expense'] for d in monthly_recent.values()) / months_count
        savings_rate = (total_savings / total_income * 100) if total_income > 0 else 0

        expense_by_cat = defaultdict(float)
        for t in expense_txs:
            expense_by_cat[t.category] += t.amount

        income_by_cat = defaultdict(float)
        for t in income_txs:
            income_by_cat[t.category] += t.amount

        gst_paid = sum((t.gst_amount or 0) for t in expense_txs)
        emergency_fund_months = (total_savings / avg_monthly_expense) if avg_monthly_expense > 0 else 0
        savings_to_income_ratio = (total_savings / total_income) if total_income > 0 else 0

        return {
            'totals': {
                'income': round(total_income, 2),
                'expense': round(total_expense, 2),
                'savings': round(total_savings, 2),
                'gst_paid': round(gst_paid, 2),
            },
            'financial_year': {
                'income': round(fy_income, 2),
                'expense': round(fy_expense, 2),
                'savings': round(fy_income - fy_expense, 2),
                'year': fy_label,
            },
            'averages': {
                'monthly_income': round(avg_monthly_income, 2),
                'monthly_expense': round(avg_monthly_expense, 2),
                'monthly_savings': round(avg_monthly_income - avg_monthly_expense, 2),
            },
            'metrics': {
                'savings_rate': round(savings_rate, 1),
                'emergency_fund_months': round(emergency_fund_months, 1),
                'savings_ratio': round(savings_to_income_ratio, 2),
                'expense_ratio': round(total_expense / total_income, 2) if total_income > 0 else 0,
            },
            'categories': {
                'expense': dict(sorted(expense_by_cat.items(), key=lambda x: x[1], reverse=True)[:10]),
                'income': dict(sorted(income_by_cat.items(), key=lambda x: x[1], reverse=True)[:5]),
            },
            'transaction_counts': {
                'total': len(rows),
                'income': len(income_txs),
                'expense': len(expense_txs),
            },
        }

    def get_monthly_data(self, months: int = 6, user: User | None = None) -> dict:
        user = user or self._current_user()
        if not user:
            return {'months': [], 'income': [], 'expense': [], 'savings': []}

        rows = Transaction.query.filter_by(user_id=user.id).all()
        monthly_totals = defaultdict(lambda: {'income': 0.0, 'expense': 0.0, 'savings': 0.0})
        for t in rows:
            if not re.match(r'^\d{4}-\d{2}$', t.month or ''):
                continue
            if t.type == 'income':
                monthly_totals[t.month]['income'] += t.amount
            else:
                monthly_totals[t.month]['expense'] += t.amount

        for m in monthly_totals:
            monthly_totals[m]['savings'] = monthly_totals[m]['income'] - monthly_totals[m]['expense']

        sorted_months = sorted(monthly_totals.keys())[-months:]
        return {
            'months': [datetime.strptime(m, '%Y-%m').strftime('%b %y') for m in sorted_months],
            'raw_months': sorted_months,
            'income': [round(monthly_totals[m]['income'], 2) for m in sorted_months],
            'expense': [round(monthly_totals[m]['expense'], 2) for m in sorted_months],
            'savings': [round(monthly_totals[m]['savings'], 2) for m in sorted_months],
        }

    def get_daily_data(self, days: int = 30, user: User | None = None) -> dict:
        user = user or self._current_user()
        if not user:
            return {'dates': [], 'balances': []}

        rows = Transaction.query.filter_by(user_id=user.id).order_by(Transaction.date.asc()).all()
        daily_balance = OrderedDict()
        end_date = datetime.now()
        start_date = end_date - timedelta(days=days - 1)
        cur = start_date
        while cur <= end_date:
            daily_balance[cur.strftime('%Y-%m-%d')] = 0.0
            cur += timedelta(days=1)

        by_day = defaultdict(list)
        for r in rows:
            by_day[r.date].append(r)

        running = 0.0
        for d in daily_balance:
            for t in by_day.get(d, []):
                running += t.amount if t.type == 'income' else -t.amount
            daily_balance[d] = round(running, 2)

        return {
            'dates': [datetime.strptime(d, '%Y-%m-%d').strftime('%d %b') for d in daily_balance],
            'balances': list(daily_balance.values()),
        }

    def get_reports_summary(self, user: User | None = None) -> dict:
        user = user or self._current_user()
        if not user:
            return {}
        stats = self.get_stats(user)
        monthly = self.get_monthly_data(12, user)
        rows = Transaction.query.filter_by(user_id=user.id).all()

        gst_by_category = defaultdict(float)
        for t in rows:
            if t.type == 'expense' and (t.gst_amount or 0) > 0:
                gst_by_category[t.category] += t.gst_amount

        return {
            'stats': stats,
            'monthly_series': monthly,
            'gst_breakdown': [
                {'category': k, 'gst_amount': round(v, 2)}
                for k, v in sorted(gst_by_category.items(), key=lambda x: x[1], reverse=True)
            ],
            'categories_reference': INDIAN_CATEGORIES,
        }

    def export_data(self, user: User | None = None) -> dict:
        user = user or self._current_user()
        if not user:
            return {}
        return {
            'transactions': self.get_transactions(user=user),
            'stats': self.get_stats(user=user),
            'export_date': datetime.now(timezone.utc).isoformat(),
            'currency': 'INR',
        }

    def clear_data(self, user: User | None = None) -> dict:
        user = user or self._current_user()
        if not user:
            return {'success': False, 'error': 'Not authenticated'}
        Transaction.query.filter_by(user_id=user.id).delete()
        db.session.commit()
        return {'success': True, 'message': 'All data cleared'}
