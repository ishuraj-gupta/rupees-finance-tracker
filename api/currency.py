"""Currency API endpoints"""
from flask import Blueprint, jsonify, request

from core.security import csrf_protect, get_json_dict, rate_limit
from services.currency_service import CurrencyService
from services.entitlement_service import require_feature

currency_bp = Blueprint('currency', __name__)
currency_service = CurrencyService()


@currency_bp.route('/currency/convert', methods=['POST'])
@require_feature('currency_converter', 'free')
@csrf_protect
@rate_limit(120, 60, 'currency_convert')
def api_convert_currency():
    data = get_json_dict()
    amount = data.get('amount', 0)
    from_currency = data.get('from_currency', 'INR')
    to_currency = data.get('to_currency', 'INR')

    result = currency_service.convert(amount, from_currency, to_currency)
    return jsonify(result), (200 if result.get('success') else 400)


@currency_bp.route('/currency/rates', methods=['GET'])
@require_feature('currency_converter', 'free')
def api_get_currency_rates():
    return jsonify(currency_service.get_rates())
