"""Basic monthly budget API endpoints (Free & above)"""
from flask import Blueprint, jsonify, request

from core.security import csrf_protect, get_json_dict, rate_limit
from services.budget_service import BudgetService
from services.entitlement_service import require_feature

budget_bp = Blueprint('budget', __name__)
budget_service = BudgetService()


@budget_bp.route('/budget/create', methods=['POST'])
@require_feature('basic_budget_planning', 'free')
@csrf_protect
@rate_limit(60, 60, 'budget_write')
def api_create_budget():
    data = get_json_dict()
    month_year = data.get('month_year')
    category_budgets = data.get('category_budgets', {})

    if not month_year or not category_budgets:
        return jsonify({'success': False, 'error': 'Month and budgets are required'}), 400

    result = budget_service.create_budget(month_year, category_budgets)
    return jsonify(result), (200 if result.get('success') else 400)


@budget_bp.route('/budget/progress/<month_year>', methods=['GET'])
@require_feature('basic_budget_planning', 'free')
def api_get_budget_progress(month_year):
    return jsonify(budget_service.get_budget_progress(month_year))


@budget_bp.route('/budget/suggestions', methods=['POST'])
@require_feature('basic_budget_planning', 'free')
@csrf_protect
@rate_limit(60, 60, 'budget_suggest')
def api_get_budget_suggestions():
    data = get_json_dict()
    try:
        income = float(data.get('income', 0))
        savings_target = int(data.get('savings_target', 20))
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'Invalid income or savings target'}), 400

    result = budget_service.get_budget_suggestions(income, savings_target)
    return jsonify(result), (200 if result.get('success') else 400)


@budget_bp.route('/budget/category', methods=['POST'])
@require_feature('basic_budget_planning', 'free')
@csrf_protect
@rate_limit(60, 60, 'budget_write')
def api_update_single_budget_category():
    data = get_json_dict()
    month_year = data.get('month_year')
    category = str(data.get('category') or '').strip()
    limit_val = data.get('limit')
    if not month_year or not category or limit_val is None:
        return jsonify({'success': False, 'error': 'Month, category, and limit are required'}), 400
    result = budget_service.update_category_limit(month_year, category, limit_val)
    return jsonify(result), (200 if result.get('success') else 400)
