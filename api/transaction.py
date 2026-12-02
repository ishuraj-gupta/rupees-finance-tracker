"""Transaction API endpoints"""
from flask import Blueprint, request, jsonify
from services.transaction_service import TransactionService
from services.auth_service import AuthService

transactions_bp = Blueprint('transactions', __name__)
transaction_service = TransactionService()
auth_service = AuthService()


def require_auth():
    """Check authentication"""
    if not auth_service.is_authenticated():
        return jsonify({'error': 'Not authenticated'}), 401
    return None


@transactions_bp.route('/transaction', methods=['POST'])
def api_add_transaction():
    """Add a new transaction in INR"""
    auth_check = require_auth()
    if auth_check:
        return auth_check

    data = request.get_json(silent=True) or {}
    result = transaction_service.add_transaction(data)
    status = 200 if result.get('success') else 400
    return jsonify(result), status


@transactions_bp.route('/transaction/<int:transaction_id>', methods=['DELETE'])
def api_delete_transaction(transaction_id):
    """Delete a transaction"""
    auth_check = require_auth()
    if auth_check:
        return auth_check

    result = transaction_service.delete_transaction(transaction_id)
    status = 200 if result.get('success') else 404
    return jsonify(result), status


@transactions_bp.route('/transactions', methods=['GET'])
def api_get_transactions():
    """Get all transactions"""
    auth_check = require_auth()
    if auth_check:
        return auth_check

    transactions = transaction_service.get_transactions()
    return jsonify({'transactions': transactions})


@transactions_bp.route('/export', methods=['GET'])
def api_export():
    """Export all data"""
    auth_check = require_auth()
    if auth_check:
        return auth_check

    data = transaction_service.export_data()
    return jsonify(data)


@transactions_bp.route('/clear', methods=['DELETE'])
def api_clear():
    """Clear all data"""
    auth_check = require_auth()
    if auth_check:
        return auth_check

    result = transaction_service.clear_data()
    return jsonify(result)
