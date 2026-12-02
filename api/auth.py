"""Authentication API endpoints"""
from flask import Blueprint, request, jsonify
from services.auth_service import AuthService

auth_bp = Blueprint('auth', __name__)
auth_service = AuthService()


@auth_bp.route('/register', methods=['POST'])
def api_register():
    """Register a new user"""
    data = request.get_json(silent=True) or {}
    username = data.get('username')
    email = data.get('email')
    password = data.get('password')

    if not username or not email or not password:
        return jsonify({'success': False, 'error': 'All fields are required'}), 400

    result = auth_service.register(username, email, password)
    status = 200 if result.get('success') else 400
    return jsonify(result), status


@auth_bp.route('/login', methods=['POST'])
def api_login():
    """Login user"""
    data = request.get_json(silent=True) or {}
    username = data.get('username')
    password = data.get('password')

    if not username or not password:
        return jsonify({'success': False, 'error': 'Username and password are required'}), 400

    result = auth_service.login(username, password)
    status = 200 if result.get('success') else 401
    return jsonify(result), status


@auth_bp.route('/logout', methods=['POST'])
def api_logout():
    """Logout user"""
    result = auth_service.logout()
    return jsonify(result)


@auth_bp.route('/user', methods=['GET'])
def api_get_user():
    """Get current user info"""
    user = auth_service.get_current_user()
    if not user:
        return jsonify({'error': 'Not authenticated'}), 401
    return jsonify(user)
