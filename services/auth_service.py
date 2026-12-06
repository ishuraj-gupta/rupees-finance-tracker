"""Authentication, Email OTP, Google OAuth, password recovery, onboarding, and profile service"""
import hashlib
import hmac
import re
import secrets
from datetime import datetime, timedelta, timezone
from flask import current_app, has_app_context, session
from sqlalchemy import func

from core.audit import log_audit
from core.security import (
    get_or_create_csrf_token,
    hash_password,
    needs_password_rehash,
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
    PasswordResetToken,
    Payment,
    Role,
    SyncLog,
    SyncedTransaction,
    Transaction,
    User,
    UserSubscription,
)
from services.email_service import (
    is_email_delivery_configured,
    send_otp_email,
    send_password_reset_email,
)
from services.entitlement_service import EntitlementService, get_configured_admin_emails

USERNAME_PATTERN = re.compile(r'^[A-Za-z0-9_.-]{2,32}$')
EMAIL_PATTERN = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')


class AuthService:
    """Database-backed authentication service."""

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
        if len(password) < 6:
            return {'success': False, 'error': 'Password must be at least 6 characters'}

        if User.query.filter(func.lower(User.username) == username.lower()).first():
            return {'success': False, 'error': 'Username already exists'}
        if User.query.filter_by(email=email).first():
            return {'success': False, 'error': 'Email already registered'}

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
            role_id=role.id,
            plan_selection_completed=is_admin,
            onboarding_completed=False,
        )
        db.session.add(user)
        db.session.commit()

        log_audit('USER_REGISTERED', user_id=user.id, actor_email=user.email,
                  resource_type='user', resource_id=user.public_id,
                  details={'role': role_name})

        session['username'] = user.username
        session['user_id'] = user.public_id
        session['db_user_id'] = user.id
        session.permanent = True
        get_or_create_csrf_token()

        return {
            'success': True,
            'authenticated': True,
            'user_id': user.public_id,
            'username': user.username,
            'plan_selection_completed': is_admin,
            'redirect_url': '/dashboard' if is_admin else '/pricing',
        }

    def login(self, identifier: str, password: str) -> dict:
        identifier = (identifier or '').strip()
        password = password or ''
        if not identifier or not password:
            return {'success': False, 'error': 'Username and password are required'}

        user = User.query.filter(
            (func.lower(User.username) == identifier.lower()) | (User.email == identifier.lower())
        ).first()

        if not user or not verify_password(user.password_hash, password):
            log_audit('LOGIN_FAILED', actor_email=identifier, resource_type='auth', details={'reason': 'invalid_credentials'})
            return {'success': False, 'error': 'Invalid username or password'}

        # Upgrade legacy SHA-256 hashes transparently to bcrypt
        if needs_password_rehash(user.password_hash):
            user.password_hash = hash_password(password)

        # Sync backend admin role if matching configured admin identity
        admin_emails = get_configured_admin_emails()
        if user.email.lower() in admin_emails:
            admin_role = Role.query.filter_by(name='admin').first()
            if admin_role and user.role_id != admin_role.id:
                user.role_id = admin_role.id

        user.last_login = datetime.now(timezone.utc)
        db.session.commit()

        session['username'] = user.username
        session['user_id'] = user.public_id
        session['db_user_id'] = user.id
        session.permanent = True
        get_or_create_csrf_token()

        log_audit('LOGIN_SUCCESS', user_id=user.id, actor_email=user.email, resource_type='auth')

        ent = EntitlementService.resolve_user_entitlements(user)
        redirect_url = '/dashboard' if ent['plan_selection_completed'] else '/pricing'
        return {
            'success': True,
            'username': user.username,
            'user_id': user.public_id,
            'email': user.email,
            'plan_selection_completed': ent['plan_selection_completed'],
            'onboarding_completed': bool(user.onboarding_completed),
            'redirect_url': redirect_url,
            'entitlements': ent,
        }

    def login_or_register_google_user(self, google_sub: str, email: str, full_name: str = '') -> dict:
        """Authenticate or register a verified Google OAuth user into the standard session & subscription flow."""
        email = (email or '').strip().lower()
        google_sub = (google_sub or '').strip()
        if not email or not google_sub:
            return {'success': False, 'error': 'Google account email and identity are required.'}

        user = User.query.filter((User.google_sub == google_sub) | (User.email == email)).first()
        admin_emails = get_configured_admin_emails()
        is_admin = email in admin_emails

        if not user:
            base = re.sub(r'[^A-Za-z0-9_.-]', '', (full_name or email.split('@')[0]).replace(' ', '_'))[:22]
            if len(base) < 2:
                base = 'user'
            candidate = base
            while User.query.filter_by(username=candidate).first():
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
                email_verified=True,
                role_id=role.id,
                plan_selection_completed=is_admin,
                onboarding_completed=False,
                last_login=datetime.now(timezone.utc),
            )
            db.session.add(user)
            db.session.commit()
            log_audit('GOOGLE_OAUTH_REGISTERED', user_id=user.id, actor_email=user.email,
                      resource_type='user', resource_id=user.public_id)
        else:
            if not user.google_sub:
                user.google_sub = google_sub
            if not user.email_verified:
                user.email_verified = True
            if is_admin:
                admin_role = Role.query.filter_by(name='admin').first()
                if admin_role and user.role_id != admin_role.id:
                    user.role_id = admin_role.id
            user.last_login = datetime.now(timezone.utc)
            db.session.commit()
            log_audit('GOOGLE_OAUTH_LOGIN', user_id=user.id, actor_email=user.email, resource_type='auth')

        session['username'] = user.username
        session['user_id'] = user.public_id
        session['db_user_id'] = user.id
        session.permanent = True
        get_or_create_csrf_token()

        ent = EntitlementService.resolve_user_entitlements(user)
        redirect_url = '/dashboard' if ent['plan_selection_completed'] else '/pricing'
        return {
            'success': True,
            'username': user.username,
            'redirect_url': redirect_url,
            'entitlements': ent,
        }

    def logout(self) -> dict:
        username = session.get('username')
        db_user_id = session.get('db_user_id')
        if username:
            log_audit('LOGOUT', user_id=db_user_id, actor_email=username, resource_type='auth')
        session.clear()
        return {'success': True}

    def get_current_user_model(self) -> User | None:
        if 'username' not in session:
            return None
        user = User.query.filter_by(username=session['username']).first()
        if not user:
            session.clear()
            return None
        return user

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
            'email_verified': bool(user.email_verified),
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

        user = User.query.filter_by(email=email).first()
        generic_msg = 'If an account matches this email, password reset instructions have been generated.'
        if not user:
            return {'success': True, 'message': generic_msg}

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

        delivered = False
        if is_email_delivery_configured():
            delivered, _ = send_password_reset_email(user.email, raw_token)

        payload = {'success': True, 'message': generic_msg, 'email_delivery_configured': bool(delivered)}
        if has_app_context() and current_app.config.get('TESTING'):
            payload['reset_token'] = raw_token
        return payload

    def reset_password(self, token: str, new_password: str) -> dict:
        token = (token or '').strip()
        new_password = new_password or ''
        if not token:
            return {'success': False, 'error': 'Reset token is required'}
        if len(new_password) < 6:
            return {'success': False, 'error': 'Password must be at least 6 characters'}

        token_hash = hashlib.sha256(token.encode('utf-8')).hexdigest()
        record = PasswordResetToken.query.filter_by(token_hash=token_hash).first()
        now = datetime.now(timezone.utc)

        if not record or record.used_at is not None:
            return {'success': False, 'error': 'Invalid or already used reset token'}

        exp = record.expires_at
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        if exp < now:
            return {'success': False, 'error': 'Reset token has expired'}

        user = db.session.get(User, record.user_id)
        if not user:
            return {'success': False, 'error': 'User not found'}

        user.password_hash = hash_password(new_password)
        record.used_at = now
        db.session.commit()

        log_audit('PASSWORD_RESET_COMPLETED', user_id=user.id, actor_email=user.email, resource_type='auth')
        return {'success': True, 'message': 'Password updated. You may now sign in.'}

    def update_profile(self, user: User, data: dict) -> dict:
        # Never allow role updates via profile endpoint
        if 'role' in data or 'role_id' in data or 'is_admin' in data:
            log_audit('ROLE_ESCALATION_BLOCKED', user_id=user.id, actor_email=user.email, resource_type='user')
            return {'success': False, 'error': 'Role cannot be modified by user'}

        if 'email' in data and data['email']:
            new_email = str(data['email']).strip().lower()
            if not EMAIL_PATTERN.match(new_email):
                return {'success': False, 'error': 'Invalid email format'}
            existing = User.query.filter(User.email == new_email, User.id != user.id).first()
            if existing:
                return {'success': False, 'error': 'Email already in use'}
            user.email = new_email

        if 'default_monthly_income' in data and data['default_monthly_income'] not in (None, ''):
            try:
                inc = float(data['default_monthly_income'])
                if inc >= 0:
                    user.default_monthly_income = round(inc, 2)
            except (TypeError, ValueError):
                return {'success': False, 'error': 'Invalid monthly income'}

        if 'financial_goal' in data:
            user.financial_goal = str(data['financial_goal'] or '').strip()[:255]

        if 'onboarding_completed' in data:
            user.onboarding_completed = bool(data['onboarding_completed'])

        db.session.commit()
        return {'success': True, 'user': self.get_current_user()}

    def change_password(self, user: User, current_password: str, new_password: str) -> dict:
        if not verify_password(user.password_hash, current_password or ''):
            return {'success': False, 'error': 'Current password is incorrect'}
        if len(new_password or '') < 6:
            return {'success': False, 'error': 'New password must be at least 6 characters'}
        user.password_hash = hash_password(new_password)
        db.session.commit()
        log_audit('PASSWORD_CHANGED', user_id=user.id, actor_email=user.email, resource_type='auth')
        return {'success': True, 'message': 'Password updated successfully'}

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
            EmailOTPChallenge.query.filter_by(email=user_email).delete()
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
            AuditLog.query.filter_by(user_id=uid).delete()
            db.session.delete(user)
            db.session.commit()
            log_audit('ACCOUNT_DELETED', resource_type='user', resource_id=pub_id)
            session.clear()
            return {'success': True, 'message': 'Your account and associated personal financial data have been permanently deleted.'}
        except Exception as e:
            db.session.rollback()
            return {'success': False, 'error': f'Unable to delete account: {str(e)}'}

    @staticmethod
    def is_email_otp_required() -> bool:
        mode = str(current_app.config.get('EMAIL_OTP_MODE', 'auto') if has_app_context() else 'auto').strip().lower()
        if mode == 'off':
            return False
        if mode == 'required':
            return True
        return is_email_delivery_configured()

    @staticmethod
    def _otp_digest(email: str, purpose: str, code: str) -> str:
        secret = str(current_app.config.get('SECRET_KEY') if has_app_context() else 'rupees-otp-secret')
        msg = f"{email}:{purpose}:{code}".encode('utf-8')
        return hmac.new(secret.encode('utf-8'), msg, hashlib.sha256).hexdigest()

    def _resolve_login_email(self, identifier: str) -> tuple[str | None, User | None]:
        ident = (identifier or '').strip()
        if not ident:
            return None, None
        user = User.query.filter(
            (func.lower(User.username) == ident.lower()) | (User.email == ident.lower())
        ).first()
        if user:
            return user.email.lower(), user
        if EMAIL_PATTERN.match(ident.lower()):
            return ident.lower(), None
        return None, None

    def send_email_otp(self, identifier: str, purpose: str = 'login') -> tuple[dict, int]:
        purpose = (purpose or 'login').strip().lower()
        if purpose not in ('register', 'login'):
            return {'success': False, 'error': 'Invalid OTP verification purpose.'}, 400

        if not is_email_delivery_configured():
            return {
                'success': False,
                'code': 'EMAIL_DELIVERY_NOT_CONFIGURED',
                'error': 'Email delivery is not configured on the server yet. Set SMTP_HOST, SMTP_USER, and SMTP_PASSWORD (or RESEND_API_KEY) to send verification codes.',
                'missing_env': ['SMTP_HOST', 'SMTP_USER', 'SMTP_PASSWORD', 'RESEND_API_KEY'],
            }, 503

        identifier = (identifier or '').strip()
        if purpose == 'register':
            email = identifier.lower()
            if not EMAIL_PATTERN.match(email):
                return {'success': False, 'error': 'Enter a valid email address first.'}, 400
            if User.query.filter_by(email=email).first():
                return {'success': False, 'error': 'An account with this email already exists. Try signing in instead.'}, 400
        else:
            email, user = self._resolve_login_email(identifier)
            if not email:
                return {'success': False, 'error': 'Enter your registered email address or username.'}, 400
            if not user:
                # Prevent account enumeration while not pretending email was delivered to nonexistent users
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
            created_dt = latest.created_at
            if created_dt.tzinfo is None:
                created_dt = created_dt.replace(tzinfo=timezone.utc)
            elapsed = (now - created_dt).total_seconds()
            if elapsed < 45:
                wait_sec = max(1, int(45 - elapsed))
                return {
                    'success': False,
                    'code': 'OTP_COOLDOWN',
                    'retry_after': wait_sec,
                    'error': f'Please wait {wait_sec}s before requesting another OTP code.',
                }, 429

        EmailOTPChallenge.query.filter_by(email=email, purpose=purpose, consumed_at=None).update({'consumed_at': now})

        code = f"{secrets.randbelow(900000) + 100000}"
        challenge = EmailOTPChallenge(
            challenge_uid=f"otp_{secrets.token_hex(10)}",
            email=email,
            purpose=purpose,
            otp_hash=self._otp_digest(email, purpose, code),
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

        if purpose == 'register':
            email = (identifier or '').strip().lower()
            user = None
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
        exp = challenge.expires_at
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        if exp < now:
            challenge.consumed_at = now
            db.session.commit()
            return False, 'Verification code has expired. Request a new code.', None

        if challenge.attempts >= challenge.max_attempts:
            challenge.consumed_at = now
            db.session.commit()
            return False, 'Too many failed code attempts. Request a new code.', None

        expected_hash = self._otp_digest(email, purpose, otp_code)
        if not hmac.compare_digest(challenge.otp_hash, expected_hash):
            challenge.attempts += 1
            if challenge.attempts >= challenge.max_attempts:
                challenge.consumed_at = now
            db.session.commit()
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

        admin_emails = get_configured_admin_emails()
        if user.email.lower() in admin_emails:
            admin_role = Role.query.filter_by(name='admin').first()
            if admin_role and user.role_id != admin_role.id:
                user.role_id = admin_role.id

        user.email_verified = True
        user.last_login = datetime.now(timezone.utc)
        db.session.commit()

        session['username'] = user.username
        session['user_id'] = user.public_id
        session['db_user_id'] = user.id
        session.permanent = True
        get_or_create_csrf_token()

        log_audit('EMAIL_OTP_LOGIN', user_id=user.id, actor_email=user.email, resource_type='auth')
        ent = EntitlementService.resolve_user_entitlements(user)
        return {
            'success': True,
            'username': user.username,
            'redirect_url': '/dashboard' if ent['plan_selection_completed'] else '/pricing',
            'entitlements': ent,
        }
