"""Loan service for EMI calculations using Decimal precision."""
from decimal import Decimal

from core.finance_tracker import round_decimal, round_money, to_decimal
from core.loan_calculator import IndianLoanEMICalculator


class LoanService:
    """Service for loan operations"""

    def __init__(self):
        self.calculator = IndianLoanEMICalculator()

    def calculate_emi(self, principal: float, annual_rate: float, tenure_years: int) -> dict:
        """Calculate loan EMI"""
        try:
            p = to_decimal(principal)
            r = to_decimal(annual_rate)
            t = int(tenure_years)
            if p <= 0 or r < 0 or t <= 0:
                return {'success': False, 'error': 'Invalid input values'}
            if p > Decimal('1000000000000') or r > Decimal('100') or t > 50:
                return {'success': False, 'error': 'Loan parameters exceed supported limits'}

            details = self.calculator.get_loan_breakup(p, r, t)

            return {
                'success': True,
                'emi': details['emi'],
                'details': details,
            }
        except Exception as e:
            return {'success': False, 'error': str(e)}

    def compare_loans(self, loans: list) -> dict:
        """Compare multiple loan options"""
        if not isinstance(loans, list) or not loans:
            return {'success': False, 'error': 'No loan data provided'}
        if len(loans) > 20:
            return {'success': False, 'error': 'Compare at most 20 loans at a time'}

        try:
            comparisons = self.calculator.compare_loans(loans)
        except Exception as e:
            return {'success': False, 'error': str(e)}

        return {
            'success': True,
            'comparisons': comparisons,
            'best_option': comparisons[0] if comparisons else None,
        }

    def check_affordability(self, monthly_income: float, existing_emis: float,
                            loan_amount: float, tenure_years: int, interest_rate: float) -> dict:
        """Check loan affordability based on income using Decimal precision."""
        try:
            inc = to_decimal(monthly_income)
            ex_emi = to_decimal(existing_emis)
            amt = to_decimal(loan_amount)
            rate = to_decimal(interest_rate)
            t = int(tenure_years)
        except (ValueError, TypeError):
            return {'success': False, 'error': 'Invalid input values for affordability check'}

        if inc <= 0 or ex_emi < 0 or amt <= 0 or t <= 0 or rate < 0:
            return {'success': False, 'error': 'Invalid input values for affordability check'}
        if amt > Decimal('1000000000000') or rate > Decimal('100') or t > 50:
            return {'success': False, 'error': 'Loan parameters exceed supported limits'}

        proposed_emi = to_decimal(self.calculator.calculate_emi(amt, rate, t))

        # Indian banking norms: total EMI should not exceed 40-50% of monthly income
        total_emi = ex_emi + proposed_emi
        emi_ratio = (total_emi / inc) * Decimal('100') if inc > 0 else Decimal('0')
        emi_ratio_val = float(round_decimal(emi_ratio, 2))

        affordability = {
            'monthly_income': round_money(inc, 2),
            'existing_emis': round_money(ex_emi, 2),
            'proposed_emi': round_money(proposed_emi, 2),
            'total_emi': round_money(total_emi, 2),
            'emi_ratio': emi_ratio_val,
            'is_affordable': emi_ratio <= Decimal('50'),
            'recommended_max_emi': round_money(inc * Decimal('0.40'), 2),
            'risk_level': 'Low' if emi_ratio <= Decimal('40') else 'Medium' if emi_ratio <= Decimal('50') else 'High',
        }

        return {
            'success': True,
            'affordability': affordability,
        }
