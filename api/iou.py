"""Lending & Borrowing (IOU Ledger) API endpoints."""
from flask import Blueprint, jsonify, request

from core.security import csrf_protect, get_json_dict, rate_limit
from services.entitlement_service import get_authenticated_user, require_auth
from services.iou_service import IOUService

iou_bp = Blueprint('iou', __name__)


@iou_bp.route('/iou/transactions', methods=['GET'])
@require_auth
@rate_limit(120, 60, 'iou_read')
def api_list_ious():
    user = get_authenticated_user()
    f = request.args.get('filter', 'all')
    return jsonify(IOUService.get_dashboard(user, filter_key=f))


@iou_bp.route('/iou/transactions', methods=['POST'])
@require_auth
@csrf_protect
@rate_limit(60, 60, 'iou_write')
def api_create_iou():
    user = get_authenticated_user()
    payload, status = IOUService.create_iou(user, get_json_dict())
    return jsonify(payload), status


@iou_bp.route('/iou/transactions/<iou_uid>', methods=['GET'])
@require_auth
@rate_limit(120, 60, 'iou_read')
def api_get_iou_detail(iou_uid):
    from db.models import IOUTransaction
    user = get_authenticated_user()
    iou = IOUTransaction.query.filter_by(iou_uid=iou_uid, user_id=user.id).first()
    if not iou:
        return jsonify({'success': False, 'error': 'Transaction not found.'}), 404
    return jsonify({'success': True, 'iou': IOUService.serialize_iou(iou, include_details=True)})


@iou_bp.route('/iou/transactions/<iou_uid>/resend-verification', methods=['POST'])
@require_auth
@csrf_protect
@rate_limit(20, 60, 'iou_email')
def api_resend_iou_verification(iou_uid):
    user = get_authenticated_user()
    payload, status = IOUService.resend_verification(user, iou_uid)
    return jsonify(payload), status


@iou_bp.route('/iou/transactions/<iou_uid>/repayments', methods=['POST'])
@require_auth
@csrf_protect
@rate_limit(60, 60, 'iou_write')
def api_record_repayment(iou_uid):
    user = get_authenticated_user()
    payload, status = IOUService.record_repayment(user, iou_uid, get_json_dict())
    return jsonify(payload), status


@iou_bp.route('/iou/transactions/<iou_uid>/settle', methods=['POST'])
@require_auth
@csrf_protect
@rate_limit(30, 60, 'iou_write')
def api_initiate_settlement(iou_uid):
    user = get_authenticated_user()
    payload, status = IOUService.initiate_settlement(user, iou_uid)
    return jsonify(payload), status


@iou_bp.route('/iou/transactions/<iou_uid>/reminders', methods=['POST'])
@require_auth
@csrf_protect
@rate_limit(30, 60, 'iou_rem')
def api_manage_reminders(iou_uid):
    user = get_authenticated_user()
    data = get_json_dict()
    payload, status = IOUService.manage_reminders(user, iou_uid, data.get('action', ''), data)
    return jsonify(payload), status


@iou_bp.route('/iou/verify', methods=['POST'])
@rate_limit(20, 60, 'iou_verify')
def api_verify_iou_token():
    data = get_json_dict()
    payload, status = IOUService.submit_verification_response(data.get('token', ''), data.get('choice', ''))
    return jsonify(payload), status
