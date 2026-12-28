"""Zero-trust security primitives: Argon2id, password policy, Redis/atomic cache, 5-char SVG CAPTCHA, JWT & cookies."""
import base64
import hashlib
import hmac
import re
import secrets
import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from functools import wraps

import bcrypt
import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from cryptography.fernet import Fernet, InvalidToken
from flask import current_app, has_app_context, jsonify, request, session

# =============================================================================
# 1. Argon2id Password Hashing & Policy
# =============================================================================

ARGON2_HASHER = PasswordHasher(
    time_cost=3,
    memory_cost=65536,
    parallelism=4,
    hash_len=32,
    salt_len=16,
)
DUMMY_ARGON2_HASH = None
_DUMMY_HASH_LOCK = threading.Lock()
CAPTCHA_CHARSET = 'ABCDEFGHJKMNPQRSTUVWXYZ23456789'  # Excludes 0, O, 1, I, L


def _get_dummy_argon2_hash() -> str:
    """Lazily compute the timing-safe dummy Argon2id hash to avoid blocking module import."""
    global DUMMY_ARGON2_HASH
    if DUMMY_ARGON2_HASH is None:
        with _DUMMY_HASH_LOCK:
            if DUMMY_ARGON2_HASH is None:
                DUMMY_ARGON2_HASH = ARGON2_HASHER.hash('Dummy!Timing#Safe_Pass99')
    return DUMMY_ARGON2_HASH


class CacheUnavailableError(RuntimeError):
    """Raised when configured Redis backend is unreachable (fail closed -> HTTP 503)."""


def hash_password(password: str) -> str:
    """Hash password using Argon2id with hardened parameters."""
    return ARGON2_HASHER.hash(password)


def verify_password(stored_password: str, provided_password: str) -> bool:
    """Verify Argon2id, bcrypt, and legacy SHA-256 hashes cleanly."""
    if not stored_password or not provided_password:
        return False
    try:
        if stored_password.startswith('$argon2'):
            return ARGON2_HASHER.verify(stored_password, provided_password)
        if stored_password.startswith('bcrypt$'):
            raw_hash = stored_password[len('bcrypt$'):].encode('utf-8')
            return bcrypt.checkpw(provided_password.encode('utf-8'), raw_hash)
        salt, digest = stored_password.split('$', 1)
        computed = hashlib.sha256((provided_password + salt).encode('utf-8')).hexdigest()
        return hmac.compare_digest(computed, digest)
    except (VerifyMismatchError, InvalidHashError, ValueError, Exception):
        return False


def dummy_password_verify(provided_password: str) -> None:
    """Run constant-cost Argon2id verification on unknown users to thwart timing enumeration."""
    try:
        ARGON2_HASHER.verify(_get_dummy_argon2_hash(), provided_password or 'invalid')
    except Exception:
        pass


def needs_password_rehash(stored_password: str) -> bool:
    """True for legacy hashes or outdated Argon2id parameters."""
    s = str(stored_password or '')
    if not s.startswith('$argon2id$'):
        return True
    try:
        return ARGON2_HASHER.check_needs_rehash(s)
    except Exception:
        return True


def validate_password_strength(password: str, username: str = '', email: str = '') -> tuple[bool, str]:
    """Enforce >=12 chars, upper, lower, digit, symbol, and block username/email substrings."""
    pw = password or ''
    if len(pw) < 12:
        return False, 'Password must be at least 12 characters long.'
    if not re.search(r'[A-Z]', pw):
        return False, 'Password must include at least one uppercase letter.'
    if not re.search(r'[a-z]', pw):
        return False, 'Password must include at least one lowercase letter.'
    if not re.search(r'\d', pw):
        return False, 'Password must include at least one digit.'
    if not re.search(r'[^A-Za-z0-9\s]', pw):
        return False, 'Password must include at least one symbol (e.g. !@#$%).'

    pw_lower = pw.lower()
    tokens = set()
    uname = (username or '').strip().lower()
    if len(uname) >= 3:
        tokens.add(uname)
        for part in re.split(r'[^a-z0-9]+', uname):
            if len(part) >= 3:
                tokens.add(part)
    em_local = ((email or '').strip().lower().split('@')[0] if '@' in (email or '') else '').strip()
    if len(em_local) >= 3:
        tokens.add(em_local)
        for part in re.split(r'[^a-z0-9]+', em_local):
            if len(part) >= 3:
                tokens.add(part)

    for tok in tokens:
        if tok in pw_lower:
            return False, 'Password must not contain parts of your username or email.'
    return True, ''


