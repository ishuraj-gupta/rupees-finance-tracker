"""Authentication middleware"""
from functools import wraps
from flask import session, jsonify

class AuthMiddleware:
    """Authentication middleware for protecting routes"""
    
    @staticmethod
    def login_required(f):
        """Decorator to require login"""
        @wraps(f)
        def decorated_function(*args, **kwargs):
            if 'username' not in session:
                return jsonify({'error': 'Authentication required'}), 401
            return f(*args, **kwargs)
        return decorated_function
    
    @staticmethod
    def optional_auth(f):
        """Decorator for optional authentication"""
        @wraps(f)
        def decorated_function(*args, **kwargs):
            return f(*args, **kwargs)
        return decorated_function