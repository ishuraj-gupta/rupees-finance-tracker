"""Loan EMI & affordability API endpoints (Free & above)"""
from flask import Blueprint, jsonify, request

from core.security import csrf_protect, get_json_dict, rate_limit
from services.entitlement_service import require_feature
from services.loan_service import LoanService

loan_bp = Blueprint('loan', __name__)
loan_service = LoanService()


@loan_bp.route('/loan/calculate-emi', methods=['POST'])
@require_feature('loan_emi_calculator', 'free')
@csrf_protect
@rate_limit(120, 60, 'loan_calc')
def api_calculate_emi():
    data = get_json_dict()
    try:
        principal = float(data.get('principal', 0))
        annual_rate = float(data.get('annual_rate', 0))
        tenure_years = int(data.get('tenure_years', 0))
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'Invalid loan input values'}), 400

    result = loan_service.calculate_emi(principal, annual_rate, tenure_years)
    return jsonify(result), (200 if result.get('success') else 400)


@loan_bp.route('/loan/compare', methods=['POST'])
@require_feature('loan_emi_calculator', 'free')
@csrf_protect
@rate_limit(60, 60, 'loan_calc')
def api_compare_loans():
    data = get_json_dict()
    loans = data.get('loans', [])
    result = loan_service.compare_loans(loans)
    return jsonify(result), (200 if result.get('success') else 400)


@loan_bp.route('/loan/affordability', methods=['POST'])
@require_feature('loan_affordability', 'free')
@csrf_protect
@rate_limit(60, 60, 'loan_calc')
def api_check_affordability():
    data = get_json_dict()
    try:
        monthly_income = float(data.get('monthly_income', 0))
        existing_emis = float(data.get('existing_emis', 0))
        loan_amount = float(data.get('loan_amount', 0))
        tenure_years = int(data.get('tenure_years', 20))
        interest_rate = float(data.get('interest_rate', 8.5))
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'Invalid affordability input values'}), 400

    result = loan_service.check_affordability(
        monthly_income, existing_emis, loan_amount, tenure_years, interest_rate
    )
    return jsonify(result), (200 if result.get('success') else 400)