# =============================================================================
# 2. Symmetric Field Encryption (Fernet)
# =============================================================================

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


# =============================================================================
# 3. Atomic Cache Layer (Redis fail-closed when configured; bounded memory in dev)
# =============================================================================

_redis_clients = {}
_redis_lock = threading.Lock()


def _get_redis_client():
    redis_url = (current_app.config.get('REDIS_URL') or '').strip() if has_app_context() else ''
    if not redis_url:
        return None
    with _redis_lock:
        client = _redis_clients.get(redis_url)
        if client is None:
            import redis
            client = redis.from_url(redis_url, socket_connect_timeout=2, socket_timeout=2, decode_responses=True)
            _redis_clients[redis_url] = client
        return client


class _BoundedAtomicMemoryStore:
    """Process-local bounded store used only when REDIS_URL is not configured."""

    def __init__(self, max_entries: int = 50000):
        self._data = {}
        self._lock = threading.Lock()
        self._max_entries = max_entries

    def _evict_locked(self, now: float):
        expired = [k for k, (_, exp) in self._data.items() if exp < now]
        for k in expired:
            self._data.pop(k, None)
        if len(self._data) > self._max_entries:
            overflow = len(self._data) - self._max_entries
            for k in list(self._data.keys())[:overflow]:
                self._data.pop(k, None)

    def set_nx(self, key: str, value: str, ttl_seconds: int) -> bool:
        now = time.time()
        with self._lock:
            self._evict_locked(now)
            existing = self._data.get(key)
            if existing and existing[1] >= now:
                return False
            self._data[key] = (value, now + max(1, int(ttl_seconds)))
            return True

    def get(self, key: str):
        now = time.time()
        with self._lock:
            entry = self._data.get(key)
            if not entry or entry[1] < now:
                self._data.pop(key, None)
                return None
            return entry[0]

    def delete(self, key: str):
        with self._lock:
            return self._data.pop(key, None)

    def pop(self, key: str):
        now = time.time()
        with self._lock:
            entry = self._data.pop(key, None)
            if not entry or entry[1] < now:
                return None
            return entry[0]

    def reset(self):
        with self._lock:
            self._data.clear()


_memory_cache = _BoundedAtomicMemoryStore()


def cache_set_nx(key: str, value: str, ttl_seconds: int) -> bool:
    """Atomically set key only if absent (`SET key val EX ttl NX`). Fails closed on Redis outage."""
    client = _get_redis_client()
    if client is not None:
        try:
            res = client.set(key, value, ex=max(1, int(ttl_seconds)), nx=True)
            return bool(res)
        except Exception as exc:
            raise CacheUnavailableError('Security cache service is temporarily unavailable.') from exc
    return _memory_cache.set_nx(key, value, ttl_seconds)


def cache_set(key: str, value: str, ttl_seconds: int) -> None:
    client = _get_redis_client()
    if client is not None:
        try:
            client.set(key, value, ex=max(1, int(ttl_seconds)))
            return
        except Exception as exc:
            raise CacheUnavailableError('Security cache service is temporarily unavailable.') from exc
    with _memory_cache._lock:
        _memory_cache._evict_locked(time.time())
        _memory_cache._data[key] = (value, time.time() + max(1, int(ttl_seconds)))


def cache_pop(key: str):
    """Fetch and delete a single-use key atomically."""
    client = _get_redis_client()
    if client is not None:
        try:
            pipe = client.pipeline()
            pipe.get(key)
            pipe.delete(key)
            val, _ = pipe.execute()
            return val
        except Exception as exc:
            raise CacheUnavailableError('Security cache service is temporarily unavailable.') from exc
    return _memory_cache.pop(key)


