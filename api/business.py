"""Business workspace and GST profile API endpoints."""
from flask import Blueprint, jsonify

from core.security import csrf_protect, get_json_dict, rate_limit
from services.business_service import get_business_profile, save_business_profile
from services.entitlement_service import get_authenticated_user, require_feature

business_bp = Blueprint('business', __name__, url_prefix='/business')


@business_bp.route('/profile', methods=['GET'])
@require_feature('transaction_management', 'free')
def api_get_business_profile():
    user = get_authenticated_user()
    if not user:
        return jsonify({'success': False, 'error': 'Not authenticated'}), 401
    return jsonify(get_business_profile(user))


@business_bp.route('/profile', methods=['PUT'])
@require_feature('transaction_management', 'free')
@csrf_protect
@rate_limit(30, 60, 'business_profile')
def api_save_business_profile():
    user = get_authenticated_user()
    if not user:
        return jsonify({'success': False, 'error': 'Not authenticated'}), 401
    res = save_business_profile(user, get_json_dict())
    return jsonify(res), (200 if res.get('success') else 400)
