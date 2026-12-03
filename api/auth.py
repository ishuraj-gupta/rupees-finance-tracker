"""Authentication, password reset, onboarding, and profile API endpoints"""
from flask import Blueprint, jsonify, request

from core.security import csrf_protect, rate_limit
from services.auth_service import AuthService
from services.entitlement_service import get_authenticated_user, require_auth

auth_bp = Blueprint('auth', __name__)
auth_service = AuthService()


@auth_bp.route('/register', methods=['POST'])
@rate_limit(20, 60, 'register')
def api_register():
    data = request.get_json(silent=True) or {}
    username = data.get('username')
    email = data.get('email')
    password = data.get('password')

    if not username or not email or not password:
        return jsonify({'success': False, 'error': 'All fields are required'}), 400

    result = auth_service.register(username, email, password)
    return jsonify(result), (200 if result.get('success') else 400)


@auth_bp.route('/login', methods=['POST'])
@rate_limit(30, 60, 'login')
def api_login():
    data = request.get_json(silent=True) or {}
    username = data.get('username') or data.get('identifier')
    password = data.get('password')

    if not username or not password:
        return jsonify({'success': False, 'error': 'Username and password are required'}), 400

    result = auth_service.login(username, password)
    return jsonify(result), (200 if result.get('success') else 401)


@auth_bp.route('/logout', methods=['POST'])
@csrf_protect
def api_logout():
    return jsonify(auth_service.logout())


@auth_bp.route('/user', methods=['GET'])
@auth_bp.route('/auth/me', methods=['GET'])
def api_get_user():
    user = auth_service.get_current_user()
    if not user:
        return jsonify({'success': False, 'error': 'Not authenticated'}), 401
    return jsonify(user)


@auth_bp.route('/auth/forgot-password', methods=['POST'])
@rate_limit(10, 60, 'forgot_pw')
def api_forgot_password():
    data = request.get_json(silent=True) or {}
    result = auth_service.request_password_reset(data.get('email', ''))
    return jsonify(result), (200 if result.get('success') else 400)


@auth_bp.route('/auth/reset-password', methods=['POST'])
@rate_limit(10, 60, 'reset_pw')
def api_reset_password():
    data = request.get_json(silent=True) or {}
    result = auth_service.reset_password(data.get('token', ''), data.get('new_password', ''))
    return jsonify(result), (200 if result.get('success') else 400)


@auth_bp.route('/profile', methods=['PUT'])
@require_auth
@csrf_protect
def api_update_profile():
    user = get_authenticated_user()
    data = request.get_json(silent=True) or {}
    result = auth_service.update_profile(user, data)
    return jsonify(result), (200 if result.get('success') else 400)


@auth_bp.route('/profile/password', methods=['POST'])
@require_auth
@csrf_protect
def api_change_password():
    user = get_authenticated_user()
    data = request.get_json(silent=True) or {}
    result = auth_service.change_password(
        user,
        data.get('current_password', ''),
        data.get('new_password', ''),
    )
    return jsonify(result), (200 if result.get('success') else 400)


@auth_bp.route('/onboarding', methods=['POST'])
@require_auth
@csrf_protect
def api_complete_onboarding():
    user = get_authenticated_user()
    data = request.get_json(silent=True) or {}
    payload = {
        'onboarding_completed': True,
        'financial_goal': data.get('financial_goal', ''),
    }
    if data.get('default_monthly_income') not in (None, ''):
        payload['default_monthly_income'] = data.get('default_monthly_income')
    result = auth_service.update_profile(user, payload)
    return jsonify(result), (200 if result.get('success') else 400)


@auth_bp.route('/account/delete', methods=['POST'])
@require_auth
@csrf_protect
def api_delete_account():
    user = get_authenticated_user()
    data = request.get_json(silent=True) or {}
    result = auth_service.delete_account(user, data.get('password', ''))
    return jsonify(result), (200 if result.get('success') else 400)
