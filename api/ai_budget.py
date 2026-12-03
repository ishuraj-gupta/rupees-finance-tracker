"""AI Budget Planner API endpoints (Pro & above)"""
from flask import Blueprint, jsonify, request

from core.security import csrf_protect, rate_limit
from services.ai_budget_service import AIBudgetService
from services.entitlement_service import get_authenticated_user, require_feature

ai_budget_bp = Blueprint('ai_budget', __name__)
ai_budget_service = AIBudgetService()


@ai_budget_bp.route('/ai/budget/generate', methods=['POST'])
@require_feature('ai_monthly_planner', 'pro')
@csrf_protect
@rate_limit(20, 60, 'ai_budget')
def api_generate_ai_budget():
    user = get_authenticated_user()
    data = request.get_json(silent=True) or {}
    payload, status = ai_budget_service.generate_plan(user, data)
    return jsonify(payload), status


@ai_budget_bp.route('/ai/budget/plans', methods=['GET'])
@require_feature('ai_monthly_planner', 'pro')
def api_list_ai_budgets():
    user = get_authenticated_user()
    return jsonify({'success': True, 'plans': ai_budget_service.list_plans(user)})


@ai_budget_bp.route('/ai/budget/plans/<plan_uid>/apply', methods=['POST'])
@require_feature('ai_monthly_planner', 'pro')
@csrf_protect
def api_apply_ai_budget(plan_uid):
    user = get_authenticated_user()
    data = request.get_json(silent=True) or {}
    payload, status = ai_budget_service.apply_plan_to_budget(
        user, plan_uid, custom_allocations=data.get('category_allocations')
    )
    return jsonify(payload), status
