"""AI Budget Planner service (Pro & above) with real provider integration and strict rules"""
import calendar
import json
import math
import re
import secrets
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal

import httpx
from flask import current_app

from core.audit import log_audit
from core.finance_tracker import round_decimal, to_decimal
from core.observability import traced_span
from core.resilience import CircuitOpenError, get_breaker, resilient_call
from db.database import db
from db.models import AIBudgetPlan, Transaction, User
from services.budget_service import BudgetService

ALLOWED_PERIODS = ('daily', 'weekly', 'monthly')
DISCLAIMER = (
    'These figures are automated planning suggestions generated from your inputs and recorded '
    'transactions, not regulated or guaranteed financial advice.'
)


def _strip_code_fences(text: str) -> str:
    text = (text or '').strip()
    if text.startswith('```'):
        lines = text.splitlines()
        if lines and lines[0].startswith('```'):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith('```'):
            lines = lines[:-1]
        text = '\n'.join(lines).strip()
    return text


class AIBudgetService:
    """AI-powered Daily, Weekly, and Monthly Budget Planner (no Loan/EMI logic)."""

    @staticmethod
    def _build_real_context(user: User, month_year: str, monthly_income: float,
                            fixed_expenses: float, variable_expenses: float,
                            savings_target_percent: float) -> tuple[dict, list[str]]:
        txs = Transaction.query.filter_by(user_id=user.id).order_by(Transaction.date.desc()).all()
        month_txs = [t for t in txs if t.month == month_year]

        recorded_income = sum((to_decimal(t.amount) for t in month_txs if t.type == 'income'), Decimal('0'))
        recorded_expenses = sum((to_decimal(t.amount) for t in month_txs if t.type == 'expense'), Decimal('0'))

        by_category = defaultdict(lambda: Decimal('0'))
        for t in month_txs:
            if t.type == 'expense':
                by_category[t.category] += to_decimal(t.amount)

        missing = []
        if not txs:
            missing.append('No recorded transactions exist yet; recommendations rely on your manually entered income and expense estimates.')
        elif not month_txs:
            missing.append(f'No transactions are recorded specifically for {month_year}; historical entries from other months are summarized instead.')
        if fixed_expenses <= 0:
            missing.append('Fixed monthly expenses were provided as ₹0.')
        if variable_expenses <= 0:
            missing.append('Variable monthly expenses were provided as ₹0.')

        # Days in target month for accurate daily/weekly breakdown
        try:
            yr, mo = map(int, month_year.split('-'))
            days_in_month = calendar.monthrange(yr, mo)[1]
        except Exception:
            days_in_month = 30

        inc_dec = to_decimal(monthly_income)
        fix_dec = to_decimal(fixed_expenses)
        var_dec = to_decimal(variable_expenses)
        sav_pct = to_decimal(savings_target_percent)
        discretionary_pool = max(Decimal('0'), inc_dec * (Decimal('1') - sav_pct / Decimal('100')))

        context = {
            'month_year': month_year,
            'days_in_month': days_in_month,
            'monthly_income': float(round_decimal(inc_dec, 2)),
            'fixed_expenses': float(round_decimal(fix_dec, 2)),
            'variable_expenses': float(round_decimal(var_dec, 2)),
            'savings_target_percent': float(round_decimal(sav_pct, 1)),
            'target_savings_amount': float(round_decimal(inc_dec * sav_pct / Decimal('100'), 2)),
            'spendable_monthly_budget': float(round_decimal(discretionary_pool, 2)),
            'recorded_transaction_count': len(txs),
            'recorded_month_income': float(round_decimal(recorded_income, 2)),
            'recorded_month_expenses': float(round_decimal(recorded_expenses, 2)),
            'recorded_category_spend': {
                k: float(round_decimal(v, 2))
                for k, v in sorted(by_category.items(), key=lambda x: x[1], reverse=True)[:10]
            },
        }
        return context, missing

    @staticmethod
    def _call_ai_provider(prompt: str) -> tuple[dict, str, str]:
        """Call configured AI provider (Gemini or OpenAI) and return parsed dict, provider, model."""
        provider = current_app.config.get('AI_PROVIDER', 'gemini')
        model = current_app.config.get('AI_MODEL', 'gemini-2.5-flash')
        timeout = float(current_app.config.get('AI_TIMEOUT_SECONDS', 20))

        if provider == 'openai':
            api_key = current_app.config.get('OPENAI_API_KEY')
            if not api_key:
                raise RuntimeError('AI_PROVIDER_NOT_CONFIGURED:OPENAI_API_KEY')
            model_name = model if model.startswith('gpt') else 'gpt-4o-mini'
            breaker = get_breaker('ai_provider', failure_threshold=5, recovery_timeout=30.0)
            with traced_span('ai_provider.openai', {'model': model_name}):
                resp = resilient_call(
                    breaker,
                    lambda: httpx.post(
                        'https://api.openai.com/v1/chat/completions',
                        headers={'Authorization': f'Bearer {api_key}', 'Content-Type': 'application/json'},
                        json={
                            'model': model_name,
                            'response_format': {'type': 'json_object'},
                            'messages': [
                                {'role': 'system', 'content': 'You are an Indian personal finance budgeting assistant. Respond with strict JSON only.'},
                                {'role': 'user', 'content': prompt},
                            ],
                            'temperature': 0.2,
                        },
                        timeout=timeout,
                    ),
                    idempotent=False,
                )
            resp.raise_for_status()
            raw_text = resp.json()['choices'][0]['message']['content']
            return json.loads(_strip_code_fences(raw_text)), 'openai', model_name

        # Default: Gemini REST API
        api_key = current_app.config.get('GEMINI_API_KEY')
        if not api_key:
            raise RuntimeError('AI_PROVIDER_NOT_CONFIGURED:GEMINI_API_KEY')

        url = f'https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent'
        breaker = get_breaker('ai_provider', failure_threshold=5, recovery_timeout=30.0)
        with traced_span('ai_provider.gemini', {'model': model}):
            resp = resilient_call(
                breaker,
                lambda: httpx.post(
                    url,
                    headers={'x-goog-api-key': api_key, 'Content-Type': 'application/json'},
                    json={
                        'contents': [{'parts': [{'text': prompt}]}],
                        'generationConfig': {
                            'responseMimeType': 'application/json',
                            'temperature': 0.2,
                        },
                    },
                    timeout=timeout,
                ),
                idempotent=False,
            )
        resp.raise_for_status()
        data = resp.json()
        raw_text = data['candidates'][0]['content']['parts'][0]['text']
        return json.loads(_strip_code_fences(raw_text)), 'gemini', model

    @staticmethod
    def validate_ai_response(raw: dict, context: dict, missing_notes: list[str]) -> dict:
        """Validate and normalize structured AI output with exact daily/weekly/monthly arithmetic."""
        if not isinstance(raw, dict):
            raise ValueError('AI response must be a JSON object')

        monthly_budget = float(raw.get('recommended_monthly_budget', context['spendable_monthly_budget']))
        if not math.isfinite(monthly_budget) or monthly_budget <= 0:
            monthly_budget = context['spendable_monthly_budget']

        days = max(28, int(context['days_in_month']))
        weekly_allowance = float(raw.get('weekly_spending_allowance', monthly_budget / 4.33))
        if not math.isfinite(weekly_allowance) or weekly_allowance < 0:
            weekly_allowance = monthly_budget / 4.33
        daily_allowance = float(raw.get('daily_spending_allowance', monthly_budget / days))
        if not math.isfinite(daily_allowance) or daily_allowance < 0:
            daily_allowance = monthly_budget / days
        savings_amount = float(raw.get('recommended_savings_amount', context['target_savings_amount']))
        if not math.isfinite(savings_amount) or savings_amount < 0:
            savings_amount = context['target_savings_amount']

        cat_allocs = raw.get('category_allocations')
        if not isinstance(cat_allocs, dict) or not cat_allocs:
            raise ValueError('AI response missing category_allocations')

        cleaned_allocs = {}
        for cat, amt in cat_allocs.items():
            # Strictly exclude loan/EMI management from AI budget module
            if 'emi' in str(cat).lower() or 'loan' in str(cat).lower():
                continue
            fval = float(amt)
            if not math.isfinite(fval):
                continue
            val = round(max(0.0, fval), 2)
            cleaned_allocs[str(cat)] = val

        if not cleaned_allocs:
            raise ValueError('AI response produced no valid non-loan category allocations')

        def _str_list(key):
            items = raw.get(key, [])
            if not isinstance(items, list):
                return []
            return [str(x).strip() for x in items if str(x).strip()][:8]

        alerts = []
        recorded_cats = context.get('recorded_category_spend', {})
        for cat, limit_amt in cleaned_allocs.items():
            actual = recorded_cats.get(cat, 0.0)
            if limit_amt > 0 and actual > limit_amt:
                alerts.append(f'Overspending alert: {cat} is at ₹{actual:,.2f} vs ₹{limit_amt:,.2f} limit.')

        return {
            'recommended_monthly_budget': round(monthly_budget, 2),
            'weekly_spending_allowance': round(weekly_allowance, 2),
            'daily_spending_allowance': round(daily_allowance, 2),
            'recommended_savings_amount': round(savings_amount, 2),
            'category_allocations': cleaned_allocs,
            'spending_recommendations': _str_list('spending_recommendations'),
            'improvement_suggestions': _str_list('improvement_suggestions'),
            'deviation_alerts': alerts + _str_list('deviation_alerts'),
            'missing_data_notes': missing_notes,
            'data_basis': {
                'uses_recorded_transactions': context['recorded_transaction_count'] > 0,
                'recorded_month_expenses': context['recorded_month_expenses'],
                'recorded_month_income': context['recorded_month_income'],
                'bank_account_connected': False,
            },
            'disclaimer': DISCLAIMER,
        }

    def generate_plan(self, user: User, data: dict) -> tuple[dict, int]:
        try:
            monthly_income = float(to_decimal(data.get('monthly_income', 0)))
            fixed_expenses = float(to_decimal(data.get('fixed_expenses', 0) or 0))
            variable_expenses = float(to_decimal(data.get('variable_expenses', 0) or 0))
            savings_target = float(to_decimal(data.get('savings_target', 20)))
        except (TypeError, ValueError):
            return {'success': False, 'error': 'Invalid numeric values provided'}, 400

        period_type = str(data.get('period_type', 'monthly')).lower()
        if period_type not in ALLOWED_PERIODS:
            return {'success': False, 'error': 'period_type must be daily, weekly, or monthly'}, 400

        if monthly_income <= 0 or fixed_expenses < 0 or variable_expenses < 0 or savings_target < 0 or savings_target > 90:
            return {'success': False, 'error': 'Enter positive income, non-negative expenses, and savings target between 0% and 90%'}, 400

        month_year = str(data.get('month_year') or datetime.now(timezone.utc).strftime('%Y-%m')).strip()[:7]
        if not re.match(r'^\d{4}-(0[1-9]|1[0-2])$', month_year):
            return {'success': False, 'error': 'Invalid month_year format (expected YYYY-MM)'}, 400
        financial_goals = str(data.get('financial_goals') or '').strip()[:500]

        context, missing_notes = self._build_real_context(
            user, month_year, monthly_income, fixed_expenses, variable_expenses, savings_target
        )

        prompt = (
            "Generate a realistic Indian household budget plan in JSON.\n"
            "Rules:\n"
            "- Do NOT include loans or EMIs in category_allocations.\n"
            "- Never invent transactions or claim bank access.\n"
            "- Compute daily, weekly, and monthly spending limits in INR.\n"
            f"Focus period: {period_type}\n"
            f"Financial goals: {financial_goals or 'General savings and disciplined spending'}\n"
            f"User financial context JSON: {json.dumps(context)}\n"
            "Return JSON with exact keys:\n"
            "recommended_monthly_budget (number), weekly_spending_allowance (number), "
            "daily_spending_allowance (number), recommended_savings_amount (number), "
            "category_allocations (object mapping category name to INR amount), "
            "spending_recommendations (array of strings), improvement_suggestions (array of strings), "
            "deviation_alerts (array of strings)."
        )

        try:
            raw_ai, provider_name, model_name = self._call_ai_provider(prompt)
            validated = self.validate_ai_response(raw_ai, context, missing_notes)
        except CircuitOpenError as exc:
            return {'success': False, 'error': str(exc), 'code': 'AI_CIRCUIT_OPEN'}, 503
        except RuntimeError as exc:
            if 'AI_PROVIDER_NOT_CONFIGURED' in str(exc):
                missing_key = str(exc).split(':')[-1]
                return {
                    'success': False,
                    'error': f'AI provider is not configured on the server ({missing_key} missing).',
                    'code': 'AI_PROVIDER_NOT_CONFIGURED',
                    'missing_env': [missing_key],
                }, 503
            return {'success': False, 'error': str(exc)}, 502
        except httpx.TimeoutException:
            return {'success': False, 'error': 'AI provider timed out. Please try again.', 'code': 'AI_TIMEOUT'}, 504
        except Exception:
            return {'success': False, 'error': 'AI budget generation failed. Please retry.', 'code': 'AI_PROVIDER_ERROR'}, 502

        plan_uid = f"aip_{secrets.token_hex(8)}"
        record = AIBudgetPlan(
            plan_uid=plan_uid,
            user_id=user.id,
            period_type=period_type,
            month_year=month_year,
            monthly_income=monthly_income,
            fixed_expenses=fixed_expenses,
            variable_expenses=variable_expenses,
            savings_target_percent=savings_target,
            financial_goals=financial_goals,
            provider_name=provider_name,
            model_name=model_name,
            plan_json=json.dumps(validated),
            missing_data_notes=json.dumps(missing_notes),
        )
        db.session.add(record)
        db.session.commit()

        log_audit('AI_BUDGET_GENERATED', user_id=user.id, actor_email=user.email,
                  resource_type='ai_budget_plan', resource_id=plan_uid,
                  details={'provider': provider_name, 'period_type': period_type, 'month_year': month_year})

        return {
            'success': True,
            'plan_uid': plan_uid,
            'period_type': period_type,
            'month_year': month_year,
            'provider': provider_name,
            'model': model_name,
            'plan': validated,
        }, 200

    @staticmethod
    def list_plans(user: User) -> list[dict]:
        rows = (
            AIBudgetPlan.query
            .filter_by(user_id=user.id)
            .order_by(AIBudgetPlan.created_at.desc())
            .limit(20)
            .all()
        )
        return [
            {
                'plan_uid': r.plan_uid,
                'period_type': r.period_type,
                'month_year': r.month_year,
                'monthly_income': r.monthly_income,
                'savings_target_percent': r.savings_target_percent,
                'provider': r.provider_name,
                'model': r.model_name,
                'applied_to_budget': bool(r.applied_to_budget),
                'plan': json.loads(r.plan_json or '{}'),
                'created_at': r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ]

    @staticmethod
    def apply_plan_to_budget(user: User, plan_uid: str, custom_allocations: dict | None = None) -> tuple[dict, int]:
        record = AIBudgetPlan.query.filter_by(user_id=user.id, plan_uid=plan_uid).first()
        if not record:
            return {'success': False, 'error': 'AI budget plan not found'}, 404

        plan_data = json.loads(record.plan_json or '{}')
        allocations = custom_allocations if isinstance(custom_allocations, dict) and custom_allocations else plan_data.get('category_allocations', {})
        if not allocations:
            return {'success': False, 'error': 'No category allocations to apply'}, 400

        res = BudgetService().create_budget(record.month_year, allocations, user=user)
        if res.get('success'):
            record.applied_to_budget = True
            db.session.commit()
        return res, 200 if res.get('success') else 400
