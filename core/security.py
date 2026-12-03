"""Production security helpers: password hashing, Fernet encryption, CSRF, rate limiting"""
import base64
import hashlib
import hmac
import secrets
import threading
import time
from collections import defaultdict, deque
from functools import wraps

import bcrypt
from cryptography.fernet import Fernet, InvalidToken
from flask import current_app, has_app_context, jsonify, request, session


def hash_password(password: str) -> str:
    """Hash password with bcrypt."""
    hashed = bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt(rounds=12))
    return f"bcrypt${hashed.decode('utf-8')}"


def verify_password(stored_password: str, provided_password: str) -> bool:
    """Verify bcrypt hashes as well as legacy salt$sha256 hashes."""
    if not stored_password or not provided_password:
        return False
    try:
        if stored_password.startswith('bcrypt$'):
            raw_hash = stored_password[len('bcrypt$'):].encode('utf-8')
            return bcrypt.checkpw(provided_password.encode('utf-8'), raw_hash)
        # Legacy salt$sha256 format from users.json
        salt, digest = stored_password.split('$', 1)
        computed = hashlib.sha256((provided_password + salt).encode('utf-8')).hexdigest()
        return hmac.compare_digest(computed, digest)
    except Exception:
        return False


def needs_password_rehash(stored_password: str) -> bool:
    return not str(stored_password or '').startswith('bcrypt$')


def _get_fernet() -> Fernet:
    raw_key = ''
    if has_app_context():
        raw_key = current_app.config.get('FIELD_ENCRYPTION_KEY') or current_app.config.get('SECRET_KEY') or ''
    if not raw_key:
        raw_key = 'rupees-finance-fallback-key'
    digest = hashlib.sha256(raw_key.encode('utf-8')).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_sensitive(plaintext: str) -> str:
    if not plaintext:
        return ''
    return _get_fernet().encrypt(plaintext.encode('utf-8')).decode('utf-8')


def decrypt_sensitive(ciphertext: str) -> str:
    if not ciphertext:
        return ''
    try:
        return _get_fernet().decrypt(ciphertext.encode('utf-8')).decode('utf-8')
    except InvalidToken:
        return ''


def get_or_create_csrf_token() -> str:
    token = session.get('csrf_token')
    if not token:
        token = secrets.token_urlsafe(32)
        session['csrf_token'] = token
    return token


def validate_csrf() -> bool:
    if has_app_context() and not current_app.config.get('CSRF_ENABLED', True):
        return True
    expected = session.get('csrf_token')
    provided = request.headers.get('X-CSRF-Token') or (request.get_json(silent=True) or {}).get('csrf_token')
    if not expected or not provided:
        return False
    return hmac.compare_digest(str(expected), str(provided))


def csrf_protect(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if request.method in ('POST', 'PUT', 'PATCH', 'DELETE'):
            if not validate_csrf():
                return jsonify({'success': False, 'error': 'Invalid or missing CSRF token', 'code': 'CSRF_INVALID'}), 403
        return fn(*args, **kwargs)
    return wrapper


class SlidingWindowRateLimiter:
    """Thread-safe in-memory sliding window rate limiter."""

    def __init__(self):
        self._hits = defaultdict(deque)
        self._lock = threading.Lock()

    def is_allowed(self, key: str, limit: int, window_seconds: int) -> tuple[bool, int]:
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            dq = self._hits[key]
            while dq and dq[0] < cutoff:
                dq.popleft()
            if len(dq) >= limit:
                retry_after = max(1, int(dq[0] + window_seconds - now))
                return False, retry_after
            dq.append(now)
            return True, 0

    def reset(self):
        with self._lock:
            self._hits.clear()


rate_limiter = SlidingWindowRateLimiter()


def rate_limit(limit: int, window_seconds: int = 60, scope: str = 'default'):
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            if has_app_context() and not current_app.config.get('RATE_LIMIT_ENABLED', True):
                return fn(*args, **kwargs)
            ip = request.headers.get('X-Forwarded-For', request.remote_addr or 'unknown').split(',')[0].strip()
            user_part = session.get('user_id') or ip
            key = f"{scope}:{user_part}"
            allowed, retry_after = rate_limiter.is_allowed(key, limit, window_seconds)
            if not allowed:
                return jsonify({
                    'success': False,
                    'error': 'Too many requests. Please wait before trying again.',
                    'code': 'RATE_LIMITED',
                    'retry_after': retry_after,
                }), 429
            return fn(*args, **kwargs)
        return wrapper
    return decorator
