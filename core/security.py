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
    """Thread-safe memory-bounded sliding window rate limiter."""

    def __init__(self, max_keys: int = 50000):
        self._hits = defaultdict(deque)
        self._lock = threading.Lock()
        self._max_keys = max_keys
        self._ops = 0

    def is_allowed(self, key: str, limit: int, window_seconds: int) -> tuple[bool, int]:
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            self._ops += 1
            if self._ops % 500 == 0 or len(self._hits) > self._max_keys:
                stale = [k for k, q in self._hits.items() if not q or q[-1] < cutoff]
                for k in stale:
                    self._hits.pop(k, None)
                if len(self._hits) > self._max_keys:
                    overflow = len(self._hits) - self._max_keys
                    for k in list(self._hits.keys())[:overflow]:
                        self._hits.pop(k, None)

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
            self._ops = 0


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


class CaptchaReplayStore:
    """Single-use bounded CAPTCHA nonce tracker preventing replay attacks."""

    def __init__(self, max_entries: int = 50000):
        self._used = {}
        self._lock = threading.Lock()
        self._max_entries = max_entries

    def consume(self, nonce: str, exp: int) -> bool:
        now = int(time.time())
        with self._lock:
            expired = [k for k, v in self._used.items() if v < now]
            for k in expired:
                self._used.pop(k, None)
            if len(self._used) > self._max_entries:
                overflow = len(self._used) - self._max_entries
                for k in list(self._used.keys())[:overflow]:
                    self._used.pop(k, None)
            if nonce in self._used:
                return False
            self._used[nonce] = exp
            return True

    def reset(self):
        with self._lock:
            self._used.clear()


captcha_replay_store = CaptchaReplayStore()


def _captcha_secret() -> str:
    if has_app_context():
        return str(current_app.config.get('SECRET_KEY') or 'rupees-captcha-dev-secret')
    return 'rupees-captcha-dev-secret'


def generate_captcha_challenge() -> dict:
    """Create a Turnstile descriptor (if configured) or an SVG + HMAC single-use human check."""
    turnstile_site = current_app.config.get('TURNSTILE_SITE_KEY', '') if has_app_context() else ''
    turnstile_secret = current_app.config.get('TURNSTILE_SECRET_KEY', '') if has_app_context() else ''
    if turnstile_site and turnstile_secret:
        return {
            'mode': 'turnstile',
            'turnstile_site_key': turnstile_site,
            'captcha_token': '',
            'svg_data_uri': '',
        }

    op = '+' if secrets.randbelow(2) == 0 else '-'
    if op == '+':
        a = secrets.randbelow(14) + 2
        b = secrets.randbelow(12) + 2
        ans = a + b
    else:
        a = secrets.randbelow(12) + 8
        b = secrets.randbelow(6) + 1
        ans = a - b

    nonce = secrets.token_urlsafe(12)
    exp = int(time.time()) + 300
    msg = f"{nonce}:{exp}:{ans}".encode('utf-8')
    sig = hmac.new(_captcha_secret().encode('utf-8'), msg, hashlib.sha256).hexdigest()[:32]
    token = f"{nonce}.{exp}.{sig}"

    # Render distorted SVG visual challenge so raw digits aren't trivial DOM text
    text_expr = f"{a} {op} {b} = ?"
    r1 = secrets.randbelow(7) - 3
    r2 = secrets.randbelow(7) - 3
    y1 = 12 + secrets.randbelow(18)
    y2 = 10 + secrets.randbelow(22)
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="156" height="42" viewBox="0 0 156 42">'
        f'<rect width="156" height="42" rx="8" fill="#F8FAFC" stroke="#CBD5E1"/>'
        f'<path d="M6 {y1} Q 78 {y2}, 150 {y1 + r1}" stroke="#F49437" stroke-opacity="0.45" stroke-width="1.6" fill="none"/>'
        f'<path d="M10 {y2 + 6} Q 76 {y1 - 4}, 148 {y2}" stroke="#1B9B0C" stroke-opacity="0.35" stroke-width="1.4" fill="none"/>'
        f'<text x="78" y="27" text-anchor="middle" font-family="Inter,Segoe UI,sans-serif" font-size="18" '
        f'font-weight="700" letter-spacing="2" fill="#000078" transform="rotate({r2} 78 21)">{text_expr}</text>'
        f'</svg>'
    )
    svg_b64 = base64.b64encode(svg.encode('utf-8')).decode('ascii')
    return {
        'mode': 'builtin',
        'captcha_token': token,
        'svg_data_uri': f'data:image/svg+xml;base64,{svg_b64}',
        'prompt': 'Solve the security check',
    }


def verify_captcha_challenge(payload: dict) -> tuple[bool, str]:
    """Enforce honeypot + Cloudflare Turnstile or signed single-use CAPTCHA verification."""
    data = payload or {}
    if str(data.get('website_url', '')).strip():
        return False, 'Automated submission blocked.'

    if has_app_context() and not current_app.config.get('CAPTCHA_ENABLED', True):
        return True, ''

    turnstile_site = current_app.config.get('TURNSTILE_SITE_KEY', '') if has_app_context() else ''
    turnstile_secret = current_app.config.get('TURNSTILE_SECRET_KEY', '') if has_app_context() else ''
    if turnstile_site and turnstile_secret:
        cf_token = str(data.get('turnstile_response') or data.get('cf-turnstile-response') or '').strip()
        if not cf_token:
            return False, 'Complete the security CAPTCHA verification first.'
        try:
            import httpx
            resp = httpx.post(
                'https://challenges.cloudflare.com/turnstile/v0/siteverify',
                data={'secret': turnstile_secret, 'response': cf_token},
                timeout=8.0,
            )
            if resp.status_code == 200 and (resp.json() or {}).get('success') is True:
                return True, ''
            return False, 'CAPTCHA verification failed. Please retry.'
        except Exception:
            return False, 'Unable to verify CAPTCHA right now. Please retry.'

    token = str(data.get('captcha_token') or '').strip()
    answer = str(data.get('captcha_answer') or '').strip()
    if not token or not answer:
        return False, 'Complete the human verification security check.'

    parts = token.split('.')
    if len(parts) != 3:
        return False, 'Invalid security challenge token. Refresh and retry.'
    nonce, exp_str, provided_sig = parts
    try:
        exp = int(exp_str)
    except ValueError:
        return False, 'Invalid security challenge expiry.'
    if exp < int(time.time()):
        return False, 'Security challenge expired. Please refresh and try again.'

    msg = f"{nonce}:{exp}:{answer}".encode('utf-8')
    expected_sig = hmac.new(_captcha_secret().encode('utf-8'), msg, hashlib.sha256).hexdigest()[:32]
    if not hmac.compare_digest(expected_sig, provided_sig):
        return False, 'Incorrect security answer. Please check and try again.'

    if not captcha_replay_store.consume(nonce, exp):
        return False, 'Security check already used. Refresh and solve the new check.'
    return True, ''
