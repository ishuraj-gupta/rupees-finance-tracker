"""Budget API endpoints"""
from flask import Blueprint, request, jsonify
from services.budget_service import BudgetService
from services.auth_service import AuthService

budget_bp = Blueprint('budget', __name__)
budget_service = BudgetService()
auth_service = AuthService()


def require_auth():
    """Check authentication"""
    if not auth_service.is_authenticated():
        return jsonify({'error': 'Not authenticated'}), 401
    return None


@budget_bp.route('/budget/create', methods=['POST'])
def api_create_budget():
    """Create a monthly budget"""
    auth_check = require_auth()
    if auth_check:
        return auth_check

    data = request.get_json(silent=True) or {}
    month_year = data.get('month_year')
    category_budgets = data.get('category_budgets', {})

    if not month_year or not category_budgets:
        return jsonify({'success': False, 'error': 'Month and budgets are required'}), 400

    result = budget_service.create_budget(month_year, category_budgets)
    status = 200 if result.get('success') else 400
    return jsonify(result), status


@budget_bp.route('/budget/progress/<month_year>', methods=['GET'])
def api_get_budget_progress(month_year):
    """Get budget progress for a month"""
    auth_check = require_auth()
    if auth_check:
        return auth_check

    result = budget_service.get_budget_progress(month_year)
    return jsonify(result)


@budget_bp.route('/budget/suggestions', methods=['POST'])
def api_get_budget_suggestions():
    """Get recommended budget allocation"""
    auth_check = require_auth()
    if auth_check:
        return auth_check

    data = request.get_json(silent=True) or {}
    try:
        income = float(data.get('income', 0))
        savings_target = int(data.get('savings_target', 20))
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'Invalid income or savings target'}), 400

    result = budget_service.get_budget_suggestions(income, savings_target)
    status = 200 if result.get('success') else 400
    return jsonify(result), status
