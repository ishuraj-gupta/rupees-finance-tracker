"""Savings Goals (Target Buckets) API endpoints."""
from flask import Blueprint, jsonify, request

from core.security import csrf_protect, get_json_dict, rate_limit
from services.entitlement_service import get_authenticated_user, require_auth
from services.savings_service import SavingsService

savings_bp = Blueprint('savings', __name__)


@savings_bp.route('/savings/goals', methods=['GET'])
@require_auth
@rate_limit(120, 60, 'savings_read')
def api_list_goals():
    user = get_authenticated_user()
    include_archived = (request.args.get('include_archived', 'true').strip().lower() != 'false')
    return jsonify(SavingsService.get_summary(user, include_archived=include_archived))


@savings_bp.route('/savings/goals', methods=['POST'])
@require_auth
@csrf_protect
@rate_limit(60, 60, 'savings_write')
def api_create_goal():
    user = get_authenticated_user()
    payload, status = SavingsService.create_goal(user, get_json_dict())
    return jsonify(payload), status


@savings_bp.route('/savings/goals/<goal_uid>', methods=['PUT', 'PATCH'])
@require_auth
@csrf_protect
@rate_limit(60, 60, 'savings_write')
def api_update_goal(goal_uid):
    user = get_authenticated_user()
    payload, status = SavingsService.update_goal(user, goal_uid, get_json_dict())
    return jsonify(payload), status


@savings_bp.route('/savings/goals/<goal_uid>/status', methods=['POST'])
@require_auth
@csrf_protect
@rate_limit(60, 60, 'savings_write')
def api_change_goal_status(goal_uid):
    user = get_authenticated_user()
    data = get_json_dict()
    payload, status = SavingsService.change_status(user, goal_uid, data.get('status', ''))
    return jsonify(payload), status


@savings_bp.route('/savings/goals/<goal_uid>/entries', methods=['GET'])
@require_auth
@rate_limit(120, 60, 'savings_read')
def api_list_goal_entries(goal_uid):
    user = get_authenticated_user()
    payload, status = SavingsService.list_entries(user, goal_uid)
    return jsonify(payload), status


@savings_bp.route('/savings/goals/<goal_uid>/entries', methods=['POST'])
@require_auth
@csrf_protect
@rate_limit(60, 60, 'savings_write')
def api_add_goal_entry(goal_uid):
    user = get_authenticated_user()
    payload, status = SavingsService.add_entry(user, goal_uid, get_json_dict())
    return jsonify(payload), status