def cache_incr_window(key: str, window_seconds: int) -> tuple[int, int]:
    """Atomic Redis sliding/fixed window counter; raises CacheUnavailableError if Redis fails."""
    client = _get_redis_client()
    if client is not None:
        try:
            pipe = client.pipeline()
            pipe.incr(key)
            pipe.ttl(key)
            count, ttl_val = pipe.execute()
            if count == 1 or ttl_val < 0:
                client.expire(key, window_seconds)
                ttl_val = window_seconds
            return int(count), max(1, int(ttl_val))
        except Exception as exc:
            raise CacheUnavailableError('Rate-limit store unavailable.') from exc
    return 0, 0


# Legacy alias kept for existing tests that import captcha_replay_store
class CaptchaReplayStore:
    def consume(self, nonce: str, exp: int) -> bool:
        ttl = max(1, int(exp) - int(time.time()))
        return cache_set_nx(f'captcha_used:{nonce}', '1', ttl)

    def reset(self):
        _memory_cache.reset()


captcha_replay_store = CaptchaReplayStore()


# =============================================================================
# 4. CSRF Double-Submit & Rate Limiting
# =============================================================================

def get_or_create_csrf_token() -> str:
    token = session.get('csrf_token')
    if not token:
        token = secrets.token_urlsafe(32)
        session['csrf_token'] = token
    return token


def get_json_dict() -> dict:
    """Safely return parsed JSON body only when it is a JSON object (dict)."""
    raw = request.get_json(silent=True)
    return raw if isinstance(raw, dict) else {}


def validate_csrf() -> bool:
    if has_app_context() and not current_app.config.get('CSRF_ENABLED', True):
        return True
    expected_sess = session.get('csrf_token')
    expected_cookie = request.cookies.get('rf_csrf_token')
    provided = request.headers.get('X-CSRF-Token') or get_json_dict().get('csrf_token')
    if not provided:
        return False
    if expected_sess and hmac.compare_digest(str(expected_sess), str(provided)):
        return True
    if expected_cookie and hmac.compare_digest(str(expected_cookie), str(provided)):
        return True
    return False


