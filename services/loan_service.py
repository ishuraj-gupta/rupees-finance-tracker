"""Loan service for EMI calculations"""
from core.loan_calculator import IndianLoanEMICalculator


class LoanService:
    """Service for loan operations"""

    def __init__(self):
        self.calculator = IndianLoanEMICalculator()

    def calculate_emi(self, principal: float, annual_rate: float, tenure_years: int) -> dict:
        """Calculate loan EMI"""
        try:
            if principal <= 0 or annual_rate < 0 or tenure_years <= 0:
                return {'success': False, 'error': 'Invalid input values'}

            details = self.calculator.get_loan_breakup(principal, annual_rate, tenure_years)

            return {
                'success': True,
                'emi': details['emi'],
                'details': details
            }
        except Exception as e:
            return {'success': False, 'error': str(e)}

    def compare_loans(self, loans: list) -> dict:
        """Compare multiple loan options"""
        if not loans:
            return {'success': False, 'error': 'No loan data provided'}

        comparisons = self.calculator.compare_loans(loans)

        return {
            'success': True,
            'comparisons': comparisons,
            'best_option': comparisons[0] if comparisons else None
        }

    def check_affordability(self, monthly_income: float, existing_emis: float,
                            loan_amount: float, tenure_years: int, interest_rate: float) -> dict:
        """Check loan affordability based on income"""
        if monthly_income <= 0 or existing_emis < 0 or loan_amount <= 0 or tenure_years <= 0 or interest_rate < 0:
            return {'success': False, 'error': 'Invalid input values for affordability check'}

        proposed_emi = self.calculator.calculate_emi(loan_amount, interest_rate, tenure_years)

        # Indian banking norms: EMI should not exceed 40-50% of monthly income
        total_emi = existing_emis + proposed_emi
        emi_ratio = (total_emi / monthly_income) * 100 if monthly_income > 0 else 0

        affordability = {
            'monthly_income': monthly_income,
            'existing_emis': existing_emis,
            'proposed_emi': round(proposed_emi, 2),
            'total_emi': round(total_emi, 2),
            'emi_ratio': round(emi_ratio, 2),
            'is_affordable': emi_ratio <= 50,
            'recommended_max_emi': round(monthly_income * 0.4, 2),
            'risk_level': 'Low' if emi_ratio <= 40 else 'Medium' if emi_ratio <= 50 else 'High'
        }

        return {
            'success': True,
            'affordability': affordability
        }
