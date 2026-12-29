"""Statistics and financial reports API endpoints"""
from flask import Blueprint, jsonify, request

from core.security import rate_limit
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
@rate_limit(120, 60, 'analytics_read')
def api_get_daily():
    from datetime import datetime
    try:
        days = max(1, min(365, int(request.args.get('days', 30))))
    except (TypeError, ValueError):
        days = 30

    period = (request.args.get('period') or '').strip().lower() or None
    if period and period not in ('weekly', 'monthly', 'yearly', 'custom'):
        return jsonify({'success': False, 'error': 'Invalid period option.'}), 400

    start_date_str = (request.args.get('start_date') or '').strip() or None
    end_date_str = (request.args.get('end_date') or '').strip() or None
    if period == 'custom':
        if not start_date_str or not end_date_str:
            return jsonify({'success': False, 'error': 'Start date and end date are required for custom range.'}), 400
        try:
            s_d = datetime.strptime(start_date_str, '%Y-%m-%d').date()
            e_d = datetime.strptime(end_date_str, '%Y-%m-%d').date()
        except ValueError:
            return jsonify({'success': False, 'error': 'Invalid date format. Use YYYY-MM-DD.'}), 400
        if e_d < s_d:
            return jsonify({'success': False, 'error': 'End date must be on or after start date.'}), 400

    include_future = (request.args.get('include_future') or '').strip().lower() in ('1', 'true', 'yes')
    return jsonify(transaction_service.get_daily_data(
        days=days,
        period=period,
        start_date_str=start_date_str,
        end_date_str=end_date_str,
        include_future=include_future,
    ))


@stats_bp.route('/reports/summary', methods=['GET'])
@require_feature('financial_reports', 'free')
@rate_limit(60, 60, 'reports_read')
def api_get_reports_summary():
    fy = (request.args.get('fy') or '').strip() or None
    return jsonify(transaction_service.get_reports_summary(fy=fy))