def csrf_protect(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if request.method in ('POST', 'PUT', 'PATCH', 'DELETE'):
            if not validate_csrf():
                return jsonify({'success': False, 'error': 'Invalid or missing CSRF token', 'code': 'CSRF_INVALID'}), 403
        return fn(*args, **kwargs)
    return wrapper


class SlidingWindowRateLimiter:
    """Memory-bounded sliding window rate limiter fallback (used when REDIS_URL unset)."""

    def __init__(self, max_keys: int = 50000):
        self._hits = defaultdict(deque)
        self._lock = threading.Lock()
        self._max_keys = max_keys
        self._ops = 0

    def is_allowed(self, key: str, limit: int, window_seconds: int) -> tuple[bool, int]:
        if _get_redis_client() is not None:
            count, ttl = cache_incr_window(f'rl:{key}', window_seconds)
            if count > limit:
                return False, ttl
            return True, 0

        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            self._ops += 1
            if self._ops % 500 == 0 or len(self._hits) > self._max_keys:
                stale = [k for k, q in self._hits.items() if not q or q[-1] < cutoff]
                for k in stale:
                    self._hits.pop(k, None)
                if len(self._hits) > self._max_entries_limit():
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

    def _max_entries_limit(self):
        return self._max_keys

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
            # Trust ProxyFix-normalized remote_addr rather than spoofable leftmost X-Forwarded-For
            ip = (request.remote_addr or 'unknown').strip()[:64]
            user_part = session.get('user_id') or ip
            key = f"{scope}:{user_part}"
            try:
                allowed, retry_after = rate_limiter.is_allowed(key, limit, window_seconds)
            except CacheUnavailableError as exc:
                return jsonify({'success': False, 'error': str(exc), 'code': 'SECURITY_CACHE_UNAVAILABLE'}), 503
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


# =============================================================================
# 5. Built-In Single-Use 5-Character Alphanumeric SVG CAPTCHA (JWT + Redis NX)
# =============================================================================

def _jwt_secret() -> str:
    if has_app_context():
        return str(current_app.config.get('SECRET_KEY') or 'rupees-captcha-dev-secret')
    return 'rupees-captcha-dev-secret'


def _captcha_code_hash(jti: str, normalized_code: str) -> str:
    msg = f"{jti}:{normalized_code}".encode('utf-8')
    return hmac.new(_jwt_secret().encode('utf-8'), msg, hashlib.sha256).hexdigest()


def generate_captcha_challenge() -> dict:
    """Create Turnstile descriptor or 5-char unambiguous distorted SVG + JWT challenge."""
    turnstile_site = current_app.config.get('TURNSTILE_SITE_KEY', '') if has_app_context() else ''
    turnstile_secret = current_app.config.get('TURNSTILE_SECRET_KEY', '') if has_app_context() else ''
    if turnstile_site and turnstile_secret:
        return {
            'mode': 'turnstile',
            'turnstile_site_key': turnstile_site,
            'captcha_token': '',
            'svg_data_uri': '',
        }

    code = ''.join(secrets.choice(CAPTCHA_CHARSET) for _ in range(5))
    jti = secrets.token_urlsafe(12)
    now = int(time.time())
    exp = now + 300
    token = jwt.encode(
        {
            'purpose': 'captcha',
            'jti': jti,
            'code_hash': _captcha_code_hash(jti, code),
            'iat': now,
            'exp': exp,
        },
        _jwt_secret(),
        algorithm='HS256',
    )

    chars_svg = []
    colors = ('#000078', '#1E3A8A', '#0F172A', '#1B9B0C', '#000078')
    for idx, ch in enumerate(code):
        cx = 24 + idx * 28 + (secrets.randbelow(5) - 2)
        cy = 29 + (secrets.randbelow(7) - 3)
        rot = secrets.randbelow(26) - 13
        col = colors[idx % len(colors)]
        chars_svg.append(
            f'<text x="{cx}" y="{cy}" font-family="Inter,Segoe UI,monospace" font-size="21" '
            f'font-weight="700" fill="{col}" transform="rotate({rot} {cx} {cy})">{ch}</text>'
        )

    noise = []
    for _ in range(4):
        x1, y1 = secrets.randbelow(30), 6 + secrets.randbelow(34)
        x2, y2 = 135 + secrets.randbelow(30), 6 + secrets.randbelow(34)
        qx, qy = 50 + secrets.randbelow(68), 4 + secrets.randbelow(38)
        stroke = '#F49437' if secrets.randbelow(2) == 0 else '#1B9B0C'
        noise.append(
            f'<path d="M{x1} {y1} Q {qx} {qy}, {x2} {y2}" stroke="{stroke}" stroke-opacity="0.45" stroke-width="1.4" fill="none"/>'
        )
    for _ in range(14):
        dx, dy = 8 + secrets.randbelow(152), 5 + secrets.randbelow(36)
        r = 1 + secrets.randbelow(2)
        noise.append(f'<circle cx="{dx}" cy="{dy}" r="{r}" fill="#64748B" fill-opacity="0.35"/>')

    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="168" height="46" viewBox="0 0 168 46">'
        '<rect width="168" height="46" rx="8" fill="#F8FAFC" stroke="#CBD5E1"/>'
        + ''.join(noise)
        + ''.join(chars_svg)
        + '</svg>'
    )
    svg_b64 = base64.b64encode(svg.encode('utf-8')).decode('ascii')
    return {
        'mode': 'builtin',
        'captcha_token': token,
        'svg_data_uri': f'data:image/svg+xml;base64,{svg_b64}',
        'prompt': 'Type the 5 characters shown',
    }


