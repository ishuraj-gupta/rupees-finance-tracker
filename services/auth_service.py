"""Authentication, password recovery, onboarding, and profile service"""
import hashlib
import re
import secrets
from datetime import datetime, timedelta, timezone
from flask import current_app, has_app_context, session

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
    FinancialAccount,
    PasswordResetToken,
    Payment,
    Role,
    Transaction,
    User,
    UserSubscription,
)
from services.entitlement_service import EntitlementService, get_configured_admin_emails

USERNAME_PATTERN = re.compile(r'^[A-Za-z0-9_.-]{2,32}$')
EMAIL_PATTERN = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')


class AuthService:
    """Database-backed authentication service."""

    def register(self, username: str, email: str, password: str) -> dict:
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

        if User.query.filter_by(username=username).first():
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
            (User.username == identifier) | (User.email == identifier.lower())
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

        payload = {'success': True, 'message': generic_msg, 'email_delivery_configured': False}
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
        """Permanently delete a user account and associated financial records (Google Play compliant)."""
        if EntitlementService.is_admin_user(user):
            return {'success': False, 'error': 'Primary administrator account cannot be self-deleted.'}
        if not verify_password(user.password_hash, password or ''):
            return {'success': False, 'error': 'Incorrect password confirmation.'}

        uid = user.id
        pub_id = user.public_id
        try:
            PasswordResetToken.query.filter_by(user_id=uid).delete()
            AIBudgetPlan.query.filter_by(user_id=uid).delete()
            Budget.query.filter_by(user_id=uid).delete()
            Transaction.query.filter_by(user_id=uid).delete()
            FinancialAccount.query.filter_by(user_id=uid).delete()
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
