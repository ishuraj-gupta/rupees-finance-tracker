"""Authentication service"""
from flask import session, current_app, has_app_context
from core.user_manager import UserManager


class AuthService:
    """Authentication service for user management"""

    @staticmethod
    def _get_user_manager() -> UserManager:
        users_file = current_app.config.get('USERS_FILE', 'users.json') if has_app_context() else 'users.json'
        return UserManager(users_file=users_file)

    def register(self, username: str, email: str, password: str) -> dict:
        """Register a new user"""
        return self._get_user_manager().register_user(username, email, password)

    def login(self, username: str, password: str) -> dict:
        """Login user"""
        result = self._get_user_manager().login_user(username, password)
        if result['success']:
            session['username'] = result['username']
            session['user_id'] = result['user_id']
            session.permanent = True
        return result

    def logout(self) -> dict:
        """Logout user"""
        session.clear()
        return {'success': True}

    def get_current_user(self) -> dict:
        """Get current user info"""
        if 'username' not in session:
            return None

        manager = self._get_user_manager()
        user_data = manager.users.get(session['username'])
        if not user_data:
            session.clear()
            return None

        return {
            'username': session['username'],
            'email': user_data.get('email', ''),
            'created_at': user_data.get('created_at', '')
        }

    def is_authenticated(self) -> bool:
        """Check if user is authenticated"""
        return 'username' in session
