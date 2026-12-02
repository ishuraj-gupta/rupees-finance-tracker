"""Loan API endpoints"""
from flask import Blueprint, request, jsonify
from services.loan_service import LoanService
from services.auth_service import AuthService

loan_bp = Blueprint('loan', __name__)
loan_service = LoanService()
auth_service = AuthService()


def require_auth():
    """Check authentication"""
    if not auth_service.is_authenticated():
        return jsonify({'error': 'Not authenticated'}), 401
    return None


@loan_bp.route('/loan/calculate-emi', methods=['POST'])
def api_calculate_emi():
    """Calculate loan EMI"""
    auth_check = require_auth()
    if auth_check:
        return auth_check

    data = request.get_json(silent=True) or {}
    try:
        principal = float(data.get('principal', 0))
        annual_rate = float(data.get('annual_rate', 0))
        tenure_years = int(data.get('tenure_years', 0))
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'Invalid loan input values'}), 400

    result = loan_service.calculate_emi(principal, annual_rate, tenure_years)
    status = 200 if result.get('success') else 400
    return jsonify(result), status


@loan_bp.route('/loan/compare', methods=['POST'])
def api_compare_loans():
    """Compare multiple loan options"""
    auth_check = require_auth()
    if auth_check:
        return auth_check

    data = request.get_json(silent=True) or {}
    loans = data.get('loans', [])

    result = loan_service.compare_loans(loans)
    status = 200 if result.get('success') else 400
    return jsonify(result), status


@loan_bp.route('/loan/affordability', methods=['POST'])
def api_check_affordability():
    """Check loan affordability based on income"""
    auth_check = require_auth()
    if auth_check:
        return auth_check

    data = request.get_json(silent=True) or {}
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
    status = 200 if result.get('success') else 400
    return jsonify(result), status
