"""Loan EMI calculator with Indian tax benefits"""


class IndianLoanEMICalculator:
    @staticmethod
    def calculate_emi(principal, annual_rate, tenure_years):
        """Calculate EMI for Indian loans"""
        tenure_months = tenure_years * 12
        if principal <= 0 or tenure_months <= 0 or annual_rate < 0:
            raise ValueError("Invalid loan parameters")

        monthly_rate = annual_rate / 12 / 100

        if monthly_rate == 0:
            return round(principal / tenure_months, 2)

        emi = (principal * monthly_rate * (1 + monthly_rate) ** tenure_months) / \
              ((1 + monthly_rate) ** tenure_months - 1)

        return round(emi, 2)

    @staticmethod
    def get_loan_breakup(principal, annual_rate, tenure_years):
        """Get detailed loan breakup"""
        emi = IndianLoanEMICalculator.calculate_emi(principal, annual_rate, tenure_years)
        tenure_months = tenure_years * 12

        total_payment = emi * tenure_months
        total_interest = total_payment - principal

        # Indian tax benefit calculation (Section 24, 80C)
        tax_benefits = {
            'section_24': round(min(200000, total_interest * 0.3), 2),
            'section_80c': round(min(150000, principal * 0.2), 2),
            'total_benefit': 0
        }
        tax_benefits['total_benefit'] = round(
            tax_benefits['section_24'] + tax_benefits['section_80c'], 2
        )

        principal_per_month = principal / tenure_months
        affordability_ratio = round((emi / principal_per_month) * 100, 2) if principal_per_month > 0 else 0

        return {
            'emi': emi,
            'total_payment': round(total_payment, 2),
            'total_interest': round(total_interest, 2),
            'principal': round(principal, 2),
            'interest_percentage': round((total_interest / principal * 100), 2),
            'tax_benefits': tax_benefits,
            'affordability_ratio': affordability_ratio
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
