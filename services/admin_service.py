"""Owner-only Admin Control Center analytics, user management, campaigns, security & privacy-safe support access."""
import html
import json
import secrets
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from urllib.parse import urlparse

from flask import current_app
from sqlalchemy import func

from core.audit import log_audit
from core.finance_tracker import round_money, to_decimal
from db.database import db
from db.models import (
    AnalyticsEvent,
    AnnouncementCampaign,
    AuditLog,
    FinancialAccount,
    Payment,
    PlanPriceHistory,
    PromoCode,
    PromoRedemption,
    SubscriptionPlan,
    SupportAccessGrant,
    User,
    UserSession,
    UserSubscription,
)
from services.entitlement_service import EntitlementService
from services.payment_service import PaymentService

APP_START_TS = time.time()
MAX_SUPPORT_ACCESS_MINUTES = 30


def _utc(dt):
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def sanitize_campaign_url(url: str | None) -> str | None:
    raw = (url or '').strip()
    if not raw:
        return None
    if raw.startswith('/') and not raw.startswith('//'):
        return raw[:500]
    parsed = urlparse(raw)
    if parsed.scheme in ('https', 'http') and parsed.netloc:
        return raw[:500]
    raise ValueError('URL must start with https://, http://, or /')


def parse_date_range(range_key: str, start_str: str = '', end_str: str = '') -> tuple[datetime, datetime, str]:
    now = datetime.now(timezone.utc)
    rk = (range_key or '30d').strip().lower()
    if rk == 'today':
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        return start, now, 'today'
    if rk == '7d':
        return now - timedelta(days=7), now, '7d'
    if rk == '90d':
        return now - timedelta(days=90), now, '90d'
    if rk == 'year':
        start = now.replace(month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
        return start, now, 'year'
    if rk == 'custom' and start_str:
        try:
            s = datetime.strptime(start_str[:10], '%Y-%m-%d').replace(tzinfo=timezone.utc)
            e = (
                datetime.strptime(end_str[:10], '%Y-%m-%d').replace(hour=23, minute=59, second=59, tzinfo=timezone.utc)
                if end_str else now
            )
            if s <= e:
                return s, e, 'custom'
        except ValueError:
            pass
    return now - timedelta(days=30), now, '30d'


class AdminService:
    """Real DB-backed owner control center queries and privacy-respecting operations."""

    @staticmethod
    def get_overview(range_key: str = '30d', start_str: str = '', end_str: str = '') -> dict:
        now = datetime.now(timezone.utc)
        start_dt, end_dt, resolved_range = parse_date_range(range_key, start_str, end_str)
        today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        week_start = now - timedelta(days=7)
        month_start = now - timedelta(days=30)

        # User metrics (real DB rows)
        total_users = User.query.count()
        verified_users = User.query.filter_by(email_verified=True).count()
        suspended_users = User.query.filter_by(is_active=False).count()
        never_logged_in = User.query.filter(User.last_login.is_(None)).count()
        new_today = User.query.filter(User.created_at >= today_start).count()
        new_week = User.query.filter(User.created_at >= week_start).count()
        new_month = User.query.filter(User.created_at >= month_start).count()
        dau = User.query.filter(User.last_login >= now - timedelta(days=1)).count()
        wau = User.query.filter(User.last_login >= week_start).count()
        mau = User.query.filter(User.last_login >= month_start).count()
        active_sessions = UserSession.query.filter(UserSession.revoked_at.is_(None), UserSession.expires_at > now).count()

        login_ok = AuditLog.query.filter(AuditLog.action.in_([
            'LOGIN_SUCCESS', 'GOOGLE_OAUTH_LOGIN', 'EMAIL_OTP_LOGIN',
            'GOOGLE_LOGIN_SUCCESS', 'OTP_LOGIN_SUCCESS',
        ]), AuditLog.created_at >= start_dt).count()
        login_fail = AuditLog.query.filter(AuditLog.action.in_([
            'LOGIN_FAILED', 'ACCOUNT_LOCKED', 'MFA_FAILED', 'MFA_CHALLENGE_FAILED',
            'REAUTH_LOCKOUT_SESSION_REVOKED',
        ]), AuditLog.created_at >= start_dt).count()
        account_deletions = AuditLog.query.filter(AuditLog.action == 'ACCOUNT_DELETED', AuditLog.created_at >= start_dt).count()

        # User growth by date inside range
        reg_rows = User.query.filter(User.created_at >= start_dt, User.created_at <= end_dt).all()
        growth_by_day = defaultdict(int)
        for u in reg_rows:
            if u.created_at:
                growth_by_day[u.created_at.strftime('%Y-%m-%d')] += 1
        user_growth_series = [{'date': k, 'count': growth_by_day[k]} for k in sorted(growth_by_day.keys())]

        # Subscription metrics
        active_sub_rows = (
            db.session.query(UserSubscription.plan_id, func.count(func.distinct(UserSubscription.user_id)))
            .filter(UserSubscription.status == 'active')
            .group_by(UserSubscription.plan_id)
            .all()
        )
        active_by_plan = {plan_id: int(cnt) for plan_id, cnt in active_sub_rows}
        pro_count = active_by_plan.get('pro', 0)
        premium_count = active_by_plan.get('premium', 0)
        free_count = max(0, total_users - pro_count - premium_count)
        active_paid = pro_count + premium_count
        expired_subs = UserSubscription.query.filter_by(status='expired').count()
        cancelled_subs = UserSubscription.query.filter_by(status='cancelled').count()
        upcoming_renewals = UserSubscription.query.filter(
            UserSubscription.status == 'active',
            UserSubscription.plan_id != 'free',
            UserSubscription.renewal_date >= now,
            UserSubscription.renewal_date <= now + timedelta(days=7),
        ).count()
        failed_renewals = UserSubscription.query.filter(UserSubscription.payment_status == 'failed').count()
        upgrades = AuditLog.query.filter(AuditLog.action == 'SUBSCRIPTION_ACTIVATED', AuditLog.created_at >= start_dt).count()
        downgrades = AuditLog.query.filter(AuditLog.action.in_(['SUBSCRIPTION_CANCELLED', 'SUBSCRIPTION_FREE_ACTIVATED']), AuditLog.created_at >= start_dt).count()

        # Financial overview (strictly verified/refunded revenue — pending/failed excluded!)
        all_payments = Payment.query.all()
        verified_payments = [p for p in all_payments if p.status in ('verified', 'refunded', 'partially_refunded')]
        succeeded_count = len(verified_payments)
        failed_count = sum(1 for p in all_payments if p.status == 'failed')
        pending_count = sum(1 for p in all_payments if p.status in ('created', 'pending'))
        refunded_count = sum(1 for p in all_payments if p.status in ('refunded', 'partially_refunded') or (p.refunded_amount_cents or 0) > 0)

        gross_cents = defaultdict(int)
        refund_cents = defaultdict(int)
        rev_by_plan = defaultdict(lambda: defaultdict(int))
        rev_by_month = defaultdict(lambda: defaultdict(int))
        paying_user_ids = set()

        for p in verified_payments:
            cur = (p.currency or 'INR').upper()
            amt = int(p.amount_cents or 0) - int(p.discount_cents or 0)
            amt = max(0, amt)
            ref = int(p.refunded_amount_cents or 0)
            gross_cents[cur] += amt
            refund_cents[cur] += ref
            rev_by_plan[p.plan_id][cur] += max(0, amt - ref)
            if p.created_at:
                rev_by_month[p.created_at.strftime('%Y-%m')][cur] += max(0, amt - ref)
            paying_user_ids.add(p.user_id)

        gross_inr = round_money(to_decimal(gross_cents['INR']) / Decimal('100'), 2)
        refund_inr = round_money(to_decimal(refund_cents['INR']) / Decimal('100'), 2)
        net_inr = round_money(max(Decimal('0'), to_decimal(gross_cents['INR'] - refund_cents['INR'])) / Decimal('100'), 2)
        gross_usd = round_money(to_decimal(gross_cents['USD']) / Decimal('100'), 2)
        refund_usd = round_money(to_decimal(refund_cents['USD']) / Decimal('100'), 2)
        net_usd = round_money(max(Decimal('0'), to_decimal(gross_cents['USD'] - refund_cents['USD'])) / Decimal('100'), 2)

        arppu_inr = round_money(to_decimal(net_inr) / Decimal(max(1, len(paying_user_ids))), 2) if paying_user_ids else 0.0
        arppu_usd = round_money(to_decimal(net_usd) / Decimal(max(1, len(paying_user_ids))), 2) if paying_user_ids else 0.0

        gateways = PaymentService.gateway_status()
        ai_configured = bool(current_app.config.get('GEMINI_API_KEY') or current_app.config.get('OPENAI_API_KEY'))
        aa_configured = bool(current_app.config.get('AA_BASE_URL') and current_app.config.get('AA_CLIENT_ID'))

        return {
            'success': True,
            'date_range': {'key': resolved_range, 'start': start_dt.isoformat(), 'end': end_dt.isoformat()},
            # Preserve legacy keys for existing tests
            'metrics': {
                'total_users': total_users,
                'free_users': free_count,
                'pro_subscribers': pro_count,
                'premium_subscribers': premium_count,
                'active_paid_subscriptions': active_paid,
                'expired_subscriptions': expired_subs,
                'verified_payments_count': succeeded_count,
                'revenue_usd': net_usd,
                'revenue_inr': net_inr,
                'connected_financial_accounts': FinancialAccount.query.filter_by(status='connected').count(),
            },
            'users': {
                'total': total_users,
                'verified': verified_users,
                'suspended': suspended_users,
                'never_logged_in': never_logged_in,
                'new_today': new_today,
                'new_week': new_week,
                'new_month': new_month,
                'dau': dau,
                'wau': wau,
                'mau': mau,
                'active_sessions': active_sessions,
                'login_success': login_ok,
                'login_failures': login_fail,
                'account_deletions': account_deletions,
            },
            'subscriptions': {
                'free': free_count,
                'pro': pro_count,
                'premium': premium_count,
                'active_paid': active_paid,
                'expired': expired_subs,
                'cancelled': cancelled_subs,
                'trial_users': 0,  # Trials are not offered on Rupees Finance Tracker
                'upcoming_renewals_7d': upcoming_renewals,
                'failed_renewals': failed_renewals,
                'upgrades': upgrades,
                'downgrades': downgrades,
            },
            'financial': {
                'verified_payments': succeeded_count,
                'succeeded_payments': succeeded_count,
                'failed_payments': failed_count,
                'pending_payments': pending_count,
                'refunded_payments': refunded_count,
                'gross_revenue_inr': gross_inr,
                'refunds_inr': refund_inr,
                'net_revenue_inr': net_inr,
                'gross_revenue_usd': gross_usd,
                'refunds_usd': refund_usd,
                'net_revenue_usd': net_usd,
                'arppu_inr': arppu_inr,
                'arppu_usd': arppu_usd,
                'revenue_by_plan': {
                    pl: {
                        'INR': round_money(to_decimal(vals['INR']) / Decimal('100'), 2),
                        'USD': round_money(to_decimal(vals['USD']) / Decimal('100'), 2),
                    }
                    for pl, vals in rev_by_plan.items()
                },
                'revenue_by_month': [
                    {
                        'month': m,
                        'INR': round_money(to_decimal(rev_by_month[m]['INR']) / Decimal('100'), 2),
                        'USD': round_money(to_decimal(rev_by_month[m]['USD']) / Decimal('100'), 2),
                    }
                    for m in sorted(rev_by_month.keys())
                ],
            },
            'charts': {
                'user_growth': user_growth_series,
                'plan_distribution': {'free': free_count, 'pro': pro_count, 'premium': premium_count},
            },
            'system_health': {
                'database': 'healthy',
                'uptime_seconds': int(time.time() - APP_START_TS),
                'razorpay_configured': gateways['razorpay']['configured'],
                'stripe_configured': gateways['stripe']['configured'],
                'google_play_configured': gateways['google_play']['configured'],
                'ai_provider_configured': ai_configured,
                'aa_provider_configured': aa_configured,
            },
        }

    @staticmethod
    def get_analytics(range_key: str = '30d', start_str: str = '', end_str: str = '') -> dict:
        start_dt, end_dt, resolved = parse_date_range(range_key, start_str, end_str)
        overview = AdminService.get_overview(range_key, start_str, end_str)
        total_users = max(1, overview['users']['total'])
        conversion_rate = round((overview['subscriptions']['active_paid'] / total_users) * 100.0, 2)
        cancelled_total = overview['subscriptions']['cancelled'] + overview['subscriptions']['expired']
        sub_denom = max(1, overview['subscriptions']['active_paid'] + cancelled_total)
        churn_rate = round((cancelled_total / sub_denom) * 100.0, 2)

        # Feature usage & API telemetry from privacy-minimized AnalyticsEvent
        sec_rows = (
            db.session.query(AnalyticsEvent.section, func.count(AnalyticsEvent.id), func.avg(AnalyticsEvent.duration_ms))
            .filter(AnalyticsEvent.created_at >= start_dt, AnalyticsEvent.created_at <= end_dt)
            .group_by(AnalyticsEvent.section)
            .all()
        )
        err_rows = (
            db.session.query(func.count(AnalyticsEvent.id))
            .filter(AnalyticsEvent.created_at >= start_dt, AnalyticsEvent.status_code >= 400)
            .scalar()
        ) or 0
        promos = PromoCode.query.order_by(PromoCode.total_redemptions.desc()).limit(10).all()

        return {
            'success': True,
            'date_range': {'key': resolved, 'start': start_dt.isoformat(), 'end': end_dt.isoformat()},
            'kpis': {
                'conversion_rate_pct': conversion_rate,
                'churn_rate_pct': churn_rate,
                'dau': overview['users']['dau'],
                'wau': overview['users']['wau'],
                'mau': overview['users']['mau'],
                'api_errors_in_range': int(err_rows),
            },
            'formulas': {
                'conversion_rate_pct': '(Active Paid Subscribers / Total Registered Users) × 100',
                'churn_rate_pct': '((Cancelled + Expired Paid Subs) / (Active Paid + Cancelled + Expired)) × 100',
                'arppu': 'Net Verified Revenue / Distinct Paying Users',
                'dau_wau_mau': 'Distinct users with last_login within 1 / 7 / 30 days',
            },
            'user_growth': overview['charts']['user_growth'],
            'revenue_by_month': overview['financial']['revenue_by_month'],
            'plan_distribution': overview['charts']['plan_distribution'],
            'section_usage': [
                {'section': s or 'other', 'events': int(cnt), 'avg_ms': round(float(avg_ms or 0), 2)}
                for s, cnt, avg_ms in sorted(sec_rows, key=lambda x: -x[1])
            ],
            'promo_performance': [
                {
                    'code': p.code,
                    'redemptions': int(p.total_redemptions or 0),
                    'discount_type': p.discount_type,
                    'discount_value': p.discount_value,
                    'is_active': bool(p.is_active),
                }
                for p in promos
            ],
        }

    @staticmethod
    def get_security_monitoring(severity: str = '', category: str = '') -> dict:
        now = datetime.now(timezone.utc)
        week_ago = now - timedelta(days=7)
        auth_fail_actions = [
            'LOGIN_FAILED', 'ACCOUNT_LOCKED', 'MFA_FAILED', 'MFA_CHALLENGE_FAILED',
            'OTP_FAILED', 'PASSWORD_RESET_REQUESTED', 'CAPTCHA_FAILED',
            'PAYMENT_SIGNATURE_FAILED', 'WEBHOOK_SIGNATURE_FAILED',
            'REAUTH_LOCKOUT_SESSION_REVOKED', 'REFRESH_REUSE_DETECTED',
            'ROLE_ESCALATION_BLOCKED', 'GOOGLE_ACCOUNT_MISMATCH_BLOCKED',
        ]
        events_q = AuditLog.query.filter(AuditLog.action.in_(auth_fail_actions))
        if category:
            events_q = events_q.filter(AuditLog.action == category.upper())
        events = events_q.order_by(AuditLog.created_at.desc()).limit(100).all()

        counts = {
            'auth_failures_7d': AuditLog.query.filter(
                AuditLog.action.in_(['LOGIN_FAILED', 'MFA_CHALLENGE_FAILED', 'MFA_FAILED']),
                AuditLog.created_at >= week_ago,
            ).count(),
            'account_lockouts_7d': AuditLog.query.filter(
                AuditLog.action.in_(['ACCOUNT_LOCKED', 'REAUTH_LOCKOUT_SESSION_REVOKED']),
                AuditLog.created_at >= week_ago,
            ).count(),
            'otp_failures_7d': AuditLog.query.filter(AuditLog.action == 'OTP_FAILED', AuditLog.created_at >= week_ago).count(),
            'password_reset_requests_7d': AuditLog.query.filter(AuditLog.action == 'PASSWORD_RESET_REQUESTED', AuditLog.created_at >= week_ago).count(),
            'webhook_failures_7d': AuditLog.query.filter(AuditLog.action.in_(['WEBHOOK_SIGNATURE_FAILED', 'PAYMENT_SIGNATURE_FAILED']), AuditLog.created_at >= week_ago).count(),
            'api_4xx_5xx_7d': AnalyticsEvent.query.filter(AnalyticsEvent.created_at >= week_ago, AnalyticsEvent.status_code >= 400).count(),
        }
        return {
            'success': True,
            'database': 'healthy',
            'uptime_seconds': int(time.time() - APP_START_TS),
            'counts': counts,
            'events': [
                {
                    'id': e.id,
                    'action': e.action,
                    'resource_type': e.resource_type,
                    'status': e.status or 'warning',
                    'ip_address': e.ip_address,
                    'request_id': e.request_id,
                    'created_at': e.created_at.isoformat() if e.created_at else None,
                }
                for e in events
            ],
        }

    @staticmethod
    def create_support_access_grant(owner: User, target_public_id: str, reason: str,
                                    scope: str = 'account_summary', duration_minutes: int = 15,
                                    confirm: bool = False) -> tuple[dict, int]:
        if not confirm:
            return {'success': False, 'error': 'Explicit confirmation is required before granting exceptional support access.'}, 400
        reason = (reason or '').strip()
        if len(reason) < 10:
            return {'success': False, 'error': 'Documented support/security reason (min 10 chars) is required.'}, 400
        target = User.query.filter_by(public_id=target_public_id).first()
        if not target:
            return {'success': False, 'error': 'Target user not found.'}, 404
        if scope not in ('account_summary', 'subscription_billing'):
            return {'success': False, 'error': 'Scope must be account_summary or subscription_billing.'}, 400

        mins = max(1, min(MAX_SUPPORT_ACCESS_MINUTES, int(duration_minutes or 15)))
        now = datetime.now(timezone.utc)
        grant = SupportAccessGrant(
            grant_uid=f"sup_{secrets.token_hex(8)}",
            owner_user_id=owner.id,
            owner_email=owner.email,
            target_user_id=target.id,
            target_public_id=target.public_id,
            reason=reason[:500],
            scope=scope,
            granted_at=now,
            expires_at=now + timedelta(minutes=mins),
            status='active',
        )
        db.session.add(grant)
        db.session.commit()

        log_audit(
            'SUPPORT_ACCESS_GRANTED',
            user_id=owner.id, actor_email=owner.email,
            resource_type='support_access', resource_id=grant.grant_uid,
            reason=reason, new_value={'target': target.public_id, 'scope': scope, 'expires_minutes': mins},
        )
        return {
            'success': True,
            'grant': {
                'grant_uid': grant.grant_uid,
                'target_public_id': grant.target_public_id,
                'scope': grant.scope,
                'reason': grant.reason,
                'expires_at': grant.expires_at.isoformat(),
                'status': grant.status,
            },
        }, 201

    @staticmethod
    def read_support_records(owner: User, grant_uid: str) -> tuple[dict, int]:
        grant = SupportAccessGrant.query.filter_by(grant_uid=grant_uid).first()
        if not grant:
            return {'success': False, 'error': 'Support access grant not found.'}, 404
        now = datetime.now(timezone.utc)
        exp = _utc(grant.expires_at)
        if grant.status != 'active' or (exp and exp <= now):
            if grant.status == 'active':
                grant.status = 'expired'
                grant.revoked_at = now
                db.session.commit()
            return {'success': False, 'error': 'Support access grant has expired or been closed.', 'code': 'SUPPORT_GRANT_EXPIRED'}, 403

        target = db.session.get(User, grant.target_user_id) if grant.target_user_id else None
        if not target:
            return {'success': False, 'error': 'Target account no longer exists.'}, 404

        # Strictly read-only, minimum necessary metadata (NO transactions/bank details/PINs/passwords!)
        records = {
            'public_id': target.public_id,
            'email_verified': bool(target.email_verified),
            'is_active': bool(target.is_active),
            'auth_provider': target.auth_provider,
            'created_at': target.created_at.isoformat() if target.created_at else None,
            'last_login': target.last_login.isoformat() if target.last_login else None,
        }
        if grant.scope == 'subscription_billing':
            subs = UserSubscription.query.filter_by(user_id=target.id).order_by(UserSubscription.created_at.desc()).limit(20).all()
            pays = Payment.query.filter_by(user_id=target.id).order_by(Payment.created_at.desc()).limit(20).all()
            records['subscriptions'] = [
                {'subscription_id': s.subscription_id, 'plan_id': s.plan_id, 'status': s.status, 'provider': s.payment_provider}
                for s in subs
            ]
            records['payments'] = [
                {'payment_uid': p.payment_uid, 'amount_cents': p.amount_cents, 'currency': p.currency, 'status': p.status}
                for p in pays
            ]

        accessed = json.loads(grant.accessed_records_json or '[]')
        accessed.append({'at': now.isoformat(), 'scope': grant.scope, 'target': target.public_id})
        grant.accessed_records_json = json.dumps(accessed[-50:])
        db.session.commit()

        log_audit(
            'SUPPORT_ACCESS_READ',
            user_id=owner.id, actor_email=owner.email,
            resource_type='support_access', resource_id=grant.grant_uid,
            reason=grant.reason, details={'target': target.public_id, 'scope': grant.scope},
        )
        return {'success': True, 'read_only': True, 'grant_uid': grant.grant_uid, 'expires_at': grant.expires_at.isoformat(), 'records': records}, 200

    @staticmethod
    def sanitize_campaign_payload(data: dict) -> dict:
        title = html.escape(str(data.get('title') or '').strip())[:160]
        body = html.escape(str(data.get('body') or '').strip())[:2000]
        if not title:
            raise ValueError('Campaign title is required.')
        ctype = str(data.get('campaign_type') or 'announcement').strip().lower()
        if ctype not in ('announcement', 'banner'):
            raise ValueError('Campaign type must be announcement or banner.')
        target = str(data.get('target_segment') or 'all').strip().lower()
        if target not in ('all', 'free', 'pro', 'premium', 'new_users'):
            raise ValueError('Invalid target segment.')
        cta_label = html.escape(str(data.get('cta_label') or '').strip())[:80] or None
        cta_url = sanitize_campaign_url(data.get('cta_url'))
        image_url = sanitize_campaign_url(data.get('image_url'))
        return {
            'title': title,
            'body': body,
            'campaign_type': ctype,
            'target_segment': target,
            'cta_label': cta_label,
            'cta_url': cta_url,
            'image_url': image_url,
        }
