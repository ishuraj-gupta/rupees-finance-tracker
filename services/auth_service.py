"""Zero-trust Authentication, Argon2id, Salted Email OTP, OAuth Sessions, Reauth & TOTP MFA Service"""
import hashlib
import hmac
import json
import math
import re
import secrets
from datetime import datetime, timedelta, timezone
from flask import current_app, g, has_app_context, request, session
import pyotp
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from core.audit import log_audit
from core.security import (
    cache_pop,
    cache_set,
    cache_set_nx,
    decrypt_sensitive,
    dummy_password_verify,
    encrypt_sensitive,
    generate_refresh_token,
    get_or_create_csrf_token,
    hash_password,
    hash_refresh_token,
    issue_access_token,
    needs_password_rehash,
    validate_password_strength,
    verify_password,
)
from db.database import db
from db.models import (
    AIBudgetPlan,
    AuditLog,
    Budget,
    EmailOTPChallenge,
    FinancialAccount,
    FinancialConsent,
    MFARecoveryCode,
    OTPChallenge,
    PasswordResetToken,
    Payment,
    Role,
    SyncLog,
    SyncedTransaction,
    Transaction,
    User,
    UserSession,
    UserSubscription,
)
from services.notifications import (
    E164_PHONE_PATTERN,
    is_sms_delivery_configured,
    normalize_e164_phone,
)
from services.otp_service import (
    OTPError,
    create_dummy_otp_challenge,
    decode_flow_token,
    issue_otp_challenge,
    verify_otp_challenge,
)
from services.email_service import (
    is_email_delivery_configured,
    send_otp_email,
    send_password_reset_email,
)
from services.entitlement_service import (
    EntitlementService,
    get_authenticated_user,
    get_configured_admin_emails,
)

USERNAME_PATTERN = re.compile(r'^[A-Za-z0-9_.-]{2,32}$')
EMAIL_PATTERN = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')
DUPLICATE_EMAIL_MSG = 'This email address is already registered. Please sign in to your existing account.'


def normalize_email(email: str) -> str:
    """Trim whitespace and lowercase without altering provider-specific local-part characters."""
    return (email or '').strip().lower()


def validate_google_setup_password(password: str) -> tuple[bool, str]:
    """Enforce strictly the five criteria for new Google registration password setup (no trimming)."""
    pw = password if isinstance(password, str) else ''
    if len(pw) < 12:
        return False, 'Password must be at least 12 characters.'
    if not re.search(r'[A-Z]', pw):
        return False, 'Password must contain at least one uppercase letter (A-Z).'
    if not re.search(r'[a-z]', pw):
        return False, 'Password must contain at least one lowercase letter (a-z).'
    if not re.search(r'\d', pw):
        return False, 'Password must contain at least one number (0-9).'
    if not re.search(r'[^A-Za-z0-9\s]', pw):
        return False, 'Password must contain at least one special character (e.g. @, #, $, %, !, or &).'
    return True, ''


def _client_ip() -> str:
    if not has_app_context() or not request:
        return ''
    return (request.remote_addr or '').strip()[:64]


def _device_info() -> str:
    if not has_app_context() or not request:
        return ''
    return str(request.headers.get('User-Agent') or '')[:240]


