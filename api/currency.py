"""Currency API endpoints"""
from flask import Blueprint, jsonify, request

from core.security import csrf_protect
from services.currency_service import CurrencyService
from services.entitlement_service import require_feature

currency_bp = Blueprint('currency', __name__)
currency_service = CurrencyService()


@currency_bp.route('/currency/convert', methods=['POST'])
@require_feature('currency_converter', 'free')
@csrf_protect
def api_convert_currency():
    data = request.get_json(silent=True) or {}
    try:
        amount = float(data.get('amount', 0))
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'Invalid amount'}), 400
    from_currency = data.get('from_currency', 'INR')
    to_currency = data.get('to_currency', 'INR')

    result = currency_service.convert(amount, from_currency, to_currency)
    return jsonify(result), (200 if result.get('success') else 400)


@currency_bp.route('/currency/rates', methods=['GET'])
@require_feature('currency_converter', 'free')
def api_get_currency_rates():
    return jsonify(currency_service.get_rates())
