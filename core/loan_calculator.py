"""Loan EMI calculator with Indian tax benefits using Decimal precision."""
from decimal import Decimal, ROUND_HALF_UP, localcontext

from core.finance_tracker import round_decimal, round_money, to_decimal


class IndianLoanEMICalculator:
    @staticmethod
    def calculate_emi(principal, annual_rate, tenure_years):
        """Calculate EMI for Indian loans using Decimal precision."""
        p = to_decimal(principal)
        r = to_decimal(annual_rate)
        t = to_decimal(tenure_years)
        tenure_months = int((t * Decimal('12')).to_integral_value(rounding=ROUND_HALF_UP))
        if p <= 0 or t <= 0 or tenure_months <= 0 or r < 0:
            raise ValueError("Invalid loan parameters")
        if p > Decimal('1000000000000') or r > Decimal('100') or t > Decimal('50'):
            raise ValueError("Loan parameters exceed supported limits")

        if r == 0:
            return round_money(p / Decimal(tenure_months), 2)

        with localcontext() as ctx:
            ctx.prec = 34
            monthly_rate = r / Decimal('1200')
            factor = (Decimal('1') + monthly_rate) ** tenure_months
            emi = (p * monthly_rate * factor) / (factor - Decimal('1'))
            return float(emi.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))

    @staticmethod
    def get_loan_breakup(principal, annual_rate, tenure_years):
        """Get detailed loan breakup with Year-1 amortized Section 24 & 80C estimates."""
        p = to_decimal(principal)
        r = to_decimal(annual_rate)
        t = to_decimal(tenure_years)
        emi = IndianLoanEMICalculator.calculate_emi(p, r, t)
        emi_dec = to_decimal(emi)
        tenure_months = int((t * Decimal('12')).to_integral_value(rounding=ROUND_HALF_UP))

        total_payment = emi_dec * Decimal(tenure_months)
        total_interest = total_payment - p

        # Year-1 monthly amortization schedule for Indian annual Sec 24(b) & 80C limits
        with localcontext() as ctx:
            ctx.prec = 34
            monthly_rate = r / Decimal('1200')
            balance = p
            year1_interest = Decimal('0')
            year1_principal = Decimal('0')
            for _ in range(min(12, tenure_months)):
                if balance <= 0:
                    break
                m_interest = (balance * monthly_rate).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
                m_principal = min(balance, max(Decimal('0'), emi_dec - m_interest))
                year1_interest += m_interest
                year1_principal += m_principal
                balance -= m_principal

        sec24 = min(Decimal('200000'), year1_interest)
        sec80c = min(Decimal('150000'), year1_principal)
        tax_benefits = {
            'section_24': float(round_decimal(sec24, 2)),
            'section_80c': float(round_decimal(sec80c, 2)),
            'total_benefit': float(round_decimal(sec24 + sec80c, 2)),
        }

        principal_per_month = p / Decimal(tenure_months)
        affordability_ratio = (
            float(round_decimal((emi_dec / principal_per_month) * Decimal('100'), 2))
            if principal_per_month > 0
            else 0.0
        )

        return {
            'emi': emi,
            'total_payment': float(round_decimal(total_payment, 2)),
            'total_interest': float(round_decimal(total_interest, 2)),
            'principal': float(round_decimal(p, 2)),
            'interest_percentage': float(round_decimal((total_interest / p) * Decimal('100'), 2)),
            'tax_benefits': tax_benefits,
            'affordability_ratio': affordability_ratio,
        }

    @staticmethod
    def compare_loans(loans_data):
        """Compare multiple loan options"""
        comparisons = []

        for loan in loans_data:
            details = IndianLoanEMICalculator.get_loan_breakup(
                loan['principal'],
                loan['annual_rate'],
                loan['tenure_years']
            )

            comparisons.append({
                'bank': loan.get('bank', 'Unknown'),
                'rate': loan['annual_rate'],
                'tenure': loan['tenure_years'],
                'emi': details['emi'],
                'total_interest': details['total_interest'],
                'total_payment': details['total_payment'],
                'tax_benefit': details['tax_benefits']['total_benefit']
            })

        comparisons.sort(key=lambda x: x['total_payment'])
        return comparisons
