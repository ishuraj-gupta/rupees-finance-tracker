"""Currency API endpoints"""
from flask import Blueprint, request, jsonify
from services.currency_service import CurrencyService
from services.auth_service import AuthService

currency_bp = Blueprint('currency', __name__)
currency_service = CurrencyService()
auth_service = AuthService()


def require_auth():
    """Check authentication"""
    if not auth_service.is_authenticated():
        return jsonify({'error': 'Not authenticated'}), 401
    return None


@currency_bp.route('/currency/convert', methods=['POST'])
def api_convert_currency():
    """Convert between currencies"""
    auth_check = require_auth()
    if auth_check:
        return auth_check

    data = request.get_json(silent=True) or {}
    try:
        amount = float(data.get('amount', 0))
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'Invalid amount'}), 400
    from_currency = data.get('from_currency', 'INR')
    to_currency = data.get('to_currency', 'INR')

    result = currency_service.convert(amount, from_currency, to_currency)
    status = 200 if result.get('success') else 400
    return jsonify(result), status


@currency_bp.route('/currency/rates', methods=['GET'])
def api_get_currency_rates():
    """Get all currency rates"""
    auth_check = require_auth()
    if auth_check:
        return auth_check

    rates = currency_service.get_rates()
    return jsonify(rates)
