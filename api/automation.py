"""Premium Automated Financial Tracking & RBI Account Aggregator API endpoints"""
from flask import Blueprint, jsonify, request

from core.security import csrf_protect
from services.aa_integration_service import AAIntegrationService
from services.entitlement_service import get_authenticated_user, require_feature

automation_bp = Blueprint('automation', __name__)


@automation_bp.route('/automation/overview', methods=['GET'])
@require_feature('automatic_transaction_tracking', 'premium')
def api_automation_overview():
    user = get_authenticated_user()
    return jsonify({'success': True, **AAIntegrationService.get_overview(user)})


@automation_bp.route('/automation/consents', methods=['POST'])
@require_feature('bank_synchronization', 'premium')
@csrf_protect
def api_create_consent():
    user = get_authenticated_user()
    data = request.get_json(silent=True) or {}
    payload, status = AAIntegrationService.initiate_consent(user, data)
    return jsonify(payload), status


@automation_bp.route('/automation/consents/<consent_uid>/revoke', methods=['POST'])
@require_feature('bank_synchronization', 'premium')
@csrf_protect
def api_revoke_consent(consent_uid):
    user = get_authenticated_user()
    payload, status = AAIntegrationService.revoke_consent(user, consent_uid)
    return jsonify(payload), status


@automation_bp.route('/automation/accounts/<account_uid>', methods=['DELETE'])
@require_feature('bank_synchronization', 'premium')
@csrf_protect
def api_disconnect_account(account_uid):
    user = get_authenticated_user()
    payload, status = AAIntegrationService.disconnect_account(user, account_uid)
    return jsonify(payload), status


@automation_bp.route('/automation/synced/<int:synced_id>/category', methods=['PUT'])
@require_feature('automatic_transaction_tracking', 'premium')
@csrf_protect
def api_recategorize_synced(synced_id):
    user = get_authenticated_user()
    data = request.get_json(silent=True) or {}
    category = data.get('category', '')
    if not category:
        return jsonify({'success': False, 'error': 'Category is required'}), 400
    payload, status = AAIntegrationService.recategorize_synced_transaction(user, synced_id, category)
    return jsonify(payload), status
