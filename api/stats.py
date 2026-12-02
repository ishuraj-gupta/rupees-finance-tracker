"""Statistics API endpoints"""
from flask import Blueprint, jsonify, request
from services.transaction_service import TransactionService
from services.auth_service import AuthService

stats_bp = Blueprint('stats', __name__)
transaction_service = TransactionService()
auth_service = AuthService()


def require_auth():
    """Check authentication"""
    if not auth_service.is_authenticated():
        return jsonify({'error': 'Not authenticated'}), 401
    return None


@stats_bp.route('/stats', methods=['GET'])
def api_get_stats():
    """Get Indian financial statistics"""
    auth_check = require_auth()
    if auth_check:
        return auth_check

    stats = transaction_service.get_stats()
    return jsonify(stats)


@stats_bp.route('/monthly', methods=['GET'])
def api_get_monthly():
    """Get monthly data for charts"""
    auth_check = require_auth()
    if auth_check:
        return auth_check

    try:
        months = max(1, min(36, int(request.args.get('months', 6))))
    except (TypeError, ValueError):
        months = 6
    monthly_data = transaction_service.get_monthly_data(months)
    return jsonify(monthly_data)


@stats_bp.route('/daily', methods=['GET'])
def api_get_daily():
    """Get daily balance data"""
    auth_check = require_auth()
    if auth_check:
        return auth_check

    try:
        days = max(1, min(365, int(request.args.get('days', 30))))
    except (TypeError, ValueError):
        days = 30
    daily_data = transaction_service.get_daily_data(days)
    return jsonify(daily_data)
