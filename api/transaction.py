"""Transaction API endpoints"""
from flask import Blueprint, jsonify, request

from core.security import csrf_protect
from services.entitlement_service import require_feature
from services.transaction_service import TransactionService

transactions_bp = Blueprint('transactions', __name__)
transaction_service = TransactionService()


@transactions_bp.route('/transaction', methods=['POST'])
@require_feature('transaction_management', 'free')
@csrf_protect
def api_add_transaction():
    data = request.get_json(silent=True) or {}
    result = transaction_service.add_transaction(data)
    return jsonify(result), (200 if result.get('success') else 400)


@transactions_bp.route('/transaction/<int:transaction_id>', methods=['PUT'])
@require_feature('transaction_management', 'free')
@csrf_protect
def api_update_transaction(transaction_id):
    data = request.get_json(silent=True) or {}
    result = transaction_service.update_transaction(transaction_id, data)
    status = 200 if result.get('success') else (404 if result.get('error') == 'Transaction not found' else 400)
    return jsonify(result), status


@transactions_bp.route('/transaction/<int:transaction_id>', methods=['DELETE'])
@require_feature('transaction_management', 'free')
@csrf_protect
def api_delete_transaction(transaction_id):
    result = transaction_service.delete_transaction(transaction_id)
    return jsonify(result), (200 if result.get('success') else 404)


@transactions_bp.route('/transactions', methods=['GET'])
@require_feature('transaction_management', 'free')
def api_get_transactions():
    filters = {
        'type': request.args.get('type'),
        'month': request.args.get('month'),
        'category': request.args.get('category'),
        'search': request.args.get('search'),
    }
    raw_limit = request.args.get('limit')
    raw_offset = request.args.get('offset')
    try:
        limit = int(raw_limit) if raw_limit not in (None, '') else None
        offset = int(raw_offset) if raw_offset not in (None, '') else 0
    except ValueError:
        return jsonify({'success': False, 'error': 'Invalid pagination parameters'}), 400

    result = transaction_service.get_transactions_paginated(filters=filters, limit=limit, offset=offset)
    return jsonify(result)


@transactions_bp.route('/export', methods=['GET'])
@require_feature('transaction_management', 'free')
def api_export():
    return jsonify(transaction_service.export_data())


@transactions_bp.route('/clear', methods=['DELETE'])
@require_feature('transaction_management', 'free')
@csrf_protect
def api_clear():
    return jsonify(transaction_service.clear_data())
