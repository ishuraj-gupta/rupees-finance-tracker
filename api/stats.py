"""Statistics and financial reports API endpoints"""
from flask import Blueprint, jsonify, request

from services.entitlement_service import require_feature
from services.transaction_service import TransactionService

stats_bp = Blueprint('stats', __name__)
transaction_service = TransactionService()


@stats_bp.route('/stats', methods=['GET'])
@require_feature('financial_analytics', 'free')
def api_get_stats():
    return jsonify(transaction_service.get_stats())


@stats_bp.route('/monthly', methods=['GET'])
@require_feature('financial_analytics', 'free')
def api_get_monthly():
    try:
        months = max(1, min(36, int(request.args.get('months', 6))))
    except (TypeError, ValueError):
        months = 6
    return jsonify(transaction_service.get_monthly_data(months))


@stats_bp.route('/daily', methods=['GET'])
@require_feature('financial_analytics', 'free')
def api_get_daily():
    try:
        days = max(1, min(365, int(request.args.get('days', 30))))
    except (TypeError, ValueError):
        days = 30
    return jsonify(transaction_service.get_daily_data(days))


@stats_bp.route('/reports/summary', methods=['GET'])
@require_feature('financial_reports', 'free')
def api_get_reports_summary():
    return jsonify(transaction_service.get_reports_summary())