def verify_captcha_challenge(payload: dict) -> tuple[bool, str]:
    """Single-use JWT + Redis-NX CAPTCHA verification (raises CacheUnavailableError if Redis down)."""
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
    answer = str(data.get('captcha_answer') or '').strip().upper()
    if not token or not answer:
        return False, 'Complete the 5-character human verification check.'

    try:
        claims = jwt.decode(token, _jwt_secret(), algorithms=['HS256'])
    except jwt.ExpiredSignatureError:
        return False, 'Security challenge expired. Please refresh and try again.'
    except jwt.InvalidTokenError:
        return False, 'Invalid security challenge token. Refresh and retry.'

    if claims.get('purpose') != 'captcha' or not claims.get('jti') or not claims.get('code_hash'):
        return False, 'Invalid security challenge payload.'

    jti = str(claims['jti'])
    exp = int(claims.get('exp') or (int(time.time()) + 300))
    ttl = max(1, exp - int(time.time()))

    # Consume atomically upon first inspection so concurrent/brute-force replay fails
    consumed = cache_set_nx(f'captcha_used:{jti}', '1', ttl)
    if not consumed:
        return False, 'Security check already used. Refresh and solve the new check.'

    expected_hash = _captcha_code_hash(jti, answer)
    if not hmac.compare_digest(str(claims['code_hash']), expected_hash):
        return False, 'Incorrect security code. Refresh and try again.'
    return True, ''


# =============================================================================
# 6. Access JWTs, Rotating Refresh Tokens & HttpOnly Cookies
# =============================================================================

def issue_access_token(user, session_uid: str, mfa_verified: bool = False) -> str:
    ttl_min = int(current_app.config.get('ACCESS_TOKEN_TTL_MINUTES', 15)) if has_app_context() else 15
    now = datetime.now(timezone.utc)
    role_name = user.role.name if getattr(user, 'role', None) else 'user'
    payload = {
        'type': 'access',
        'sub': user.public_id,
        'uid': user.id,
        'sid': session_uid,
        'sv': int(getattr(user, 'session_version', 1) or 1),
        'role': role_name,
        'mfa': bool(mfa_verified),
        'iat': int(now.timestamp()),
        'exp': int((now + timedelta(minutes=ttl_min)).timestamp()),
    }
    return jwt.encode(payload, _jwt_secret(), algorithm='HS256')


def decode_access_token(token: str) -> dict | None:
    if not token:
        return None
    try:
        claims = jwt.decode(token, _jwt_secret(), algorithms=['HS256'])
        if claims.get('type') != 'access':
            return None
        return claims
    except jwt.InvalidTokenError:
        return None


def generate_refresh_token() -> str:
    return secrets.token_urlsafe(48)


def hash_refresh_token(raw_token: str) -> str:
    return hashlib.sha256(str(raw_token).encode('utf-8')).hexdigest()


def set_auth_cookies(response, access_token: str, refresh_token: str, csrf_token: str, max_age_days: int = 7):
    secure = bool(current_app.config.get('SESSION_COOKIE_SECURE', False)) if has_app_context() else False
    access_ttl = int(current_app.config.get('ACCESS_TOKEN_TTL_MINUTES', 15)) * 60 if has_app_context() else 900
    refresh_ttl = max(1, int(max_age_days)) * 86400

    response.set_cookie(
        'rf_access_token',
        access_token,
        max_age=access_ttl,
        httponly=True,
        secure=secure,
        samesite='Lax',
        path='/',
    )
    response.set_cookie(
        'rf_refresh_token',
        refresh_token,
        max_age=refresh_ttl,
        httponly=True,
        secure=secure,
        samesite='Lax',
        path='/api',
    )
    response.set_cookie(
        'rf_csrf_token',
        csrf_token,
        max_age=refresh_ttl,
        httponly=False,
        secure=secure,
        samesite='Lax',
        path='/',
    )
    return response


def clear_auth_cookies(response):
    secure = bool(current_app.config.get('SESSION_COOKIE_SECURE', False)) if has_app_context() else False
    response.delete_cookie('rf_access_token', path='/', httponly=True, secure=secure, samesite='Lax')
    response.delete_cookie('rf_refresh_token', path='/api', httponly=True, secure=secure, samesite='Lax')
    response.delete_cookie('rf_csrf_token', path='/', httponly=False, secure=secure, samesite='Lax')
    return response