class AuthService:
    """Zero-trust database-backed authentication service."""

    def _create_session_tokens(self, user: User, remember_me: bool = False, mfa_verified: bool = False) -> dict:
        now = datetime.now(timezone.utc)
        days = int(current_app.config.get('REMEMBER_ME_TTL_DAYS', 30)) if (remember_me and has_app_context()) else (
            int(current_app.config.get('REFRESH_TOKEN_TTL_DAYS', 7)) if has_app_context() else 7
        )
        raw_refresh = generate_refresh_token()
        session_uid = f"sess_{secrets.token_hex(12)}"

        sess_row = UserSession(
            session_uid=session_uid,
            user_id=user.id,
            refresh_token_hash=hash_refresh_token(raw_refresh),
            device_info=_device_info(),
            ip_address=_client_ip(),
            mfa_verified=bool(mfa_verified),
            remember_me=bool(remember_me),
            last_reauth_at=now,
            expires_at=now + timedelta(days=days),
            last_seen_at=now,
        )
        db.session.add(sess_row)
        db.session.commit()

        # Prevent session fixation by clearing pre-auth session state before populating authenticated claims
        session.clear()
        session['username'] = user.username
        session['user_id'] = user.public_id
        session['db_user_id'] = user.id
        session['session_uid'] = session_uid
        session['session_version'] = int(user.session_version or 1)
        session['mfa_verified'] = bool(mfa_verified)
        session.permanent = True
        csrf_tok = get_or_create_csrf_token()
        access_tok = issue_access_token(user, session_uid, mfa_verified=mfa_verified)
        return {
            'session_uid': session_uid,
            'access_token': access_tok,
            'refresh_token': raw_refresh,
            'csrf_token': csrf_tok,
            'cookie_days': days,
        }

    @staticmethod
    def _revoke_all_user_sessions(user: User) -> None:
        now = datetime.now(timezone.utc)
        UserSession.query.filter_by(user_id=user.id, revoked_at=None).update({'revoked_at': now})
        user.session_version = int(user.session_version or 1) + 1
        db.session.commit()

    def register(self, username: str, email: str, password: str, email_verified: bool = False) -> dict:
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

        ok_pw, pw_err = validate_password_strength(password, username=username, email=email)
        if not ok_pw:
            return {'success': False, 'error': pw_err}

        if User.query.filter(func.lower(User.username) == username.lower()).first():
            return {'success': False, 'error': 'Username already exists'}
        if User.query.filter(func.lower(User.email) == email).first():
            return {'success': False, 'code': 'EMAIL_EXISTS', 'error': DUPLICATE_EMAIL_MSG}

        admin_emails = get_configured_admin_emails()
        is_admin = email in admin_emails
        role_name = 'admin' if is_admin else 'user'
        role = Role.query.filter_by(name=role_name).first() or Role.query.filter_by(name='user').first()

        user = User(
            public_id=secrets.token_hex(8),
            username=username,
            email=email,
            password_hash=hash_password(password),
            email_verified=bool(email_verified),
            is_active=True,
            session_version=1,
            role_id=role.id,
            plan_selection_completed=is_admin,
            onboarding_completed=False,
            last_login=datetime.now(timezone.utc),
            last_reauth_at=datetime.now(timezone.utc),
        )
        db.session.add(user)
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            if User.query.filter(func.lower(User.email) == email).first():
                return {'success': False, 'code': 'EMAIL_EXISTS', 'error': DUPLICATE_EMAIL_MSG}
            return {'success': False, 'error': 'Username already exists'}

        log_audit('USER_REGISTERED', user_id=user.id, actor_email=user.email,
                  resource_type='user', resource_id=user.public_id,
                  details={'role': role_name})

        tokens = self._create_session_tokens(user, remember_me=False, mfa_verified=False)
        return {
            'success': True,
            'authenticated': True,
            'user_id': user.public_id,
            'username': user.username,
            'plan_selection_completed': is_admin,
            'redirect_url': '/dashboard' if is_admin else '/pricing',
            '_tokens': tokens,
        }

    def register_start(self, username: str, email: str, password: str, phone_number: str = '') -> tuple[dict, int]:
        """Create account in pending_verification (`is_active=False`) and dispatch Email OTP."""
        username = (username or '').strip()
        email = (email or '').strip().lower()
        password = password or ''
        phone = normalize_e164_phone(phone_number) if phone_number else ''

        if not USERNAME_PATTERN.match(username):
            return {'success': False, 'error': 'Username must be 2-32 characters (letters, numbers, _, ., -)'}, 400
        if not EMAIL_PATTERN.match(email):
            return {'success': False, 'error': 'Please enter a valid email address'}, 400
        if phone and not E164_PHONE_PATTERN.match(phone):
            return {'success': False, 'error': 'Phone number must be in E.164 format (e.g. +919876543210).'}, 400
        ok_pw, pw_err = validate_password_strength(password, username=username, email=email)
        if not ok_pw:
            return {'success': False, 'error': pw_err}, 400

        existing_email = User.query.filter(func.lower(User.email) == email).first()
        if existing_email and (existing_email.is_active or existing_email.email_verified):
            return {'success': False, 'code': 'EMAIL_EXISTS', 'error': DUPLICATE_EMAIL_MSG}, 409
        existing_uname = User.query.filter(func.lower(User.username) == username.lower()).first()
        if existing_uname and (existing_uname.is_active or existing_uname.email_verified or (existing_email is None or existing_uname.id != existing_email.id)):
            return {'success': False, 'error': 'Username already exists'}, 409
        if phone:
            existing_phone = User.query.filter(User.phone_number == phone).first()
            if existing_phone and (existing_phone.is_active or existing_phone.phone_verified or (existing_email is None or existing_phone.id != existing_email.id)):
                return {'success': False, 'code': 'PHONE_EXISTS', 'error': 'Phone number is already registered.'}, 409

        admin_emails = get_configured_admin_emails()
        is_admin = email in admin_emails
        role_name = 'admin' if is_admin else 'user'
        role = Role.query.filter_by(name=role_name).first() or Role.query.filter_by(name='user').first()

        created_new = False
        user = existing_email
        if not user:
            created_new = True
            user = User(
                public_id=secrets.token_hex(8),
                username=username,
                email=email,
                phone_number=(phone or None),
                phone_verified=False,
                account_status='pending_verification',
                password_hash=hash_password(password),
                email_verified=False,
                is_active=False,
                session_version=1,
                role_id=role.id,
                plan_selection_completed=is_admin,
                onboarding_completed=False,
            )
            db.session.add(user)
        else:
            user.username = username
            user.email = email
            if phone:
                user.phone_number = phone
            user.password_hash = hash_password(password)
            user.account_status = 'pending_verification'
            user.is_active = False
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            return {'success': False, 'code': 'EMAIL_EXISTS', 'error': DUPLICATE_EMAIL_MSG}, 409

        try:
            challenge_data = issue_otp_challenge(
                user_id=user.id,
                purpose='register_email',
                channel='email',
                target_value=email,
                enforce_cooldown=True,
            )
        except OTPError as exc:
            if created_new:
                db.session.delete(user)
                db.session.commit()
            return {'success': False, 'code': exc.code, 'error': exc.message, **exc.extra}, exc.status_code

        return {
            'success': True,
            'pending_verification': True,
            'email': email,
            'message': f"Verification code sent to {challenge_data['masked_target']}.",
            **challenge_data,
        }, 200

    def register_verify_email_challenge(self, challenge_id: str, flow_token: str, otp: str) -> tuple[dict, int]:
        try:
            ch = verify_otp_challenge(
                db.session,
                challenge_id=challenge_id,
                flow_token=flow_token,
                purpose='register_email',
                otp=otp,
            )
        except OTPError as exc:
            return {'success': False, 'code': exc.code, 'error': exc.message, **exc.extra}, exc.status_code

        user = db.session.get(User, ch.user_id)
        if not user:
            return {'success': False, 'error': 'Pending registration not found.'}, 404
        if user.email_verified and not user.is_active:
            return {'success': False, 'code': 'ACCOUNT_SUSPENDED', 'error': 'This account has been suspended.'}, 403

        user.email_verified = True
        if is_sms_delivery_configured() and user.phone_number and not user.phone_verified:
            db.session.commit()
            try:
                sms_ch = issue_otp_challenge(
                    user_id=user.id,
                    purpose='register_phone',
                    channel='sms',
                    target_value=user.phone_number,
                    enforce_cooldown=False,
                )
            except OTPError as exc:
                return {'success': False, 'code': exc.code, 'error': exc.message, **exc.extra}, exc.status_code
            return {
                'success': True,
                'status': 'phone_verification_required',
                'pending_verification': True,
                **sms_ch,
            }, 200

        user.is_active = True
        user.account_status = 'active'
        user.last_login = datetime.now(timezone.utc)
        user.last_reauth_at = datetime.now(timezone.utc)
        db.session.commit()

        is_admin = EntitlementService.is_admin_user(user)
        log_audit('USER_REGISTERED', user_id=user.id, actor_email=user.email,
                  resource_type='user', resource_id=user.public_id,
                  details={'verified_via': 'email_otp'})
        tokens = self._create_session_tokens(user, remember_me=False, mfa_verified=False)
        return {
            'success': True,
            'authenticated': True,
            'user_id': user.public_id,
            'username': user.username,
            'plan_selection_completed': is_admin,
            'redirect_url': '/dashboard' if is_admin else '/pricing',
            '_tokens': tokens,
        }, 200

    def register_verify_phone_challenge(self, challenge_id: str, flow_token: str, otp: str) -> tuple[dict, int]:
        try:
            ch = verify_otp_challenge(
                db.session,
                challenge_id=challenge_id,
                flow_token=flow_token,
                purpose='register_phone',
                otp=otp,
            )
        except OTPError as exc:
            return {'success': False, 'code': exc.code, 'error': exc.message, **exc.extra}, exc.status_code

        user = db.session.get(User, ch.user_id)
        if not user:
            return {'success': False, 'error': 'Pending registration not found.'}, 404
        if user.email_verified and user.account_status == 'suspended':
            return {'success': False, 'code': 'ACCOUNT_SUSPENDED', 'error': 'This account has been suspended.'}, 403

        user.phone_verified = True
        user.is_active = True
        user.account_status = 'active'
        user.last_login = datetime.now(timezone.utc)
        user.last_reauth_at = datetime.now(timezone.utc)
        db.session.commit()

        is_admin = EntitlementService.is_admin_user(user)
        log_audit('USER_REGISTERED', user_id=user.id, actor_email=user.email,
                  resource_type='user', resource_id=user.public_id,
                  details={'verified_via': 'email_and_sms_otp'})
        tokens = self._create_session_tokens(user, remember_me=False, mfa_verified=False)
        return {
            'success': True,
            'authenticated': True,
            'user_id': user.public_id,
            'username': user.username,
            'plan_selection_completed': is_admin,
            'redirect_url': '/dashboard' if is_admin else '/pricing',
            '_tokens': tokens,
        }, 200

    def register_verify_otp(self, email: str, otp_code: str) -> tuple[dict, int]:
        email = (email or '').strip().lower()
        ok, err, _ = self.verify_email_otp(email, otp_code, purpose='register')
        if not ok:
            return {'success': False, 'code': 'OTP_INVALID', 'error': err}, 400

        user = User.query.filter(func.lower(User.email) == email).first()
        if not user:
            return {'success': False, 'error': 'Pending registration not found.'}, 404
        if user.email_verified and not user.is_active:
            return {'success': False, 'code': 'ACCOUNT_SUSPENDED', 'error': 'This account has been suspended.'}, 403

        user.is_active = True
        user.email_verified = True
        user.last_login = datetime.now(timezone.utc)
        user.last_reauth_at = datetime.now(timezone.utc)
        db.session.commit()

        is_admin = EntitlementService.is_admin_user(user)
        log_audit('USER_REGISTERED', user_id=user.id, actor_email=user.email,
                  resource_type='user', resource_id=user.public_id,
                  details={'verified_via': 'email_otp'})

        tokens = self._create_session_tokens(user, remember_me=False, mfa_verified=False)
        return {
            'success': True,
            'authenticated': True,
            'user_id': user.public_id,
            'username': user.username,
            'plan_selection_completed': is_admin,
            'redirect_url': '/dashboard' if is_admin else '/pricing',
            '_tokens': tokens,
        }, 200

    def login(self, identifier: str, password: str, remember_me: bool = False) -> dict:
        identifier = (identifier or '').strip()
        password = password or ''
        if not identifier or not password:
            return {'success': False, 'error': 'Username and password are required'}

        user = User.query.filter(
            (func.lower(User.username) == identifier.lower()) | (func.lower(User.email) == identifier.lower())
        ).first()

        now = datetime.now(timezone.utc)
        if not user:
            dummy_password_verify(password)
            log_audit('LOGIN_FAILED', actor_email=identifier, resource_type='auth', details={'reason': 'invalid_credentials'})
            return {'success': False, 'error': 'Invalid username or password'}

        if user.locked_until:
            lu = user.locked_until if user.locked_until.tzinfo else user.locked_until.replace(tzinfo=timezone.utc)
            if lu > now:
                wait_mins = max(1, int((lu - now).total_seconds() // 60) + 1)
                return {
                    'success': False,
                    'code': 'ACCOUNT_LOCKED',
                    'error': f'Account temporarily locked due to failed attempts. Try again in {wait_mins} min.',
                }

        if not user.is_active:
            if user.email_verified:
                return {
                    'success': False,
                    'code': 'ACCOUNT_SUSPENDED',
                    'error': 'This account has been suspended. Please contact support.',
                }
            return {
                'success': False,
                'code': 'PENDING_VERIFICATION',
                'error': 'Verify your email with the 6-digit OTP code before signing in.',
            }

        if not verify_password(user.password_hash, password):
            user.failed_login_attempts = int(user.failed_login_attempts or 0) + 1
            locked_now = False
            if user.failed_login_attempts >= 5:
                user.locked_until = now + timedelta(minutes=15)
                locked_now = True
            db.session.commit()
            log_audit('LOGIN_FAILED', user_id=user.id, actor_email=user.email, resource_type='auth',
                      details={'reason': 'invalid_password', 'attempts': user.failed_login_attempts})
            if locked_now:
                log_audit('ACCOUNT_LOCKED', user_id=user.id, actor_email=user.email, resource_type='auth')
            return {'success': False, 'error': 'Invalid username or password'}

        user.failed_login_attempts = 0
        user.locked_until = None

        # Upgrade legacy bcrypt / SHA-256 / older Argon2 hashes transparently
        if needs_password_rehash(user.password_hash):
            user.password_hash = hash_password(password)

        admin_emails = get_configured_admin_emails()
        if user.email.lower() in admin_emails:
            admin_role = Role.query.filter_by(name='admin').first()
            if admin_role and user.role_id != admin_role.id:
                user.role_id = admin_role.id

        user.last_login = now
        user.last_reauth_at = now
        db.session.commit()

        tokens = self._create_session_tokens(user, remember_me=remember_me, mfa_verified=(not bool(user.mfa_enabled)))
        log_audit('LOGIN_SUCCESS', user_id=user.id, actor_email=user.email, resource_type='auth',
                  details={'mfa_pending': bool(user.mfa_enabled)})

        ent = EntitlementService.resolve_user_entitlements(user)
        redirect_url = '/dashboard' if ent['plan_selection_completed'] else '/pricing'
        return {
            'success': True,
            'username': user.username,
            'user_id': user.public_id,
            'email': user.email,
            'mfa_required': bool(user.mfa_enabled),
            'plan_selection_completed': ent['plan_selection_completed'],
            'onboarding_completed': bool(user.onboarding_completed),
            'redirect_url': redirect_url,
            'entitlements': ent,
            '_tokens': tokens,
        }

    def issue_google_password_setup_token(self, user: User) -> str:
        """Issue a short-lived (15 min) single-use token bound to this Google user for initial password setup."""
        raw_token = secrets.token_urlsafe(32)
        tok_hash = hashlib.sha256(raw_token.encode('utf-8')).hexdigest()
        cache_set(f'g_pw_setup:{tok_hash}', str(user.id), ttl_seconds=900)
        session['google_pw_setup_token'] = raw_token
        return raw_token

    def login_or_register_google_user(self, google_sub: str, email: str, full_name: str = '', intent: str = 'login') -> dict:
        """Authenticate or register a verified Google OIDC user into the standard session & subscription flow."""
        email = (email or '').strip().lower()
        google_sub = (google_sub or '').strip()
        intent = 'register' if (intent or '').strip().lower() == 'register' else 'login'
        if not email or not google_sub:
            return {'success': False, 'error': 'Google account email and identity are required.'}

        user = User.query.filter((User.google_sub == google_sub) | (func.lower(User.email) == email)).first()
        admin_emails = get_configured_admin_emails()
        is_admin = email in admin_emails
        now = datetime.now(timezone.utc)
        is_new_google_registration = False

        if not user:
            is_new_google_registration = True
            base = re.sub(r'[^A-Za-z0-9_.-]', '', (full_name or email.split('@')[0]).replace(' ', '_'))[:22]
            if len(base) < 2:
                base = 'user'
            candidate = base
            while User.query.filter(func.lower(User.username) == candidate.lower()).first():
                candidate = f"{base[:20]}_{secrets.token_hex(2)}"

            role_name = 'admin' if is_admin else 'user'
            role = Role.query.filter_by(name=role_name).first() or Role.query.filter_by(name='user').first()
            user = User(
                public_id=secrets.token_hex(8),
                username=candidate,
                email=email,
                password_hash=hash_password(secrets.token_urlsafe(32)),
                auth_provider='google',
                google_sub=google_sub,
                needs_password_setup=(intent == 'register'),
                email_verified=True,
                is_active=True,
                session_version=1,
                role_id=role.id,
                plan_selection_completed=is_admin,
                onboarding_completed=False,
                last_login=now,
                last_reauth_at=now,
            )
            db.session.add(user)
            try:
                db.session.commit()
            except IntegrityError:
                db.session.rollback()
                user = User.query.filter((User.google_sub == google_sub) | (func.lower(User.email) == email)).first()
                if not user:
                    return {'success': False, 'code': 'EMAIL_EXISTS', 'error': DUPLICATE_EMAIL_MSG}
                if user.google_sub and user.google_sub != google_sub:
                    log_audit('GOOGLE_ACCOUNT_MISMATCH_BLOCKED', user_id=user.id, actor_email=email, resource_type='auth')
                    return {'success': False, 'code': 'GOOGLE_ACCOUNT_MISMATCH', 'error': 'This email is already linked to a different Google account.'}
                is_new_google_registration = False
            else:
                log_audit('GOOGLE_OAUTH_REGISTERED', user_id=user.id, actor_email=user.email,
                          resource_type='user', resource_id=user.public_id,
                          details={'intent': intent, 'needs_password_setup': bool(user.needs_password_setup)})
        else:
            if user.google_sub and user.google_sub != google_sub:
                log_audit('GOOGLE_ACCOUNT_MISMATCH_BLOCKED', user_id=user.id, actor_email=email, resource_type='auth')
                return {'success': False, 'code': 'GOOGLE_ACCOUNT_MISMATCH', 'error': 'This email is already linked to a different Google account.'}
            if user.email_verified and not user.is_active:
                log_audit('GOOGLE_SUSPENDED_LOGIN_BLOCKED', user_id=user.id, actor_email=user.email, resource_type='auth')
                return {'success': False, 'code': 'ACCOUNT_SUSPENDED', 'error': 'This account has been suspended.'}
            # Defend against pre-registration hijacking: if claiming an unverified/inactive password account,
            # invalidate the untrusted pre-registered password hash before activating via Google.
            if not user.email_verified and (user.auth_provider or 'password') != 'google':
                user.password_hash = hash_password(secrets.token_urlsafe(32))
                user.auth_provider = 'google'
                user.session_version = int(user.session_version or 1) + 1
                user.is_active = True
                if intent == 'register':
                    user.needs_password_setup = True
                log_audit('GOOGLE_CLAIMED_UNVERIFIED_ACCOUNT', user_id=user.id, actor_email=user.email, resource_type='auth')
            if not user.google_sub:
                user.google_sub = google_sub
            if not user.email_verified:
                user.email_verified = True
                user.is_active = True
            if is_admin:
                admin_role = Role.query.filter_by(name='admin').first()
                if admin_role and user.role_id != admin_role.id:
                    user.role_id = admin_role.id
            user.last_login = now
            user.last_reauth_at = now
            db.session.commit()
            log_audit('GOOGLE_OAUTH_LOGIN', user_id=user.id, actor_email=user.email, resource_type='auth')

        tokens = self._create_session_tokens(user, remember_me=True, mfa_verified=(not bool(user.mfa_enabled)))
        ent = EntitlementService.resolve_user_entitlements(user)
        if (user.auth_provider or 'password') == 'google' and bool(user.needs_password_setup):
            self.issue_google_password_setup_token(user)
            redirect_url = '/set-password'
        else:
            redirect_url = '/dashboard' if ent['plan_selection_completed'] else '/pricing'
        return {
            'success': True,
            'username': user.username,
            'mfa_required': bool(user.mfa_enabled),
            'needs_password_setup': bool(user.needs_password_setup),
            'redirect_url': redirect_url,
            'entitlements': ent,
            '_tokens': tokens,
        }

    def set_initial_google_password(self, user: User, new_password: str, repeat_password: str, setup_token: str = '') -> tuple[dict, int]:
        """Atomically assign the initial password for a newly registered Google account (single-use)."""
        if not user:
            return {'success': False, 'error': 'Authentication required.'}, 401
        if (user.auth_provider or 'password') != 'google' or not bool(user.needs_password_setup):
            return {
                'success': False,
                'code': 'PASSWORD_SETUP_NOT_ALLOWED',
                'error': 'Initial password setup is not available for this account.',
            }, 409

        if not isinstance(new_password, str) or not isinstance(repeat_password, str):
            return {'success': False, 'error': 'Both password fields are required.'}, 400
        if new_password != repeat_password:
            return {'success': False, 'code': 'PASSWORD_MISMATCH', 'error': 'Passwords do not match.'}, 400

        ok_pw, pw_err = validate_google_setup_password(new_password)
        if not ok_pw:
            return {'success': False, 'code': 'PASSWORD_POLICY_FAILED', 'error': pw_err}, 400

        # Validate & consume short-lived single-use setup token AFTER password policy checks
        # so typos do not consume the user's setup token prematurely.
        provided_tok = (setup_token or '').strip()
        sess_tok = (session.get('google_pw_setup_token') or '').strip()
        token_to_verify = provided_tok or sess_tok
        if token_to_verify:
            tok_hash = hashlib.sha256(token_to_verify.encode('utf-8')).hexdigest()
            bound_uid = cache_pop(f'g_pw_setup:{tok_hash}')
            if not bound_uid or str(bound_uid) != str(user.id):
                return {
                    'success': False,
                    'code': 'SETUP_TOKEN_INVALID',
                    'error': 'Your password setup session has expired or was already used. Refresh the page and try again.',
                }, 400

        new_hash = hash_password(new_password)
        # Atomic single-use update prevents duplicate or concurrent overwrites
        updated = User.query.filter_by(
            id=user.id,
            auth_provider='google',
            needs_password_setup=True,
        ).update(
            {
                'password_hash': new_hash,
                'needs_password_setup': False,
                'failed_login_attempts': 0,
                'locked_until': None,
            },
            synchronize_session=False,
        )
        if updated != 1:
            db.session.rollback()
            return {
                'success': False,
                'code': 'PASSWORD_ALREADY_SET',
                'error': 'A password has already been set for this account.',
            }, 409
        db.session.commit()
        db.session.refresh(user)

        # Rotate sessions & tokens on credential assignment
        self._revoke_all_user_sessions(user)
        tokens = self._create_session_tokens(user, remember_me=True, mfa_verified=(not bool(user.mfa_enabled)))

        log_audit('GOOGLE_INITIAL_PASSWORD_SET', user_id=user.id, actor_email=user.email, resource_type='auth')
        ent = EntitlementService.resolve_user_entitlements(user)
        redirect_url = '/dashboard' if ent['plan_selection_completed'] else '/pricing'
        return {
            'success': True,
            'message': 'Password set successfully.',
            'redirect_url': redirect_url,
            '_tokens': tokens,
        }, 200

    def refresh_session(self, raw_refresh_token: str) -> tuple[dict, int]:
        """Rotate refresh token cleanly; detect & revoke session on refresh replay."""
        raw_refresh_token = (raw_refresh_token or '').strip()
        if not raw_refresh_token:
            return {'success': False, 'error': 'Refresh token required.', 'code': 'REFRESH_REQUIRED'}, 401

        rt_hash = hash_refresh_token(raw_refresh_token)
        sess_row = UserSession.query.filter_by(refresh_token_hash=rt_hash).first()

        if not sess_row:
            replayed_sid = cache_pop(f'rotated_rt:{rt_hash}')
            if replayed_sid:
                compromised = UserSession.query.filter_by(session_uid=replayed_sid).first()
                if compromised:
                    compromised.revoked_at = datetime.now(timezone.utc)
                    db.session.commit()
                    log_audit('REFRESH_REUSE_DETECTED', user_id=compromised.user_id,
                              resource_type='session', resource_id=replayed_sid)
                return {
                    'success': False,
                    'error': 'Refresh token reuse detected. Session revoked.',
                    'code': 'REFRESH_REUSE_DETECTED',
                }, 401
            return {'success': False, 'error': 'Invalid refresh token.', 'code': 'REFRESH_INVALID'}, 401

        now = datetime.now(timezone.utc)
        exp = sess_row.expires_at if sess_row.expires_at.tzinfo else sess_row.expires_at.replace(tzinfo=timezone.utc)
        if sess_row.revoked_at is not None or exp <= now:
            return {'success': False, 'error': 'Session expired or revoked.', 'code': 'SESSION_REVOKED'}, 401

        user = db.session.get(User, sess_row.user_id)
        if not user or not user.is_active:
            return {'success': False, 'error': 'User inactive.', 'code': 'UNAUTHORIZED'}, 401

        days = int(current_app.config.get('REMEMBER_ME_TTL_DAYS', 30)) if (sess_row.remember_me and has_app_context()) else (
            int(current_app.config.get('REFRESH_TOKEN_TTL_DAYS', 7)) if has_app_context() else 7
        )
        cache_set(f'rotated_rt:{rt_hash}', sess_row.session_uid, ttl_seconds=days * 86400)

        new_refresh = generate_refresh_token()
        sess_row.refresh_token_hash = hash_refresh_token(new_refresh)
        sess_row.last_seen_at = now
        sess_row.expires_at = now + timedelta(days=days)
        db.session.commit()

        csrf_tok = get_or_create_csrf_token()
        access_tok = issue_access_token(user, sess_row.session_uid, mfa_verified=bool(sess_row.mfa_verified))
        return {
            'success': True,
            'session_uid': sess_row.session_uid,
            '_tokens': {
                'session_uid': sess_row.session_uid,
                'access_token': access_tok,
                'refresh_token': new_refresh,
                'csrf_token': csrf_tok,
                'cookie_days': days,
            },
        }, 200

    def logout(self) -> dict:
        username = session.get('username')
        db_user_id = session.get('db_user_id')
        sess_uid = session.get('session_uid')
        if sess_uid:
            row = UserSession.query.filter_by(session_uid=sess_uid).first()
            if row and row.revoked_at is None:
                row.revoked_at = datetime.now(timezone.utc)
                db.session.commit()
        if username:
            log_audit('LOGOUT', user_id=db_user_id, actor_email=username, resource_type='auth')
        session.clear()
        return {'success': True}

    def logout_all(self, user: User) -> dict:
        self._revoke_all_user_sessions(user)
        log_audit('LOGOUT_ALL_SESSIONS', user_id=user.id, actor_email=user.email, resource_type='auth')
        session.clear()
        return {'success': True, 'message': 'All active sessions have been signed out.'}

    def list_sessions(self, user: User) -> list[dict]:
        now = datetime.now(timezone.utc)
        rows = (
            UserSession.query.filter_by(user_id=user.id, revoked_at=None)
            .filter(UserSession.expires_at > now)
            .order_by(UserSession.last_seen_at.desc())
            .all()
        )
        cur_sid = session.get('session_uid') or (getattr(g, 'current_session', None).session_uid if getattr(g, 'current_session', None) else None)
        return [
            {
                'session_uid': r.session_uid,
                'device_info': r.device_info or 'Web Session',
                'ip_address': r.ip_address or '',
                'mfa_verified': bool(r.mfa_verified),
                'current': (r.session_uid == cur_sid),
                'created_at': r.created_at.isoformat() if r.created_at else None,
                'last_seen_at': r.last_seen_at.isoformat() if r.last_seen_at else None,
                'expires_at': r.expires_at.isoformat() if r.expires_at else None,
            }
            for r in rows
        ]

    def revoke_session(self, user: User, session_uid: str) -> tuple[dict, int]:
        row = UserSession.query.filter_by(session_uid=session_uid, user_id=user.id).first()
        if not row:
            return {'success': False, 'error': 'Session not found.'}, 404
        row.revoked_at = datetime.now(timezone.utc)
        db.session.commit()
        log_audit('SESSION_REVOKED', user_id=user.id, actor_email=user.email, resource_type='session', resource_id=session_uid)
        return {'success': True}, 200

    def reauthenticate(self, user: User, password: str, totp_code: str = '') -> tuple[dict, int]:
        """Re-verify password (+ TOTP if MFA enabled); revokes session after 5 failures."""
        now = datetime.now(timezone.utc)
        if not verify_password(user.password_hash, password or ''):
            user.failed_login_attempts = int(user.failed_login_attempts or 0) + 1
            if user.failed_login_attempts >= 5:
                user.locked_until = now + timedelta(minutes=15)
                sess = getattr(g, 'current_session', None)
                if sess:
                    sess.revoked_at = now
                session.clear()
                db.session.commit()
                log_audit('REAUTH_LOCKOUT_SESSION_REVOKED', user_id=user.id, actor_email=user.email, resource_type='auth')
                return {'success': False, 'code': 'ACCOUNT_LOCKED', 'error': 'Too many failed reauth attempts. Session revoked.'}, 401
            db.session.commit()
            return {'success': False, 'error': 'Incorrect password confirmation.'}, 401

        if user.mfa_enabled:
            ok_mfa, mfa_err = self._verify_totp_or_recovery(user, totp_code)
            if not ok_mfa:
                return {'success': False, 'code': 'MFA_INVALID', 'error': mfa_err}, 401

        user.failed_login_attempts = 0
        user.locked_until = None
        user.last_reauth_at = now
        sess = getattr(g, 'current_session', None)
        if sess:
            sess.last_reauth_at = now
            sess.mfa_verified = True
        db.session.commit()
        session['mfa_verified'] = True
        log_audit('REAUTH_SUCCESS', user_id=user.id, actor_email=user.email, resource_type='auth')
        return {'success': True}, 200

    # =========================================================================
    # Administrator TOTP MFA (RFC 6238)
    # =========================================================================

    def mfa_enroll_start(self, user: User) -> tuple[dict, int]:
        if not EntitlementService.is_admin_user(user):
            return {'success': False, 'error': 'MFA enrollment is reserved for administrator roles.'}, 403

        secret = pyotp.random_base32()
        user.totp_secret_enc = encrypt_sensitive(secret)
        MFARecoveryCode.query.filter_by(user_id=user.id).delete()

        plain_codes = []
        for _ in range(8):
            code = f"{secrets.token_hex(2).upper()}-{secrets.token_hex(2).upper()}"
            plain_codes.append(code)
            c_hash = hmac.new(str(user.public_id).encode('utf-8'), code.encode('utf-8'), hashlib.sha256).hexdigest()
            db.session.add(MFARecoveryCode(user_id=user.id, code_hash=c_hash))
        db.session.commit()

        totp = pyotp.TOTP(secret)
        uri = totp.provisioning_uri(name=user.email, issuer_name='Rupees Finance Tracker')
        log_audit('MFA_ENROLL_STARTED', user_id=user.id, actor_email=user.email, resource_type='mfa')
        return {
            'success': True,
            'otpauth_uri': uri,
            'recovery_codes': plain_codes,
        }, 200

    def _verify_totp_or_recovery(self, user: User, code: str) -> tuple[bool, str]:
        code = (code or '').strip()
        if not code:
            return False, 'Enter a 6-digit TOTP or recovery code.'
        secret = decrypt_sensitive(user.totp_secret_enc or '')
        if not secret:
            return False, 'TOTP MFA is not initialized.'

        if code.isdigit() and len(code) == 6:
            totp = pyotp.TOTP(secret)
            if not totp.verify(code, valid_window=1):
                return False, 'Invalid or expired TOTP code.'
            time_step = int(datetime.now(timezone.utc).timestamp() // 30)
            if not cache_set_nx(f'totp_used:{user.id}:{time_step}', '1', 90):
                return False, 'TOTP code already used. Wait for the next 30-second code.'
            return True, ''

        # Single-use recovery code path
        c_hash = hmac.new(str(user.public_id).encode('utf-8'), code.upper().encode('utf-8'), hashlib.sha256).hexdigest()
        rec = MFARecoveryCode.query.filter_by(user_id=user.id, code_hash=c_hash, used_at=None).first()
        if not rec:
            return False, 'Invalid or already used MFA code.'
        rec.used_at = datetime.now(timezone.utc)
        db.session.commit()
        return True, ''

    def mfa_enroll_verify(self, user: User, code: str) -> tuple[dict, int]:
        if not EntitlementService.is_admin_user(user):
            return {'success': False, 'error': 'Administrator role required.'}, 403
        ok, err = self._verify_totp_or_recovery(user, code)
        if not ok:
            return {'success': False, 'error': err, 'code': 'MFA_INVALID'}, 400
        user.mfa_enabled = True
        sess = getattr(g, 'current_session', None)
        if sess:
            sess.mfa_verified = True
        session['mfa_verified'] = True
        db.session.commit()
        log_audit('MFA_ENROLL_COMPLETED', user_id=user.id, actor_email=user.email, resource_type='mfa')
        return {'success': True, 'mfa_enabled': True}, 200

    def mfa_challenge(self, user: User, code: str) -> tuple[dict, int]:
        if not user.mfa_enabled:
            return {'success': True, 'mfa_verified': True}, 200
        ok, err = self._verify_totp_or_recovery(user, code)
        if not ok:
            log_audit('MFA_CHALLENGE_FAILED', user_id=user.id, actor_email=user.email, resource_type='mfa')
            return {'success': False, 'error': err, 'code': 'MFA_INVALID'}, 401

        now = datetime.now(timezone.utc)
        user.last_reauth_at = now
        sess = getattr(g, 'current_session', None)
        if sess:
            sess.mfa_verified = True
            sess.last_reauth_at = now
        session['mfa_verified'] = True
        db.session.commit()

        sid = sess.session_uid if sess else (session.get('session_uid') or f"sess_{secrets.token_hex(8)}")
        cookie_days = (
            int(current_app.config.get('REMEMBER_ME_TTL_DAYS', 30))
            if (sess and sess.remember_me and has_app_context())
            else (int(current_app.config.get('REFRESH_TOKEN_TTL_DAYS', 7)) if has_app_context() else 7)
        )
        access_tok = issue_access_token(user, sid, mfa_verified=True)
        refresh_tok = generate_refresh_token()
        if sess:
            if sess.refresh_token_hash:
                cache_set(f'rotated_rt:{sess.refresh_token_hash}', sess.session_uid, ttl_seconds=cookie_days * 86400)
            sess.refresh_token_hash = hash_refresh_token(refresh_tok)
            db.session.commit()
        log_audit('MFA_CHALLENGE_PASSED', user_id=user.id, actor_email=user.email, resource_type='mfa')
        return {
            'success': True,
            'mfa_verified': True,
            '_tokens': {
                'session_uid': sid,
                'access_token': access_tok,
                'refresh_token': refresh_tok,
                'csrf_token': get_or_create_csrf_token(),
                'cookie_days': cookie_days,
            },
        }, 200

    def get_current_user_model(self) -> User | None:
        return get_authenticated_user()

    def get_current_user(self) -> dict | None:
        user = self.get_current_user_model()
        if not user:
            return None
        ent = EntitlementService.resolve_user_entitlements(user)
        return {
            'id': user.public_id,
            'username': user.username,
            'email': user.email,
            'auth_provider': user.auth_provider or 'local',
            'needs_password_setup': bool(user.needs_password_setup),
            'email_verified': bool(user.email_verified),
            'mfa_enabled': bool(user.mfa_enabled),
            'role': ent['role'],
            'is_admin': ent['is_admin'],
            'plan_selection_completed': ent['plan_selection_completed'],
            'onboarding_completed': bool(user.onboarding_completed),
            'default_monthly_income': user.default_monthly_income,
            'financial_goal': user.financial_goal or '',
            'created_at': user.created_at.isoformat() if user.created_at else '',
            'entitlements': ent,
            'csrf_token': get_or_create_csrf_token(),
        }

    def is_authenticated(self) -> bool:
        return self.get_current_user_model() is not None

    def request_password_reset(self, email: str) -> dict:
        email = (email or '').strip().lower()
        if not EMAIL_PATTERN.match(email):
            return {'success': False, 'error': 'Please enter a valid email address'}

        user = User.query.filter(func.lower(User.email) == email).first()
        generic_msg = 'If an account matches this email, password reset instructions have been dispatched.'
        email_ready = is_email_delivery_configured()
        if not user or (user.email_verified and not user.is_active):
            return {'success': True, 'message': generic_msg, 'email_delivery_configured': bool(email_ready)}

        raw_token = secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(raw_token.encode('utf-8')).hexdigest()
        expires_at = datetime.now(timezone.utc) + timedelta(minutes=15)

        db.session.add(PasswordResetToken(
            user_id=user.id,
            token_hash=token_hash,
            expires_at=expires_at,
        ))
        db.session.commit()
        log_audit('PASSWORD_RESET_REQUESTED', user_id=user.id, actor_email=user.email, resource_type='auth')

        if email_ready:
            send_password_reset_email(user.email, raw_token)

        payload = {'success': True, 'message': generic_msg, 'email_delivery_configured': bool(email_ready)}
        if has_app_context() and current_app.config.get('TESTING'):
            payload['reset_token'] = raw_token
        return payload

    def reset_password(self, token: str, new_password: str) -> dict:
        token = (token or '').strip()
        new_password = new_password or ''
        if not token:
            return {'success': False, 'error': 'Reset token is required'}

        token_hash = hashlib.sha256(token.encode('utf-8')).hexdigest()
        record = PasswordResetToken.query.filter_by(token_hash=token_hash).first()
        now = datetime.now(timezone.utc)

        if not record or record.used_at is not None:
            return {'success': False, 'error': 'Invalid or already used reset token'}

        exp = record.expires_at if record.expires_at.tzinfo else record.expires_at.replace(tzinfo=timezone.utc)
        if exp < now:
            return {'success': False, 'error': 'Reset token has expired'}

        user = db.session.get(User, record.user_id)
        if not user:
            return {'success': False, 'error': 'User not found'}
        if user.email_verified and not user.is_active:
            return {'success': False, 'error': 'This account has been suspended.'}

        ok_pw, pw_err = validate_password_strength(new_password, username=user.username, email=user.email)
        if not ok_pw:
            return {'success': False, 'error': pw_err}

        user.password_hash = hash_password(new_password)
        user.needs_password_setup = False
        user.failed_login_attempts = 0
        user.locked_until = None
        record.used_at = now
        self._revoke_all_user_sessions(user)

        log_audit('PASSWORD_RESET_COMPLETED', user_id=user.id, actor_email=user.email, resource_type='auth')
        return {'success': True, 'message': 'Password updated and all sessions signed out. You may now sign in.'}

    def reset_password_with_otp(self, email: str, otp_code: str, new_password: str) -> tuple[dict, int]:
        email = (email or '').strip().lower()
        ok, err, user = self.verify_email_otp(email, otp_code, purpose='recovery')
        if not ok or not user:
            return {'success': False, 'error': err or 'Invalid recovery code.', 'code': 'OTP_INVALID'}, 400
        if user.email_verified and not user.is_active:
            return {'success': False, 'error': 'This account has been suspended.', 'code': 'ACCOUNT_SUSPENDED'}, 403
        ok_pw, pw_err = validate_password_strength(new_password, username=user.username, email=user.email)
        if not ok_pw:
            return {'success': False, 'error': pw_err}, 400
        user.password_hash = hash_password(new_password)
        user.needs_password_setup = False
        user.failed_login_attempts = 0
        user.locked_until = None
        self._revoke_all_user_sessions(user)
        log_audit('PASSWORD_RESET_VIA_OTP', user_id=user.id, actor_email=user.email, resource_type='auth')
        return {'success': True, 'message': 'Password updated and previous sessions revoked.'}, 200

    def update_profile(self, user: User, data: dict) -> dict:
        if 'role' in data or 'role_id' in data or 'is_admin' in data:
            log_audit('ROLE_ESCALATION_BLOCKED', user_id=user.id, actor_email=user.email, resource_type='user')
            return {'success': False, 'error': 'Role cannot be modified by user'}

        if 'email' in data and data['email']:
            new_email = str(data['email']).strip().lower()
            if not EMAIL_PATTERN.match(new_email):
                return {'success': False, 'error': 'Invalid email format'}
            if new_email != (user.email or '').strip().lower():
                return {
                    'success': False,
                    'code': 'EMAIL_VERIFICATION_REQUIRED',
                    'error': 'To change your email address, request and verify an OTP sent to the new address.',
                }

        if 'default_monthly_income' in data and data['default_monthly_income'] not in (None, ''):
            try:
                inc = float(data['default_monthly_income'])
                if not math.isfinite(inc) or inc < 0:
                    return {'success': False, 'error': 'Invalid monthly income'}
                user.default_monthly_income = round(inc, 2)
            except (TypeError, ValueError):
                return {'success': False, 'error': 'Invalid monthly income'}

        if 'financial_goal' in data:
            user.financial_goal = str(data['financial_goal'] or '').strip()[:255]

        if 'onboarding_completed' in data:
            user.onboarding_completed = bool(data['onboarding_completed'])

        db.session.commit()
        return {'success': True, 'user': self.get_current_user()}

    def request_email_change(self, user: User, new_email: str) -> tuple[dict, int]:
        """Initiate OTP-verified email change without altering the existing email until verified."""
        target_email = (new_email or '').strip().lower()
        if not EMAIL_PATTERN.match(target_email):
            return {'success': False, 'error': 'Enter a valid new email address.'}, 400
        if target_email == (user.email or '').strip().lower():
            return {'success': False, 'error': 'New email must differ from your current email.'}, 400
        existing = User.query.filter(func.lower(User.email) == target_email, User.id != user.id).first()
        if existing:
            return {'success': False, 'error': 'Unable to use this email address.'}, 400

        payload, status = self.send_email_otp(target_email, purpose='email_change', allow_inactive_user=False)
        if status < 400:
            log_audit('EMAIL_CHANGE_REQUESTED', user_id=user.id, actor_email=user.email,
                      resource_type='user', resource_id=user.public_id)
        return payload, status

    def verify_email_change(self, user: User, new_email: str, otp_code: str) -> tuple[dict, int]:
        """Verify single-use OTP sent to new address and atomically update user.email."""
        target_email = (new_email or '').strip().lower()
        if not EMAIL_PATTERN.match(target_email):
            return {'success': False, 'error': 'Enter a valid new email address.'}, 400
        if target_email == (user.email or '').strip().lower():
            return {'success': False, 'error': 'New email must differ from your current email.'}, 400
        existing = User.query.filter(func.lower(User.email) == target_email, User.id != user.id).first()
        if existing:
            return {'success': False, 'error': 'Email address is already associated with another account.'}, 409

        ok, err, _ = self.verify_email_otp(target_email, otp_code, purpose='email_change')
        if not ok:
            return {'success': False, 'code': 'OTP_INVALID', 'error': err or 'Invalid verification code.'}, 400

        user.email = target_email
        user.email_verified = True
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            log_audit('EMAIL_CHANGE_CONFLICT', user_id=user.id, actor_email=user.email,
                      resource_type='user', resource_id=user.public_id)
            return {'success': False, 'error': 'Email address is already associated with another account.'}, 409
        log_audit('EMAIL_CHANGED', user_id=user.id, actor_email=target_email,
                  resource_type='user', resource_id=user.public_id)
        return {'success': True, 'message': 'Email address updated and verified.', 'user': self.get_current_user()}, 200

    def change_password(self, user: User, current_password: str, new_password: str) -> dict:
        if not verify_password(user.password_hash, current_password or ''):
            return {'success': False, 'error': 'Current password is incorrect'}
        ok_pw, pw_err = validate_password_strength(new_password, username=user.username, email=user.email)
        if not ok_pw:
            return {'success': False, 'error': pw_err}
        user.password_hash = hash_password(new_password)
        self._revoke_all_user_sessions(user)
        tokens = self._create_session_tokens(user, remember_me=False, mfa_verified=(not bool(user.mfa_enabled)))
        log_audit('PASSWORD_CHANGED', user_id=user.id, actor_email=user.email, resource_type='auth')
        return {
            'success': True,
            'message': 'Password updated successfully. All other sessions have been signed out.',
            '_tokens': tokens,
        }

    def delete_account(self, user: User, password: str) -> dict:
        """Permanently delete a user account and associated financial records (Google Play & DPDP compliant)."""
        if EntitlementService.is_admin_user(user):
            return {'success': False, 'error': 'Primary administrator account cannot be self-deleted.'}
        provided = (password or '').strip()
        is_google_user = (user.auth_provider or 'local') == 'google'
        if is_google_user:
            if provided != 'DELETE' and not verify_password(user.password_hash, password or ''):
                return {'success': False, 'error': 'Type DELETE to confirm permanent account deletion.'}
        elif not verify_password(user.password_hash, password or ''):
            return {'success': False, 'error': 'Incorrect password confirmation.'}

        uid = user.id
        pub_id = user.public_id
        user_email = (user.email or '').lower()
        try:
            from db.models import (
                AdminPreference,
                AnalyticsEvent,
                DeletedAccountTombstone,
                PromoRedemption,
                RetainedAccountingRecord,
                SupportAccessGrant,
            )
            # Preserve statutory verified/refunded accounting records anonymously (zero PII)
            anon_ref = hashlib.sha256(f'deleted:{pub_id}'.encode('utf-8')).hexdigest()[:32]
            statutory_payments = Payment.query.filter(
                Payment.user_id == uid,
                Payment.status.in_(['verified', 'refunded', 'partially_refunded']),
            ).all()
            retained_count = 0
            for p in statutory_payments:
                if not RetainedAccountingRecord.query.filter_by(payment_uid=p.payment_uid).first():
                    db.session.add(RetainedAccountingRecord(
                        payment_uid=p.payment_uid,
                        anonymized_account_ref=anon_ref,
                        plan_id=p.plan_id,
                        amount_cents=p.amount_cents,
                        discount_cents=p.discount_cents or 0,
                        refunded_amount_cents=p.refunded_amount_cents or 0,
                        currency=p.currency,
                        status=p.status,
                        provider=p.provider,
                        provider_payment_id=p.provider_payment_id,
                        invoice_number=p.invoice_number,
                        original_payment_at=p.created_at,
                    ))
                    retained_count += 1

            # Record deletion tombstone so backup restorations can reapply deletion rules
            email_hash = hashlib.sha256(user_email.encode('utf-8')).hexdigest()
            if not DeletedAccountTombstone.query.filter_by(public_id=pub_id).first():
                db.session.add(DeletedAccountTombstone(public_id=pub_id, email_hash=email_hash))

            EmailOTPChallenge.query.filter_by(email=user_email).delete()
            MFARecoveryCode.query.filter_by(user_id=uid).delete()
            OTPChallenge.query.filter_by(user_id=uid).delete()
            UserSession.query.filter_by(user_id=uid).delete()
            PasswordResetToken.query.filter_by(user_id=uid).delete()
            AIBudgetPlan.query.filter_by(user_id=uid).delete()
            Budget.query.filter_by(user_id=uid).delete()
            SyncedTransaction.query.filter_by(user_id=uid).delete()
            SyncLog.query.filter_by(user_id=uid).delete()
            Transaction.query.filter_by(user_id=uid).delete()
            FinancialAccount.query.filter_by(user_id=uid).delete()
            FinancialConsent.query.filter_by(user_id=uid).delete()
            Payment.query.filter_by(user_id=uid).delete()
            UserSubscription.query.filter_by(user_id=uid).delete()
            AdminPreference.query.filter_by(owner_user_id=uid).delete()
            PromoRedemption.query.filter_by(user_id=uid).update({'user_id': None})
            SupportAccessGrant.query.filter_by(target_user_id=uid).update({'target_user_id': None})
            SupportAccessGrant.query.filter_by(owner_user_id=uid).update({'owner_user_id': None})
            AnalyticsEvent.query.filter_by(user_id=uid).update({'user_id': None})
            # Anonymize audit trail instead of destroying immutable security history
            AuditLog.query.filter_by(user_id=uid).update({'user_id': None, 'actor_email': None})
            db.session.delete(user)
            db.session.commit()
            log_audit('ACCOUNT_DELETED', resource_type='user', resource_id=pub_id,
                      details={'retained_anonymized_accounting_records': retained_count})
            session.clear()
            return {
                'success': True,
                'retained_accounting_records': retained_count,
                'message': (
                    'Your account and personal financial data have been deleted. '
                    'Anonymized statutory payment records (if any) are retained as legally required; '
                    'rolling encrypted backups expire automatically per our retention schedule.'
                ),
            }
        except Exception:
            db.session.rollback()
            return {'success': False, 'error': 'Unable to delete account right now. Please try again.'}

    @staticmethod
    def is_email_otp_required() -> bool:
        mode = str(current_app.config.get('EMAIL_OTP_MODE', 'auto') if has_app_context() else 'auto').strip().lower()
        if mode == 'off':
            return False
        if mode == 'required':
            return True
        return is_email_delivery_configured()

    @staticmethod
    def _otp_digest(email: str, purpose: str, code: str, salt: str = '') -> str:
        secret = str(current_app.config.get('SECRET_KEY') if has_app_context() else 'rupees-otp-secret')
        if salt:
            msg = f"{code}{salt}".encode('utf-8')
        else:
            msg = f"{email}:{purpose}:{code}".encode('utf-8')
        return hmac.new(secret.encode('utf-8'), msg, hashlib.sha256).hexdigest()

    def _resolve_login_email(self, identifier: str) -> tuple[str | None, User | None]:
        ident = (identifier or '').strip()
        if not ident:
            return None, None
        user = User.query.filter(
            (func.lower(User.username) == ident.lower()) | (func.lower(User.email) == ident.lower())
        ).first()
        if user:
            return user.email.lower(), user
        if EMAIL_PATTERN.match(ident.lower()):
            return ident.lower(), None
        return None, None

    def send_email_otp(self, identifier: str, purpose: str = 'login', allow_inactive_user: bool = False) -> tuple[dict, int]:
        purpose = (purpose or 'login').strip().lower()
        if purpose not in ('register', 'login', 'recovery', 'email_change'):
            return {'success': False, 'error': 'Invalid OTP verification purpose.'}, 400

        if not is_email_delivery_configured():
            return {
                'success': False,
                'code': 'EMAIL_DELIVERY_NOT_CONFIGURED',
                'error': 'Email delivery is not configured on the server yet. Set SENDGRID_API_KEY, RESEND_API_KEY, or SMTP credentials to send verification codes.',
                'missing_env': ['SMTP_HOST', 'SMTP_USER', 'SMTP_PASSWORD', 'RESEND_API_KEY'],
            }, 503

        identifier = (identifier or '').strip()
        if purpose == 'register':
            email = identifier.lower()
            if not EMAIL_PATTERN.match(email):
                return {'success': False, 'error': 'Enter a valid email address first.'}, 400
            existing = User.query.filter(func.lower(User.email) == email).first()
            if existing and (existing.is_active or not allow_inactive_user):
                return {'success': False, 'error': 'An account with this email already exists. Try signing in instead.'}, 400
        elif purpose == 'email_change':
            email = identifier.lower()
            if not EMAIL_PATTERN.match(email):
                return {'success': False, 'error': 'Enter a valid new email address.'}, 400
        else:
            email, user = self._resolve_login_email(identifier)
            if not email:
                return {'success': False, 'error': 'Enter your registered email address or username.'}, 400
            if not user:
                return {
                    'success': True,
                    'message': 'If an account matches this identifier, a 6-digit verification code has been dispatched.',
                    'expires_in_seconds': 600,
                }, 200

        now = datetime.now(timezone.utc)
        latest = (
            EmailOTPChallenge.query.filter_by(email=email, purpose=purpose, consumed_at=None)
            .order_by(EmailOTPChallenge.created_at.desc())
            .first()
        )
        if latest and latest.created_at:
            created_dt = latest.created_at if latest.created_at.tzinfo else latest.created_at.replace(tzinfo=timezone.utc)
            elapsed = (now - created_dt).total_seconds()
            if elapsed < 60:
                wait_sec = max(1, int(60 - elapsed))
                return {
                    'success': False,
                    'code': 'OTP_COOLDOWN',
                    'retry_after': wait_sec,
                    'error': f'Please wait {wait_sec}s before requesting another OTP code.',
                }, 429

        EmailOTPChallenge.query.filter_by(email=email, purpose=purpose, consumed_at=None).update({'consumed_at': now})

        code = f"{secrets.randbelow(900000) + 100000}"
        otp_salt = secrets.token_hex(16)
        challenge = EmailOTPChallenge(
            challenge_uid=f"otp_{secrets.token_hex(10)}",
            email=email,
            purpose=purpose,
            otp_hash=self._otp_digest(email, purpose, code, salt=otp_salt),
            otp_salt=otp_salt,
            expires_at=now + timedelta(minutes=10),
        )
        db.session.add(challenge)
        db.session.commit()

        sent, err = send_otp_email(email, code, purpose)
        if not sent:
            challenge.consumed_at = now
            db.session.commit()
            return {'success': False, 'error': err or 'Failed to send verification code.'}, 502

        log_audit('EMAIL_OTP_SENT', actor_email=email, resource_type='auth', details={'purpose': purpose})
        return {
            'success': True,
            'message': f'A 6-digit verification code has been sent to {email}.',
            'expires_in_seconds': 600,
        }, 200

    def verify_email_otp(self, identifier: str, otp_code: str, purpose: str = 'login') -> tuple[bool, str, User | None]:
        purpose = (purpose or 'login').strip().lower()
        otp_code = (otp_code or '').strip()
        if not otp_code or not otp_code.isdigit() or len(otp_code) != 6:
            return False, 'Enter the 6-digit verification code sent to your email.', None

        if purpose in ('register', 'email_change'):
            email = (identifier or '').strip().lower()
            user = User.query.filter(func.lower(User.email) == email).first()
            if not EMAIL_PATTERN.match(email):
                return False, 'Valid email address is required.', None
        else:
            email, user = self._resolve_login_email(identifier)
            if not email or not user:
                return False, 'Invalid email verification code or account.', None

        challenge = (
            EmailOTPChallenge.query.filter_by(email=email, purpose=purpose, consumed_at=None)
            .order_by(EmailOTPChallenge.created_at.desc())
            .first()
        )
        if not challenge:
            return False, 'No active verification code found. Request a new code and retry.', None

        now = datetime.now(timezone.utc)
        exp = challenge.expires_at if challenge.expires_at.tzinfo else challenge.expires_at.replace(tzinfo=timezone.utc)
        if exp < now:
            challenge.consumed_at = now
            db.session.commit()
            return False, 'Verification code has expired. Request a new code.', None

        if challenge.attempts >= challenge.max_attempts:
            challenge.consumed_at = now
            db.session.commit()
            return False, 'Too many failed code attempts. Request a new code.', None

        expected_hash = self._otp_digest(email, purpose, otp_code, salt=(challenge.otp_salt or ''))
        if not hmac.compare_digest(challenge.otp_hash, expected_hash):
            challenge.attempts += 1
            if challenge.attempts >= challenge.max_attempts:
                challenge.consumed_at = now
            db.session.commit()
            log_audit('OTP_FAILED', user_id=(user.id if user else None), actor_email=email,
                      resource_type='auth', details={'purpose': purpose})
            return False, 'Incorrect email verification code.', None

        challenge.consumed_at = now
        if user and not user.email_verified:
            user.email_verified = True
        db.session.commit()
        return True, '', user

    def login_with_email_otp(self, identifier: str, otp_code: str) -> dict:
        ok, err, user = self.verify_email_otp(identifier, otp_code, purpose='login')
        if not ok or not user:
            return {'success': False, 'error': err or 'Email OTP verification failed.'}

        now = datetime.now(timezone.utc)
        if user.locked_until:
            lu = user.locked_until if user.locked_until.tzinfo else user.locked_until.replace(tzinfo=timezone.utc)
            if lu > now:
                wait_mins = max(1, int((lu - now).total_seconds() // 60) + 1)
                return {
                    'success': False,
                    'code': 'ACCOUNT_LOCKED',
                    'error': f'Account temporarily locked due to failed attempts. Try again in {wait_mins} min.',
                }
        if not user.is_active:
            if user.email_verified:
                return {'success': False, 'code': 'ACCOUNT_SUSPENDED', 'error': 'This account has been suspended.'}
            return {'success': False, 'code': 'PENDING_VERIFICATION', 'error': 'Verify your email with the 6-digit OTP code before signing in.'}

        admin_emails = get_configured_admin_emails()
        if user.email.lower() in admin_emails:
            admin_role = Role.query.filter_by(name='admin').first()
            if admin_role and user.role_id != admin_role.id:
                user.role_id = admin_role.id

        user.email_verified = True
        user.last_login = now
        user.last_reauth_at = now
        db.session.commit()

        tokens = self._create_session_tokens(user, remember_me=False, mfa_verified=(not bool(user.mfa_enabled)))
        log_audit('EMAIL_OTP_LOGIN', user_id=user.id, actor_email=user.email, resource_type='auth')
        ent = EntitlementService.resolve_user_entitlements(user)
        return {
            'success': True,
            'username': user.username,
            'mfa_required': bool(user.mfa_enabled),
            'redirect_url': '/dashboard' if ent['plan_selection_completed'] else '/pricing',
            'entitlements': ent,
            '_tokens': tokens,
        }

    # =========================================================================
    # Zero-Trust 2FA Login, Universal Resend, Recovery & Contact Change (OTPChallenge)
    # =========================================================================

    def start_password_2fa_login(self, identifier: str, password: str, channel: str = 'email', remember_me: bool = False) -> tuple[dict, int]:
        identifier = (identifier or '').strip()
        password = password or ''
        if not identifier or not password:
            return {'success': False, 'error': 'Identifier and password are required.'}, 400

        if channel == 'sms':
            norm_phone = normalize_e164_phone(identifier)
            user = User.query.filter(User.phone_number == norm_phone).first() if norm_phone else None
        else:
            user = User.query.filter(
                (func.lower(User.username) == identifier.lower()) | (func.lower(User.email) == identifier.lower())
            ).first()

        now = datetime.now(timezone.utc)
        if not user:
            dummy_password_verify(password)
            return {'success': False, 'error': 'Invalid credentials.'}, 401

        if user.locked_until:
            lu = user.locked_until if user.locked_until.tzinfo else user.locked_until.replace(tzinfo=timezone.utc)
            if lu > now:
                wait_mins = max(1, int((lu - now).total_seconds() // 60) + 1)
                return {'success': False, 'code': 'ACCOUNT_LOCKED', 'error': f'Account locked. Try again in {wait_mins} min.'}, 423

        if not user.is_active:
            if user.email_verified:
                return {'success': False, 'code': 'ACCOUNT_SUSPENDED', 'error': 'This account has been suspended.'}, 403
            return {'success': False, 'code': 'PENDING_VERIFICATION', 'error': 'Complete email verification before signing in.'}, 403

        if not verify_password(user.password_hash, password):
            user.failed_login_attempts = int(user.failed_login_attempts or 0) + 1
            if user.failed_login_attempts >= 5:
                user.locked_until = now + timedelta(minutes=15)
            db.session.commit()
            return {'success': False, 'error': 'Invalid credentials.'}, 401

        user.failed_login_attempts = 0
        user.locked_until = None
        if needs_password_rehash(user.password_hash):
            user.password_hash = hash_password(password)
        db.session.commit()

        purpose = 'login_phone' if channel == 'sms' else 'login_email'
        target = user.phone_number if channel == 'sms' else user.email
        if not target:
            return {'success': False, 'error': 'Selected verification channel is not configured for this account.'}, 400

        try:
            ch = issue_otp_challenge(
                user_id=user.id,
                purpose=purpose,
                channel=channel,
                target_value=target,
                enforce_cooldown=False,
                metadata={'remember_me': bool(remember_me)},
            )
        except OTPError as exc:
            return {'success': False, 'code': exc.code, 'error': exc.message, **exc.extra}, exc.status_code

        return {'success': True, 'status': 'login_otp_required', **ch}, 200

    def verify_login_2fa_challenge(self, challenge_id: str, flow_token: str, otp: str) -> tuple[dict, int]:
        claims = None
        try:
            claims = decode_flow_token(flow_token)
        except OTPError as exc:
            return {'success': False, 'code': exc.code, 'error': exc.message}, exc.status_code

        purpose = claims.get('purpose')
        if purpose not in ('login_email', 'login_phone'):
            return {'success': False, 'code': 'FLOW_TOKEN_INVALID', 'error': 'Invalid login verification flow.'}, 400

        try:
            ch = verify_otp_challenge(
                db.session,
                challenge_id=challenge_id,
                flow_token=flow_token,
                purpose=purpose,
                otp=otp,
            )
        except OTPError as exc:
            return {'success': False, 'code': exc.code, 'error': exc.message, **exc.extra}, exc.status_code

        user = db.session.get(User, ch.user_id)
        if not user or not user.is_active:
            return {'success': False, 'code': 'UNAUTHORIZED', 'error': 'Account is inactive.'}, 403

        meta = json.loads(ch.metadata_json or '{}')
        remember_me = bool(meta.get('remember_me', False))
        now = datetime.now(timezone.utc)
        user.last_login = now
        user.last_reauth_at = now
        db.session.commit()

        tokens = self._create_session_tokens(user, remember_me=remember_me, mfa_verified=(not bool(user.mfa_enabled)))
        ent = EntitlementService.resolve_user_entitlements(user)
        return {
            'success': True,
            'username': user.username,
            'user_id': user.public_id,
            'mfa_required': bool(user.mfa_enabled),
            'redirect_url': '/dashboard' if ent['plan_selection_completed'] else '/pricing',
            'entitlements': ent,
            '_tokens': tokens,
        }, 200

    def resend_flow_otp(self, flow_token: str) -> tuple[dict, int]:
        try:
            claims = decode_flow_token(flow_token)
        except OTPError as exc:
            return {'success': False, 'code': exc.code, 'error': exc.message}, exc.status_code

        purpose = str(claims.get('purpose') or '')
        sub = str(claims.get('sub') or '')
        if sub.startswith('dummy:'):
            # Anti-enumeration: return cooldown or synthetic resend cleanly
            return {
                'success': False,
                'code': 'OTP_COOLDOWN',
                'retry_after': 60,
                'error': 'Please wait 60s before requesting another verification code.',
            }, 429

        last = (
            OTPChallenge.query.filter_by(purpose=purpose)
            .filter(OTPChallenge.user_id == int(sub) if sub.isdigit() else OTPChallenge.target_value == sub)
            .order_by(OTPChallenge.created_at.desc())
            .first()
        )
        if not last:
            return {'success': False, 'code': 'OTP_INVALID', 'error': 'No active verification session found.'}, 400

        try:
            ch = issue_otp_challenge(
                user_id=last.user_id,
                purpose=purpose,
                channel=last.channel,
                target_value=last.target_value,
                enforce_cooldown=True,
                metadata=json.loads(last.metadata_json or '{}'),
            )
        except OTPError as exc:
            return {'success': False, 'code': exc.code, 'error': exc.message, **exc.extra}, exc.status_code

        return {'success': True, **ch}, 200

    def request_recovery_challenge(self, target: str) -> tuple[dict, int]:
        raw = (target or '').strip()
        is_phone = raw.startswith('+')
        generic_msg = 'If an account matches this contact, a 6-digit recovery code has been sent.'

        if is_phone:
            norm = normalize_e164_phone(raw)
            if not E164_PHONE_PATTERN.match(norm):
                return {'success': False, 'error': 'Enter a valid email or E.164 phone number.'}, 400
            user = User.query.filter_by(phone_number=norm).first()
            channel, target_val = 'sms', norm
        else:
            norm = raw.lower()
            if not EMAIL_PATTERN.match(norm):
                return {'success': False, 'error': 'Enter a valid email or E.164 phone number.'}, 400
            user = User.query.filter(func.lower(User.email) == norm).first()
            channel, target_val = 'email', norm

        if not user or (user.email_verified and not user.is_active):
            dummy = create_dummy_otp_challenge(purpose='recovery', channel=channel, target_value=target_val)
            return {'success': True, 'message': generic_msg, **dummy}, 200

        try:
            ch = issue_otp_challenge(
                user_id=user.id,
                purpose='recovery',
                channel=channel,
                target_value=target_val,
                enforce_cooldown=True,
            )
        except OTPError as exc:
            return {'success': False, 'code': exc.code, 'error': exc.message, **exc.extra}, exc.status_code

        return {'success': True, 'message': generic_msg, **ch}, 200

    def confirm_recovery_challenge(self, challenge_id: str, flow_token: str, otp: str, new_password: str) -> tuple[dict, int]:
        try:
            ch = verify_otp_challenge(
                db.session,
                challenge_id=challenge_id,
                flow_token=flow_token,
                purpose='recovery',
                otp=otp,
            )
        except OTPError as exc:
            return {'success': False, 'code': exc.code, 'error': exc.message, **exc.extra}, exc.status_code

        user = db.session.get(User, ch.user_id)
        if not user or (user.email_verified and not user.is_active):
            return {'success': False, 'error': 'Account recovery is not available.'}, 403

        ok_pw, pw_err = validate_password_strength(new_password, username=user.username, email=user.email)
        if not ok_pw:
            return {'success': False, 'error': pw_err}, 400

        user.password_hash = hash_password(new_password)
        user.needs_password_setup = False
        user.failed_login_attempts = 0
        user.locked_until = None
        self._revoke_all_user_sessions(user)
        session.clear()
        log_audit('PASSWORD_RESET_VIA_OTP', user_id=user.id, actor_email=user.email, resource_type='auth')
        return {'success': True, 'message': 'Password updated and all sessions signed out.'}, 200

    def request_contact_change_challenge(self, user: User, channel: str, new_target: str) -> tuple[dict, int]:
        if channel == 'sms':
            norm = normalize_e164_phone(new_target)
            if not E164_PHONE_PATTERN.match(norm):
                return {'success': False, 'error': 'Enter a valid E.164 phone number (e.g. +919876543210).'}, 400
            if norm == (user.phone_number or ''):
                return {'success': False, 'error': 'New phone number must differ from your current phone.'}, 400
            if User.query.filter(User.phone_number == norm, User.id != user.id).first():
                return {'success': False, 'error': 'Unable to use this phone number.'}, 409
            purpose = 'change_phone'
        else:
            norm = (new_target or '').strip().lower()
            if not EMAIL_PATTERN.match(norm):
                return {'success': False, 'error': 'Enter a valid new email address.'}, 400
            if norm == (user.email or '').strip().lower():
                return {'success': False, 'error': 'New email must differ from your current email.'}, 400
            if User.query.filter(func.lower(User.email) == norm, User.id != user.id).first():
                return {'success': False, 'error': 'Unable to use this email address.'}, 409
            purpose = 'change_email'

        try:
            ch = issue_otp_challenge(
                user_id=user.id,
                purpose=purpose,
                channel=channel,
                target_value=norm,
                enforce_cooldown=True,
                metadata={'new_target': norm},
            )
        except OTPError as exc:
            return {'success': False, 'code': exc.code, 'error': exc.message, **exc.extra}, exc.status_code

        return {'success': True, **ch}, 200

    def verify_contact_change_challenge(self, user: User, channel: str, challenge_id: str, flow_token: str, otp: str) -> tuple[dict, int]:
        purpose = 'change_phone' if channel == 'sms' else 'change_email'
        try:
            ch = verify_otp_challenge(
                db.session,
                challenge_id=challenge_id,
                flow_token=flow_token,
                purpose=purpose,
                otp=otp,
            )
        except OTPError as exc:
            return {'success': False, 'code': exc.code, 'error': exc.message, **exc.extra}, exc.status_code

        if ch.user_id != user.id:
            return {'success': False, 'error': 'Challenge ownership mismatch.'}, 403

        if channel == 'sms':
            if User.query.filter(User.phone_number == ch.target_value, User.id != user.id).first():
                return {'success': False, 'error': 'Phone number is already linked to another account.'}, 409
            user.phone_number = ch.target_value
            user.phone_verified = True
            audit_action = 'PHONE_CHANGED'
        else:
            if User.query.filter(func.lower(User.email) == ch.target_value.lower(), User.id != user.id).first():
                return {'success': False, 'error': 'Email address is already linked to another account.'}, 409
            user.email = ch.target_value
            user.email_verified = True
            audit_action = 'EMAIL_CHANGED'

        db.session.commit()
        log_audit(audit_action, user_id=user.id, actor_email=user.email, resource_type='user', resource_id=user.public_id)
        return {'success': True, 'user': self.get_current_user()}, 200
