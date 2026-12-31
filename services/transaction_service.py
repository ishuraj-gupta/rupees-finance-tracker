"""Database-backed transaction, analytics, and financial reporting service"""
import re
from collections import OrderedDict, defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from core.finance_tracker import GST_RATES, INDIAN_CATEGORIES, _current_fy_bounds, round_decimal, round_money, to_decimal
from db.database import db
from db.models import Transaction, User
from services.entitlement_service import get_authenticated_user


def resolve_workspace(explicit: str | None = None) -> str:
    val = str(explicit or '').strip().lower()
    if not val:
        try:
            from flask import has_request_context, request
            if has_request_context():
                val = (
                    request.args.get('workspace')
                    or request.headers.get('X-Workspace')
                    or ''
                ).strip().lower()
        except Exception:
            val = ''
    return 'business' if val == 'business' else 'personal'


def _tx_to_dict(tx: Transaction) -> dict:
    return {
        'id': tx.id,
        'type': tx.type,
        'amount': round_money(tx.amount, 2),
        'category': tx.category,
        'date': tx.date,
        'description': tx.description or '',
        'timestamp': tx.created_at.isoformat() if tx.created_at else '',
        'month': tx.month,
        'year': tx.year,
        'currency': tx.currency or 'INR',
        'gst_amount': round_money(tx.gst_amount, 2) if tx.gst_amount is not None else None,
        'gst_rate': tx.gst_rate,
        'source': tx.source or 'manual',
        'workspace_type': getattr(tx, 'workspace_type', 'personal') or 'personal',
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

            amount_dec = round_decimal(to_decimal(data.get('amount', '')), 2)
            if amount_dec <= 0:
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
                rate = Decimal(str(GST_RATES.get(category, GST_RATES['default'])))
                if rate > 0:
                    gst_rate = float(rate)
                    gst_amount = float(round_decimal((amount_dec * rate) / Decimal('100'), 2))

            workspace_type = resolve_workspace(data.get('workspace') or data.get('workspace_type'))
            tx = Transaction(
                user_id=user.id,
                type=tx_type,
                amount=float(amount_dec),
                category=category[:64],
                date=parsed_date.strftime('%Y-%m-%d'),
                description=str(data.get('description') or '').strip()[:500],
                month=parsed_date.strftime('%Y-%m'),
                year=parsed_date.strftime('%Y'),
                currency='INR',
                gst_amount=gst_amount,
                gst_rate=gst_rate,
                source=source,
                workspace_type=workspace_type,
                client_request_id=client_request_id,
            )
            db.session.add(tx)
            db.session.commit()
            return {'success': True, 'transaction': _tx_to_dict(tx)}
        except IntegrityError:
            db.session.rollback()
            if client_request_id:
                existing = Transaction.query.filter_by(user_id=user.id, client_request_id=client_request_id).first()
                if existing:
                    return {'success': True, 'transaction': _tx_to_dict(existing), 'deduplicated': True}
            return {'success': False, 'error': 'Duplicate transaction request rejected.'}
        except ValueError:
            return {'success': False, 'error': 'Invalid amount or date format'}
        except Exception:
            db.session.rollback()
            return {'success': False, 'error': 'Unable to save transaction right now.'}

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
                amount_dec = round_decimal(to_decimal(data['amount']), 2)
                if amount_dec <= 0:
                    return {'success': False, 'error': 'Amount must be greater than zero'}
                tx.amount = float(amount_dec)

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
                rate = Decimal(str(GST_RATES.get(tx.category, GST_RATES['default'])))
                tx.gst_rate = float(rate) if rate > 0 else None
                tx.gst_amount = float(round_decimal((to_decimal(tx.amount) * rate) / Decimal('100'), 2)) if rate > 0 else None
            else:
                tx.gst_rate = None
                tx.gst_amount = None

            db.session.commit()
            return {'success': True, 'transaction': _tx_to_dict(tx)}
        except ValueError:
            db.session.rollback()
            return {'success': False, 'error': 'Invalid amount or date format'}
        except SQLAlchemyError:
            db.session.rollback()
            return {'success': False, 'error': 'Unable to update transaction right now.'}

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

    def _build_filtered_query(self, filters: dict | None, user: User):
        ws = resolve_workspace(filters.get('workspace') if filters else None)
        q = Transaction.query.filter_by(user_id=user.id, workspace_type=ws)
        if filters:
            if filters.get('type') in ('income', 'expense'):
                q = q.filter(Transaction.type == filters['type'])
            if filters.get('month'):
                q = q.filter(Transaction.month == filters['month'])
            if filters.get('year'):
                q = q.filter(Transaction.year == filters['year'])
            if filters.get('category'):
                q = q.filter(Transaction.category == filters['category'])
            if filters.get('start_date'):
                q = q.filter(Transaction.date >= str(filters['start_date'])[:10])
            if filters.get('end_date'):
                q = q.filter(Transaction.date <= str(filters['end_date'])[:10])
            if filters.get('search'):
                term = f"%{filters['search'].strip()}%"
                q = q.filter((Transaction.description.ilike(term)) | (Transaction.category.ilike(term)))
        return q.order_by(Transaction.date.desc(), Transaction.id.desc())

    def get_transactions(self, filters: dict | None = None, user: User | None = None) -> list:
        user = user or self._current_user()
        if not user:
            return []
        rows = self._build_filtered_query(filters, user).all()
        return [_tx_to_dict(r) for r in rows]

    def get_transactions_paginated(
        self,
        filters: dict | None = None,
        limit: int | None = None,
        offset: int = 0,
        user: User | None = None,
    ) -> dict:
        user = user or self._current_user()
        if not user:
            return {'transactions': [], 'total': 0, 'limit': limit, 'offset': offset, 'has_more': False}

        q = self._build_filtered_query(filters, user)
        safe_offset = max(0, int(offset or 0))

        if limit is not None:
            total = q.count()
            safe_limit = max(1, min(int(limit), 500))
            rows = q.offset(safe_offset).limit(safe_limit).all()
            has_more = (safe_offset + len(rows)) < total
        else:
            safe_limit = None
            rows = q.offset(safe_offset).all() if safe_offset else q.all()
            total = len(rows)
            has_more = False

        return {
            'transactions': [_tx_to_dict(r) for r in rows],
            'total': total,
            'limit': safe_limit,
            'offset': safe_offset,
            'has_more': has_more,
        }

    @staticmethod
    def _load_tx_tuples(user_id: int, workspace: str | None = None) -> list:
        """Fetch lightweight scalar column tuples to avoid ORM object hydration overhead."""
        ws = resolve_workspace(workspace)
        return (
            db.session.query(
                Transaction.type,
                Transaction.amount,
                Transaction.category,
                Transaction.date,
                Transaction.month,
                Transaction.gst_amount,
            )
            .filter(Transaction.user_id == user_id, Transaction.workspace_type == ws)
            .all()
        )

    def get_stats(self, user: User | None = None, _rows: list | None = None) -> dict:
        user = user or self._current_user()
        if not user:
            return {}

        rows = _rows if _rows is not None else self._load_tx_tuples(user.id)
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

        fy_start_s = fy_start.strftime('%Y-%m-%d')
        fy_end_s = fy_end.strftime('%Y-%m-%d')
        six_mo_s = (datetime.now() - timedelta(days=180)).strftime('%Y-%m-%d')

        total_income = Decimal('0')
        total_expense = Decimal('0')
        income_count = 0
        expense_count = 0
        fy_income = Decimal('0')
        fy_expense = Decimal('0')
        gst_paid = Decimal('0')
        monthly_recent = defaultdict(lambda: {'income': Decimal('0'), 'expense': Decimal('0')})
        expense_by_cat = defaultdict(lambda: Decimal('0'))
        income_by_cat = defaultdict(lambda: Decimal('0'))

        for tx_type, amount, category, date_val, month_val, gst_amount in rows:
            try:
                amt = to_decimal(amount)
            except Exception:
                continue

            if tx_type == 'income':
                total_income += amt
                income_count += 1
                income_by_cat[category] += amt
            else:
                total_expense += amt
                expense_count += 1
                expense_by_cat[category] += amt
                if gst_amount:
                    gst_paid += to_decimal(gst_amount)

            d_str = str(date_val)[:10] if date_val else ''
            if len(d_str) == 10 and d_str[4] == '-' and d_str[7] == '-':
                if fy_start_s <= d_str <= fy_end_s:
                    if tx_type == 'income':
                        fy_income += amt
                    else:
                        fy_expense += amt
                if d_str >= six_mo_s:
                    if tx_type == 'income':
                        monthly_recent[month_val]['income'] += amt
                    else:
                        monthly_recent[month_val]['expense'] += amt

        total_savings = total_income - total_expense
        now_d = datetime.now().date()
        cur_ym = now_d.strftime('%Y-%m')
        prev_y = now_d.year - (1 if now_d.month == 1 else 0)
        prev_m = 12 if now_d.month == 1 else now_d.month - 1
        prev_ym = f"{prev_y:04d}-{prev_m:02d}"
        cur_inc = monthly_recent.get(cur_ym, {}).get('income', Decimal('0'))
        cur_exp = monthly_recent.get(cur_ym, {}).get('expense', Decimal('0'))
        prev_inc = monthly_recent.get(prev_ym, {}).get('income', Decimal('0'))
        prev_exp = monthly_recent.get(prev_ym, {}).get('expense', Decimal('0'))

        def _pct_delta(cur_v: Decimal, prev_v: Decimal):
            if prev_v <= 0:
                return None
            return float(round_decimal(((cur_v - prev_v) / prev_v) * Decimal('100'), 1))

        cur_sav = cur_inc - cur_exp
        prev_sav = prev_inc - prev_exp
        mom_deltas = {
            'income_pct': _pct_delta(cur_inc, prev_inc),
            'expense_pct': _pct_delta(cur_exp, prev_exp),
            'savings_pct': _pct_delta(cur_sav, prev_sav) if prev_sav > 0 else None,
        }

        months_count = Decimal(max(1, len(monthly_recent)))
        avg_monthly_income = sum((d['income'] for d in monthly_recent.values()), Decimal('0')) / months_count
        avg_monthly_expense = sum((d['expense'] for d in monthly_recent.values()), Decimal('0')) / months_count
        savings_rate = (total_savings / total_income * Decimal('100')) if total_income > 0 else Decimal('0')

        emergency_fund_months = (total_savings / avg_monthly_expense) if avg_monthly_expense > 0 else Decimal('0')
        savings_to_income_ratio = (total_savings / total_income) if total_income > 0 else Decimal('0')
        expense_to_income_ratio = (total_expense / total_income) if total_income > 0 else Decimal('0')

        return {
            'totals': {
                'income': float(round_decimal(total_income, 2)),
                'expense': float(round_decimal(total_expense, 2)),
                'savings': float(round_decimal(total_savings, 2)),
                'gst_paid': float(round_decimal(gst_paid, 2)),
            },
            'financial_year': {
                'income': float(round_decimal(fy_income, 2)),
                'expense': float(round_decimal(fy_expense, 2)),
                'savings': float(round_decimal(fy_income - fy_expense, 2)),
                'year': fy_label,
            },
            'averages': {
                'monthly_income': float(round_decimal(avg_monthly_income, 2)),
                'monthly_expense': float(round_decimal(avg_monthly_expense, 2)),
                'monthly_savings': float(round_decimal(avg_monthly_income - avg_monthly_expense, 2)),
            },
            'metrics': {
                'savings_rate': float(round_decimal(savings_rate, 1)),
                'emergency_fund_months': float(round_decimal(emergency_fund_months, 1)),
                'savings_ratio': float(round_decimal(savings_to_income_ratio, 2)),
                'expense_ratio': float(round_decimal(expense_to_income_ratio, 2)),
            },
            'categories': {
                'expense': {k: float(round_decimal(v, 2)) for k, v in sorted(expense_by_cat.items(), key=lambda x: x[1], reverse=True)[:10]},
                'income': {k: float(round_decimal(v, 2)) for k, v in sorted(income_by_cat.items(), key=lambda x: x[1], reverse=True)[:5]},
            },
            'transaction_counts': {
                'total': income_count + expense_count,
                'income': income_count,
                'expense': expense_count,
            },
            'mom_deltas': mom_deltas,
        }

    def get_monthly_data(self, months: int = 6, user: User | None = None, _rows: list | None = None) -> dict:
        user = user or self._current_user()
        if not user:
            return {'months': [], 'income': [], 'expense': [], 'savings': []}

        rows = _rows if _rows is not None else self._load_tx_tuples(user.id)
        monthly_totals = defaultdict(lambda: {'income': Decimal('0'), 'expense': Decimal('0'), 'savings': Decimal('0')})
        for tx_type, amount, _category, _date_val, month_val, _gst_amount in rows:
            m = month_val or ''
            if len(m) != 7 or m[4] != '-' or not (m[:4].isdigit() and m[5:].isdigit()) or not (1 <= int(m[5:]) <= 12):
                continue
            amt = to_decimal(amount)
            if tx_type == 'income':
                monthly_totals[m]['income'] += amt
            else:
                monthly_totals[m]['expense'] += amt

        for m in monthly_totals:
            monthly_totals[m]['savings'] = monthly_totals[m]['income'] - monthly_totals[m]['expense']

        sorted_months = sorted(monthly_totals.keys())[-months:]
        return {
            'months': [datetime.strptime(m, '%Y-%m').strftime('%b %y') for m in sorted_months],
            'raw_months': sorted_months,
            'income': [float(round_decimal(monthly_totals[m]['income'], 2)) for m in sorted_months],
            'expense': [float(round_decimal(monthly_totals[m]['expense'], 2)) for m in sorted_months],
            'savings': [float(round_decimal(monthly_totals[m]['savings'], 2)) for m in sorted_months],
        }

    def get_daily_data(
        self,
        days: int = 30,
        user: User | None = None,
        period: str | None = None,
        start_date_str: str | None = None,
        end_date_str: str | None = None,
        include_future: bool = False,
    ) -> dict:
        user = user or self._current_user()
        if not user:
            return {'dates': [], 'balances': [], 'projected_balances': [], 'has_future': False}

        today = datetime.now().date()
        period_norm = (period or '').strip().lower()
        granularity = 'day'

        if period_norm == 'custom' and start_date_str and end_date_str:
            try:
                start_d = datetime.strptime(start_date_str, '%Y-%m-%d').date()
                end_d = datetime.strptime(end_date_str, '%Y-%m-%d').date()
            except ValueError:
                return {'success': False, 'error': 'Invalid date format. Use YYYY-MM-DD.'}, 400
            if end_d < start_d:
                start_d, end_d = end_d, start_d
            if (end_d - start_d).days > 1826:
                end_d = start_d + timedelta(days=1826)
            if (end_d - start_d).days > 90:
                granularity = 'month'
        elif period_norm == 'weekly':
            start_d = today - timedelta(days=6)
            end_d = today + timedelta(days=7) if include_future else today
        elif period_norm == 'yearly':
            # 12 months back through current month (plus +6 months if future enabled)
            m_idx = (today.year * 12 + (today.month - 1)) - 11
            start_d = datetime(m_idx // 12, (m_idx % 12) + 1, 1).date()
            if include_future:
                f_idx = (today.year * 12 + (today.month - 1)) + 6
                fy, fm = f_idx // 12, (f_idx % 12) + 1
                next_m = fm + 1 if fm < 12 else 1
                next_y = fy if fm < 12 else fy + 1
                end_d = datetime(next_y, next_m, 1).date() - timedelta(days=1)
            else:
                end_d = today
            granularity = 'month'
        else:
            period_norm = period_norm or 'monthly'
            start_d = today - timedelta(days=days - 1)
            end_d = today + timedelta(days=30) if include_future else today

        rows = (
            db.session.query(Transaction.date, Transaction.type, Transaction.amount, Transaction.category)
            .filter(Transaction.user_id == user.id)
            .order_by(Transaction.date.asc())
            .all()
        )

        by_day = defaultdict(list)
        cat_totals = defaultdict(lambda: Decimal('0'))
        opening_balance = Decimal('0')
        earliest_past_date = None
        total_past_net = Decimal('0')
        past_tx_count = 0
        period_income = Decimal('0')
        period_expense = Decimal('0')

        for date_val, tx_type, amount, category in rows:
            try:
                tx_d = datetime.strptime(date_val, '%Y-%m-%d').date()
            except (TypeError, ValueError):
                continue
            amt = to_decimal(amount)
            signed_amt = amt if tx_type == 'income' else -amt

            if tx_d <= today:
                past_tx_count += 1
                total_past_net += signed_amt
                if earliest_past_date is None or tx_d < earliest_past_date:
                    earliest_past_date = tx_d

            if tx_d < start_d:
                opening_balance += signed_amt
            elif start_d <= tx_d <= end_d:
                if tx_type == 'income':
                    period_income += amt
                else:
                    period_expense += amt
                    cat_totals[category or 'Other'] += amt
                by_day[date_val].append((tx_type, amt))

        has_sufficient_history = past_tx_count >= 2
        if earliest_past_date is not None and has_sufficient_history:
            hist_span = max(1, (today - earliest_past_date).days + 1)
            hist_daily_net = total_past_net / Decimal(hist_span)
        else:
            hist_daily_net = Decimal('0')

        labels = []
        balances = []
        daily_income = []
        daily_expense = []
        projected_balances = []
        running = opening_balance
        projected_running = None
        last_actual_idx = -1
        any_future = end_d > today
        projection_status = (
            'computed' if (any_future and has_sufficient_history)
            else ('insufficient_data' if any_future else 'disabled')
        )

        if granularity == 'day':
            cur = start_d
            while cur <= end_d:
                d_str = cur.strftime('%Y-%m-%d')
                d_inc = Decimal('0')
                d_exp = Decimal('0')
                for tx_type, amt in by_day.get(d_str, ()):
                    if tx_type == 'income':
                        running += amt
                        d_inc += amt
                    else:
                        running -= amt
                        d_exp += amt
                val = float(round_decimal(running, 2))
                labels.append(cur.strftime('%d %b %y') if start_d.year != end_d.year else cur.strftime('%d %b'))
                balances.append(val)
                daily_income.append(float(round_decimal(d_inc, 2)))
                daily_expense.append(float(round_decimal(d_exp, 2)))
                if cur <= today:
                    projected_balances.append(None)
                    last_actual_idx = len(balances) - 1
                    projected_running = running
                else:
                    if projected_running is None:
                        projected_running = running
                    projected_running += hist_daily_net
                    projected_balances.append(float(round_decimal(projected_running, 2)))
                cur += timedelta(days=1)
        else:
            by_month = defaultdict(list)
            for d_str, items in by_day.items():
                by_month[d_str[:7]].extend(items)
            cur_idx = start_d.year * 12 + (start_d.month - 1)
            end_idx = end_d.year * 12 + (end_d.month - 1)
            today_idx = today.year * 12 + (today.month - 1)
            while cur_idx <= end_idx:
                cy, cm = cur_idx // 12, (cur_idx % 12) + 1
                m_str = f"{cy:04d}-{cm:02d}"
                m_inc = Decimal('0')
                m_exp = Decimal('0')
                for tx_type, amt in by_month.get(m_str, ()):
                    if tx_type == 'income':
                        running += amt
                        m_inc += amt
                    else:
                        running -= amt
                        m_exp += amt
                val = float(round_decimal(running, 2))
                labels.append(datetime(cy, cm, 1).strftime('%b %y'))
                balances.append(val)
                daily_income.append(float(round_decimal(m_inc, 2)))
                daily_expense.append(float(round_decimal(m_exp, 2)))
                if cur_idx <= today_idx:
                    projected_balances.append(None)
                    last_actual_idx = len(balances) - 1
                    projected_running = running
                else:
                    if projected_running is None:
                        projected_running = running
                    projected_running += hist_daily_net * Decimal('30')
                    projected_balances.append(float(round_decimal(projected_running, 2)))
                cur_idx += 1

        if projection_status == 'computed' and 0 <= last_actual_idx < len(projected_balances):
            projected_balances[last_actual_idx] = balances[last_actual_idx]
        elif projection_status != 'computed':
            projected_balances = []

        projected_end = next(
            (x for x in reversed(projected_balances) if x is not None),
            balances[-1] if balances else float(round_decimal(opening_balance, 2)),
        )

        cat_breakdown = []
        if period_expense > 0:
            for cname, camt in sorted(cat_totals.items(), key=lambda x: x[1], reverse=True)[:6]:
                pct = float(round_decimal((camt / period_expense) * Decimal('100'), 1))
                cat_breakdown.append({
                    'category': cname,
                    'amount': float(round_decimal(camt, 2)),
                    'pct': pct,
                })

        actual_days = max(1, (min(end_d, today) - start_d).days + 1)
        avg_daily_spend = float(round_decimal(period_expense / Decimal(actual_days), 2))

        return {
            'dates': labels,
            'balances': balances,
            'daily_income': daily_income,
            'daily_expense': daily_expense,
            'projected_balances': projected_balances,
            'has_future': any_future,
            'has_transactions': len(rows) > 0,
            'past_tx_count': past_tx_count,
            'projection_status': projection_status,
            'period': period_norm,
            'granularity': granularity,
            'start_date': start_d.strftime('%Y-%m-%d'),
            'end_date': end_d.strftime('%Y-%m-%d'),
            'category_breakdown': cat_breakdown,
            'summary': {
                'opening_balance': float(round_decimal(opening_balance, 2)),
                'period_income': float(round_decimal(period_income, 2)),
                'period_expense': float(round_decimal(period_expense, 2)),
                'net_change': float(round_decimal(period_income - period_expense, 2)),
                'ending_balance': balances[-1] if balances else 0.0,
                'projected_end_balance': projected_end,
                'avg_daily_net': float(round_decimal(hist_daily_net, 2)),
                'avg_daily_spend': avg_daily_spend,
            },
        }

    def get_reports_summary(self, user: User | None = None, fy: str | None = None) -> dict:
        user = user or self._current_user()
        if not user:
            return {}
        rows = self._load_tx_tuples(user.id)
        fys = set()
        for _t, _a, _c, d_val, _m, _g in rows:
            ds = str(d_val or '')[:10]
            if len(ds) == 10 and ds[4] == '-' and ds[7] == '-':
                y_n, m_n = int(ds[:4]), int(ds[5:7])
                fy_start_y = y_n if m_n >= 4 else y_n - 1
                fys.add(f"{fy_start_y}-{str(fy_start_y + 1)[-2:]}")
        now_d = datetime.now().date()
        cur_fy_y = now_d.year if now_d.month >= 4 else now_d.year - 1
        fys.add(f"{cur_fy_y}-{str(cur_fy_y + 1)[-2:]}")
        available_fys = sorted(fys, reverse=True)

        filtered_rows = rows
        selected_fy = (fy or '').strip()
        if selected_fy and re.match(r'^\d{4}-\d{2}$', selected_fy):
            sy = int(selected_fy[:4])
            fy_s = f"{sy:04d}-04-01"
            fy_e = f"{sy + 1:04d}-03-31"
            filtered_rows = [r for r in rows if fy_s <= str(r[3] or '')[:10] <= fy_e]
        else:
            selected_fy = 'all'

        stats = self.get_stats(user, _rows=filtered_rows)
        monthly = self.get_monthly_data(12, user, _rows=filtered_rows)

        gst_by_category = defaultdict(lambda: Decimal('0'))
        for tx_type, _amount, category, _date_val, _month_val, gst_amount in filtered_rows:
            if tx_type == 'expense' and (gst_amount or 0) > 0:
                gst_by_category[category] += to_decimal(gst_amount)

        return {
            'stats': stats,
            'monthly_series': monthly,
            'gst_breakdown': [
                {'category': k, 'gst_amount': float(round_decimal(v, 2))}
                for k, v in sorted(gst_by_category.items(), key=lambda x: x[1], reverse=True)
            ],
            'categories_reference': INDIAN_CATEGORIES,
            'selected_fy': selected_fy,
            'available_fys': available_fys,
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
        from core.audit import log_audit
        user = user or self._current_user()
        if not user:
            return {'success': False, 'error': 'Not authenticated'}
        ws = resolve_workspace()
        deleted = Transaction.query.filter_by(user_id=user.id, workspace_type=ws).delete()
        db.session.commit()
        log_audit('TRANSACTIONS_CLEARED', user_id=user.id, actor_email=user.email,
                  resource_type='transaction', details={'deleted_count': int(deleted or 0)})
        return {
            'success': True,
            'deleted_transactions': int(deleted or 0),
            'message': 'All transactions cleared. Budgets, AI plans, and account settings were preserved.',
        }
