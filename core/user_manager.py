"""User management with salted SHA-256 password hashing"""
import json
import os
import re
import secrets
import hashlib
import threading
from datetime import datetime

USERS_FILE = 'users.json'
USERNAME_PATTERN = re.compile(r'^[A-Za-z0-9_.-]{2,32}$')
EMAIL_PATTERN = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')
_USER_FILE_LOCK = threading.Lock()


class UserManager:
    def __init__(self, users_file=USERS_FILE):
        self.users_file = users_file
        self.users = self.load_users()

    def load_users(self):
        """Load users from JSON file"""
        if os.path.exists(self.users_file):
            try:
                with open(self.users_file, 'r', encoding='utf-8') as f:
                    content = f.read().strip()
                    if not content:
                        return {}
                    data = json.loads(content)
                    return data if isinstance(data, dict) else {}
            except Exception:
                return {}
        return {}

    def save_users(self):
        """Save users to JSON file"""
        try:
            with _USER_FILE_LOCK:
                parent = os.path.dirname(self.users_file)
                if parent:
                    os.makedirs(parent, exist_ok=True)
                with open(self.users_file, 'w', encoding='utf-8') as f:
                    json.dump(self.users, f, indent=2)
            return True
        except Exception:
            return False

    def hash_password(self, password):
        """Hash password using SHA-256 with salt"""
        salt = secrets.token_hex(16)
        hashed = hashlib.sha256((password + salt).encode()).hexdigest()
        return f"{salt}${hashed}"

    def verify_password(self, stored_password, provided_password):
        """Verify password against stored hash"""
        try:
            salt, hashed = stored_password.split('$')
            return hashlib.sha256((provided_password + salt).encode()).hexdigest() == hashed
        except Exception:
            return False

    def register_user(self, username, email, password):
        """Register a new user"""
        username = (username or '').strip()
        email = (email or '').strip().lower()
        password = password or ''

        if not USERNAME_PATTERN.match(username):
            return {
                'success': False,
                'error': 'Username must be 2-32 characters (letters, numbers, _, ., -)',
            }

        if not EMAIL_PATTERN.match(email):
            return {'success': False, 'error': 'Please enter a valid email address'}

        if len(password) < 6:
            return {'success': False, 'error': 'Password must be at least 6 characters'}

        if username in self.users:
            return {'success': False, 'error': 'Username already exists'}

        for user in self.users.values():
            if (user.get('email') or '').lower() == email:
                return {'success': False, 'error': 'Email already registered'}

        user_id = secrets.token_hex(8)
        self.users[username] = {
            'id': user_id,
            'email': email,
            'password': self.hash_password(password),
            'created_at': datetime.now().isoformat(),
            'last_login': None,
        }

        if self.save_users():
            return {'success': True, 'user_id': user_id, 'username': username}
        return {'success': False, 'error': 'Failed to save user data'}

    def login_user(self, username, password):
        """Authenticate user"""
        username = (username or '').strip()
        password = password or ''

        user = self.users.get(username)
        if not user:
            return {'success': False, 'error': 'Invalid username or password'}

        if self.verify_password(user['password'], password):
            user['last_login'] = datetime.now().isoformat()
            self.save_users()

            return {
                'success': True,
                'username': username,
                'user_id': user['id'],
                'email': user.get('email', ''),
            }
        return {'success': False, 'error': 'Invalid username or password'}
