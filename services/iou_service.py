"""Lending & Borrowing (IOU Ledger) service: verification, interest engine, partial repayments, reminders & settlement."""
import calendar
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import re
import secrets
from zoneinfo import ZoneInfo

from flask import current_app, has_app_context, request
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from core.audit import log_audit
from core.finance_tracker import round_decimal, to_decimal
from db.database import db
from db.models import (
    IOURecipientOptOut,
    IOUReminderLog,
    IOURepayment,
    IOUSettlementRecord,
    IOUTransaction,
    IOUVerificationToken,
    User,
)
from services.email_service import (
    send_iou_reminder_email,
    send_iou_repayment_ack_email,
    send_iou_settlement_email,
    send_iou_status_notice_email,
    send_iou_verification_email,
)

EMAIL_RE = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')
MAX_IOU_AMOUNT = Decimal('100000000000')
ALLOWED_INTEREST_TYPES = ('none', 'daily', 'monthly', 'yearly')
ALLOWED_INTEREST_METHODS = ('simple', 'compound')
ALLOWED_COMPOUNDING = ('daily', 'monthly', 'quarterly', 'yearly')
ALLOWED_ALLOCATIONS = ('principal_first', 'interest_first')
ALLOWED_FREQUENCIES = (
    'none', 'weekly', 'monthly', 'quarterly', 'half_yearly',
    'yearly', 'custom', 'calendar_date', 'one_time',
)


def _hash_token(raw: str) -> str:
    return hashlib.sha256((raw or '').encode('utf-8')).hexdigest()


def _hash_email(email: str) -> str:
    return hashlib.sha256((email or '').strip().lower().encode('utf-8')).hexdigest()


def _base_url() -> str:
    if has_app_context():
        site = (current_app.config.get('SITE_URL') or '').strip().rstrip('/')
        if site:
            return site
        if request:
            return request.host_url.rstrip('/')
    return 'https://rupees-finance-tracker.onrender.com'


def _parse_date(val: str | None) -> str | None:
    s = (val or '').strip()
    if not s:
        return None
    try:
        return datetime.strptime(s, '%Y-%m-%d').strftime('%Y-%m-%d')
    except ValueError:
        return 'INVALID'


def _compounding_periods_per_year(freq: str) -> int:
    return {'daily': 365, 'monthly': 12, 'quarterly': 4, 'yearly': 1}.get(freq, 12)


def _annual_rate_pct(rate: Decimal, interest_type: str) -> Decimal:
    if interest_type == 'daily':
        return rate * Decimal('365')
    if interest_type == 'monthly':
        return rate * Decimal('12')
    if interest_type == 'yearly':
        return rate
    return Decimal('0')


def calculate_interest_amount(
    principal: Decimal,
    rate: Decimal,
    interest_type: str,
    interest_method: str,
    compounding_frequency: str,
    start_date_str: str,
    end_date_str: str,
) -> Decimal:
    """Precise Decimal Simple or Compound interest between two YYYY-MM-DD dates."""
    if principal <= 0 or rate <= 0 or interest_type == 'none':
        return Decimal('0')
    try:
        d1 = datetime.strptime(start_date_str, '%Y-%m-%d').date()
        d2 = datetime.strptime(end_date_str, '%Y-%m-%d').date()
    except ValueError:
        return Decimal('0')
    days = (d2 - d1).days
    if days <= 0:
        return Decimal('0')

    annual_pct = _annual_rate_pct(rate, interest_type)
    t_years = Decimal(days) / Decimal('365')
    if interest_method == 'compound':
        r_dec = annual_pct / Decimal('100')
        n = _compounding_periods_per_year(compounding_frequency)
        factor = (Decimal('1') + (r_dec / Decimal(n))) ** (Decimal(n) * t_years)
        amt = principal * (factor - Decimal('1'))
        return round_decimal(max(Decimal('0'), amt), 2)

    # Simple interest: I = (P * R * T) / 100
    interest = (principal * annual_pct * t_years) / Decimal('100')
    return round_decimal(max(Decimal('0'), interest), 2)


def _add_months(dt: datetime, months: int) -> datetime:
    m_idx = (dt.year * 12 + (dt.month - 1)) + months
    ny, nm = m_idx // 12, (m_idx % 12) + 1
    last_day = calendar.monthrange(ny, nm)[1]
    nd = min(dt.day, last_day)
    return dt.replace(year=ny, month=nm, day=nd)


def compute_next_reminder_at(
    frequency: str,
    start_date_str: str | None,
    time_str: str = '09:00',
    tz_name: str = 'Asia/Kolkata',
    custom_days: int | None = None,
    calendar_day: int | None = None,
    after_dt: datetime | None = None,
) -> datetime | None:
    if frequency in ('none', '', None):
        return None
    try:
        tz = ZoneInfo(tz_name or 'Asia/Kolkata')
    except Exception:
        tz = timezone.utc

    hh, mm = 9, 0
    if time_str and ':' in time_str:
        try:
            parts = time_str.split(':', 1)
            hh = max(0, min(23, int(parts[0])))
            mm = max(0, min(59, int(parts[1])))
        except ValueError:
            pass

    now_utc = datetime.now(timezone.utc)
    ref_utc = after_dt or now_utc

    if start_date_str:
        try:
            sd = datetime.strptime(start_date_str, '%Y-%m-%d').date()
            base_local = datetime(sd.year, sd.month, sd.day, hh, mm, tzinfo=tz)
        except ValueError:
            base_local = now_utc.astimezone(tz).replace(hour=hh, minute=mm, second=0, microsecond=0)
    else:
        base_local = now_utc.astimezone(tz).replace(hour=hh, minute=mm, second=0, microsecond=0)

    if after_dt is None and base_local.astimezone(timezone.utc) > now_utc:
        if frequency == 'calendar_date' and calendar_day:
            last_d = calendar.monthrange(base_local.year, base_local.month)[1]
            cand = base_local.replace(day=min(max(1, int(calendar_day)), last_d))
            if cand.astimezone(timezone.utc) > now_utc:
                return cand.astimezone(timezone.utc)
        else:
            return base_local.astimezone(timezone.utc)

    if frequency == 'one_time':
        return None if after_dt is not None else max(base_local.astimezone(timezone.utc), now_utc + timedelta(minutes=1))

    cand_local = ref_utc.astimezone(tz).replace(hour=hh, minute=mm, second=0, microsecond=0)
    if frequency == 'weekly':
        cand_local = cand_local + timedelta(days=7)
    elif frequency == 'monthly':
        cand_local = _add_months(cand_local, 1)
    elif frequency == 'quarterly':
        cand_local = _add_months(cand_local, 3)
    elif frequency == 'half_yearly':
        cand_local = _add_months(cand_local, 6)
    elif frequency == 'yearly':
        cand_local = _add_months(cand_local, 12)
    elif frequency == 'custom':
        days_step = max(1, min(365, int(custom_days or 7)))
        cand_local = cand_local + timedelta(days=days_step)
    elif frequency == 'calendar_date':
        target_day = max(1, min(31, int(calendar_day or 1)))
        nxt = _add_months(cand_local, 1)
        last_d = calendar.monthrange(nxt.year, nxt.month)[1]
        cand_local = nxt.replace(day=min(target_day, last_d))
    else:
        return None

    return cand_local.astimezone(timezone.utc)


class IOUService:
    """Lending & Borrowing (IOU Ledger) service."""

    @staticmethod
    def _accrued_to_today(iou: IOUTransaction, as_of_date: str | None = None) -> tuple[Decimal, Decimal]:
        """Return (new_accrued_total, newly_accrued_delta) up to as_of_date without mutating."""
        today_str = as_of_date or datetime.now().strftime('%Y-%m-%d')
        existing = to_decimal(iou.accrued_interest)
        if not iou.interest_enabled or iou.interest_type == 'none' or iou.status == 'settled':
            return existing, Decimal('0')
        out_p = to_decimal(iou.outstanding_principal)
        if out_p <= 0:
            return existing, Decimal('0')
        delta = calculate_interest_amount(
            principal=out_p,
            rate=to_decimal(iou.interest_rate),
            interest_type=iou.interest_type,
            interest_method=iou.interest_method,
            compounding_frequency=iou.compounding_frequency,
            start_date_str=iou.last_interest_calc_date or iou.transaction_date,
            end_date_str=today_str,
        )
        return round_decimal(existing + delta, 2), delta

    @classmethod
    def serialize_iou(cls, iou: IOUTransaction, include_details: bool = False) -> dict:
        today_str = datetime.now().strftime('%Y-%m-%d')
        total_accrued, _ = cls._accrued_to_today(iou, today_str)
        int_paid = to_decimal(iou.interest_paid)
        out_int = max(Decimal('0'), total_accrued - int_paid)
        out_prin = to_decimal(iou.outstanding_principal)
        total_out = round_decimal(out_prin + out_int, 2)

        is_overdue = (
            iou.status == 'verified'
            and total_out > 0
            and bool(iou.expected_repayment_date)
            and iou.expected_repayment_date < today_str
        )

        obj = {
            'iou_uid': iou.iou_uid,
            'direction': iou.direction,
            'counterparty_name': iou.counterparty_name,
            'counterparty_email': iou.counterparty_email,
            'principal_amount': float(round_decimal(to_decimal(iou.principal_amount), 2)),
            'outstanding_principal': float(round_decimal(out_prin, 2)),
            'total_principal_repaid': float(round_decimal(to_decimal(iou.total_principal_repaid), 2)),
            'accrued_interest': float(round_decimal(total_accrued, 2)),
            'interest_paid': float(round_decimal(int_paid, 2)),
            'outstanding_interest': float(round_decimal(out_int, 2)),
            'total_outstanding': float(total_out),
            'last_calculation_date': today_str if iou.interest_enabled else iou.last_interest_calc_date,
            'transaction_date': iou.transaction_date,
            'expected_repayment_date': iou.expected_repayment_date,
            'description': iou.description or '',
            'reference_no': iou.reference_no or '',
            'notes': iou.notes or '',
            'interest_enabled': bool(iou.interest_enabled),
            'interest_type': iou.interest_type,
            'interest_method': iou.interest_method,
            'interest_rate': float(to_decimal(iou.interest_rate)),
            'compounding_frequency': iou.compounding_frequency,
            'allocation_policy': iou.allocation_policy,
            'status': iou.status,
            'is_overdue': is_overdue,
            'verified_at': iou.verified_at.isoformat() if iou.verified_at else None,
            'settled_at': iou.settled_at.isoformat() if iou.settled_at else None,
            'reminder_enabled': bool(iou.reminder_enabled),
            'reminder_paused': bool(iou.reminder_paused),
            'reminder_frequency': iou.reminder_frequency,
            'next_reminder_at': iou.next_reminder_at.isoformat() if iou.next_reminder_at else None,
            'last_reminder_sent_at': iou.last_reminder_sent_at.isoformat() if iou.last_reminder_sent_at else None,
            'reminders_sent_count': int(iou.reminders_sent_count or 0),
            'created_at': iou.created_at.isoformat() if iou.created_at else None,
        }
        if include_details:
            reps = (
                IOURepayment.query
                .filter_by(iou_id=iou.id, user_id=iou.user_id)
                .order_by(IOURepayment.repayment_date.desc(), IOURepayment.id.desc())
                .all()
            )
            logs = (
                IOUReminderLog.query
                .filter_by(iou_id=iou.id, user_id=iou.user_id)
                .order_by(IOUReminderLog.created_at.desc())
                .limit(20)
                .all()
            )
            obj['repayments'] = [{
                'repayment_uid': r.repayment_uid,
                'amount': float(round_decimal(to_decimal(r.amount), 2)),
                'principal_applied': float(round_decimal(to_decimal(r.principal_applied), 2)),
                'interest_applied': float(round_decimal(to_decimal(r.interest_applied), 2)),
                'repayment_date': r.repayment_date,
                'payment_method': r.payment_method,
                'reference_no': r.reference_no or '',
                'notes': r.notes or '',
                'acknowledgement_status': r.acknowledgement_status,
                'acknowledged_at': r.acknowledged_at.isoformat() if r.acknowledged_at else None,
            } for r in reps]
            obj['reminder_logs'] = [{
                'log_uid': l.log_uid,
                'status': l.status,
                'scheduled_for': l.scheduled_for.isoformat() if l.scheduled_for else None,
                'sent_at': l.sent_at.isoformat() if l.sent_at else None,
                'retry_count': l.retry_count,
                'error_message': l.error_message or '',
            } for l in logs]
        return obj

    @classmethod
    def get_dashboard(cls, user: User, filter_key: str = 'all') -> dict:
        rows = (
            IOUTransaction.query
            .filter_by(user_id=user.id)
            .order_by(IOUTransaction.transaction_date.desc(), IOUTransaction.id.desc())
            .all()
        )
        all_items = [cls.serialize_iou(r) for r in rows]

        lent_active = [x for x in all_items if x['direction'] == 'lent' and x['status'] != 'settled']
        borrowed_active = [x for x in all_items if x['direction'] == 'borrowed' and x['status'] != 'settled']

        summary = {
            'total_lent': float(round_decimal(sum((to_decimal(x['principal_amount']) for x in all_items if x['direction'] == 'lent'), Decimal('0')), 2)),
            'total_borrowed': float(round_decimal(sum((to_decimal(x['principal_amount']) for x in all_items if x['direction'] == 'borrowed'), Decimal('0')), 2)),
            'outstanding_receivables': float(round_decimal(sum((to_decimal(x['total_outstanding']) for x in lent_active if x['status'] == 'verified'), Decimal('0')), 2)),
            'outstanding_payables': float(round_decimal(sum((to_decimal(x['total_outstanding']) for x in borrowed_active if x['status'] == 'verified'), Decimal('0')), 2)),
            'total_recovered': float(round_decimal(sum((to_decimal(x['total_principal_repaid']) + to_decimal(x['interest_paid']) for x in all_items if x['direction'] == 'lent'), Decimal('0')), 2)),
            'total_repaid': float(round_decimal(sum((to_decimal(x['total_principal_repaid']) + to_decimal(x['interest_paid']) for x in all_items if x['direction'] == 'borrowed'), Decimal('0')), 2)),
            'interest_earned': float(round_decimal(sum((to_decimal(x['interest_paid']) for x in all_items if x['direction'] == 'lent'), Decimal('0')), 2)),
            'interest_paid': float(round_decimal(sum((to_decimal(x['interest_paid']) for x in all_items if x['direction'] == 'borrowed'), Decimal('0')), 2)),
            'pending_verifications': sum(1 for x in all_items if x['status'] == 'pending_verification'),
            'disputed_count': sum(1 for x in all_items if x['status'] == 'disputed'),
            'overdue_count': sum(1 for x in all_items if x['is_overdue']),
            'upcoming_count': sum(1 for x in all_items if x['status'] == 'verified' and not x['is_overdue'] and x['total_outstanding'] > 0),
        }

        fk = (filter_key or 'all').strip().lower()
        filtered = all_items
        if fk == 'lent':
            filtered = [x for x in all_items if x['direction'] == 'lent']
        elif fk == 'borrowed':
            filtered = [x for x in all_items if x['direction'] == 'borrowed']
        elif fk == 'verified':
            filtered = [x for x in all_items if x['status'] == 'verified']
        elif fk == 'pending':
            filtered = [x for x in all_items if x['status'] == 'pending_verification']
        elif fk == 'overdue':
            filtered = [x for x in all_items if x['is_overdue']]
        elif fk == 'settled':
            filtered = [x for x in all_items if x['status'] == 'settled']

        return {'success': True, 'summary': summary, 'transactions': filtered}

    @classmethod
    def _issue_token(cls, iou_id: int, purpose: str, recipient_email: str, repayment_id: int | None = None, ttl_days: int = 7) -> str:
        raw_token = secrets.token_urlsafe(32)
        tok = IOUVerificationToken(
            iou_id=iou_id,
            repayment_id=repayment_id,
            purpose=purpose,
            recipient_email=recipient_email.strip().lower(),
            token_hash=_hash_token(raw_token),
            expires_at=datetime.now(timezone.utc) + timedelta(days=ttl_days),
        )
        db.session.add(tok)
        return raw_token

    @classmethod
    def create_iou(cls, user: User, data: dict) -> tuple[dict, int]:
        direction = str(data.get('direction') or 'lent').strip().lower()
        if direction not in ('lent', 'borrowed'):
            return {'success': False, 'error': 'Direction must be lent or borrowed.'}, 400

        cp_name = str(data.get('counterparty_name') or '').strip()[:120]
        cp_email = str(data.get('counterparty_email') or '').strip().lower()
        if not cp_name:
            return {'success': False, 'error': 'Person name is required.'}, 400
        if not EMAIL_RE.match(cp_email):
            return {'success': False, 'error': 'A valid counterparty email address is required.'}, 400
        if cp_email == (user.email or '').strip().lower():
            return {'success': False, 'error': 'Counterparty email must be different from your own email.'}, 400

        try:
            principal = to_decimal(data.get('principal_amount'), default=Decimal('-1'))
        except (ValueError, TypeError):
            return {'success': False, 'error': 'Invalid principal amount.'}, 400
        if principal <= 0 or principal > MAX_IOU_AMOUNT:
            return {'success': False, 'error': 'Principal amount must be greater than zero.'}, 400

        tx_date = _parse_date(data.get('transaction_date')) or datetime.now().strftime('%Y-%m-%d')
        exp_date = _parse_date(data.get('expected_repayment_date'))
        if tx_date == 'INVALID' or exp_date == 'INVALID':
            return {'success': False, 'error': 'Invalid date format. Use YYYY-MM-DD.'}, 400

        int_enabled = bool(data.get('interest_enabled', False))
        int_type = str(data.get('interest_type') or 'none').strip().lower()
        if not int_enabled or int_type not in ALLOWED_INTEREST_TYPES:
            int_type = 'none'
            int_enabled = False
        int_method = str(data.get('interest_method') or 'simple').strip().lower()
        if int_method not in ALLOWED_INTEREST_METHODS:
            int_method = 'simple'
        try:
            int_rate = to_decimal(data.get('interest_rate', 0), default=Decimal('0'))
        except (ValueError, TypeError):
            return {'success': False, 'error': 'Invalid interest rate.'}, 400
        if int_rate < 0 or int_rate > Decimal('1000'):
            return {'success': False, 'error': 'Interest rate must be between 0 and 1000.'}, 400
        comp_freq = str(data.get('compounding_frequency') or 'monthly').strip().lower()
        if comp_freq not in ALLOWED_COMPOUNDING:
            comp_freq = 'monthly'
        alloc_policy = str(data.get('allocation_policy') or 'interest_first').strip().lower()
        if alloc_policy not in ALLOWED_ALLOCATIONS:
            alloc_policy = 'interest_first'

        rem_freq = str(data.get('reminder_frequency') or 'none').strip().lower()
        if rem_freq not in ALLOWED_FREQUENCIES:
            rem_freq = 'none'
        rem_enabled = rem_freq != 'none' and bool(data.get('reminder_enabled', True))
        rem_start = _parse_date(data.get('reminder_start_date'))
        rem_end = _parse_date(data.get('reminder_end_date'))
        if rem_start == 'INVALID' or rem_end == 'INVALID':
            return {'success': False, 'error': 'Invalid reminder date format.'}, 400

        try:
            custom_days = int(data['reminder_custom_days']) if data.get('reminder_custom_days') else None
            calendar_day = int(data['reminder_calendar_day']) if data.get('reminder_calendar_day') else None
        except (ValueError, TypeError):
            return {'success': False, 'error': 'Invalid reminder interval or calendar day.'}, 400

        next_rem = None
        if rem_enabled:
            next_rem = compute_next_reminder_at(
                frequency=rem_freq,
                start_date_str=rem_start or exp_date,
                time_str=str(data.get('reminder_time') or '09:00')[:5],
                tz_name=str(data.get('reminder_timezone') or 'Asia/Kolkata')[:64],
                custom_days=custom_days,
                calendar_day=calendar_day,
            )

        iou = IOUTransaction(
            iou_uid=f"iou_{secrets.token_hex(8)}",
            user_id=user.id,
            direction=direction,
            counterparty_name=cp_name,
            counterparty_email=cp_email,
            principal_amount=round_decimal(principal, 2),
            outstanding_principal=round_decimal(principal, 2),
            total_principal_repaid=Decimal('0'),
            accrued_interest=Decimal('0'),
            interest_paid=Decimal('0'),
            last_interest_calc_date=tx_date,
            transaction_date=tx_date,
            expected_repayment_date=exp_date,
            description=str(data.get('description') or '').strip()[:500],
            reference_no=str(data.get('reference_no') or '').strip()[:80],
            notes=str(data.get('notes') or '').strip()[:500],
            interest_enabled=int_enabled,
            interest_type=int_type,
            interest_method=int_method,
            interest_rate=round_decimal(int_rate, 4),
            compounding_frequency=comp_freq,
            allocation_policy=alloc_policy,
            status='pending_verification',
            reminder_enabled=rem_enabled,
            reminder_paused=False,
            reminder_frequency=rem_freq,
            reminder_custom_days=custom_days,
            reminder_calendar_day=calendar_day,
            reminder_start_date=rem_start,
            reminder_end_date=rem_end,
            reminder_time=str(data.get('reminder_time') or '09:00')[:5],
            reminder_timezone=str(data.get('reminder_timezone') or 'Asia/Kolkata')[:64],
            reminder_message=str(data.get('reminder_message') or '').strip()[:500],
            send_lender_updates=bool(data.get('send_lender_updates', False)),
            next_reminder_at=next_rem,
        )
        db.session.add(iou)
        db.session.flush()

        raw_tok = cls._issue_token(iou.id, 'initial', cp_email)
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            return {'success': False, 'error': 'Unable to save IOU transaction right now.'}, 500

        base = _base_url()
        verify_url = f"{base}/iou/verify/{raw_tok}"
        opt_out_url = f"{base}/iou/opt-out/{raw_tok}"
        email_sent, email_err = send_iou_verification_email(
            recipient_email=cp_email,
            recipient_name=cp_name,
            actor_name=user.username,
            amount_str=f"{round_decimal(principal, 2):,.2f}",
            tx_date=tx_date,
            direction=direction,
            verify_url=verify_url,
            opt_out_url=opt_out_url,
        )
        log_audit('IOU_CREATED', user_id=user.id, actor_email=user.email, resource_type='iou', resource_id=iou.iou_uid, details={'direction': direction, 'email_sent': email_sent})
        return {
            'success': True,
            'iou': cls.serialize_iou(iou),
            'verification_email_sent': email_sent,
            'email_notice': '' if email_sent else (email_err or 'Verification email could not be delivered; you can resend it.'),
        }, 201

    @classmethod
    def resend_verification(cls, user: User, iou_uid: str) -> tuple[dict, int]:
        iou = IOUTransaction.query.filter_by(iou_uid=iou_uid, user_id=user.id).first()
        if not iou:
            return {'success': False, 'error': 'Transaction not found.'}, 404
        if iou.status not in ('pending_verification', 'verification_expired'):
            return {'success': False, 'error': 'Verification can only be resent while pending or expired.'}, 400

        # Invalidate prior unused initial tokens
        IOUVerificationToken.query.filter_by(iou_id=iou.id, purpose='initial', consumed_at=None).update({'consumed_at': datetime.now(timezone.utc)})
        iou.status = 'pending_verification'
        raw_tok = cls._issue_token(iou.id, 'initial', iou.counterparty_email)
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            return {'success': False, 'error': 'Unable to update verification status right now.'}, 500

        base = _base_url()
        ok, err = send_iou_verification_email(
            recipient_email=iou.counterparty_email,
            recipient_name=iou.counterparty_name,
            actor_name=user.username,
            amount_str=f"{round_decimal(to_decimal(iou.principal_amount), 2):,.2f}",
            tx_date=iou.transaction_date,
            direction=iou.direction,
            verify_url=f"{base}/iou/verify/{raw_tok}",
            opt_out_url=f"{base}/iou/opt-out/{raw_tok}",
        )
        if not ok:
            return {'success': False, 'error': err or 'Email delivery failed.'}, 503
        return {'success': True, 'message': 'Verification email resent.'}, 200

    @classmethod
    def get_verification_context(cls, raw_token: str) -> tuple[dict, int]:
        tok = IOUVerificationToken.query.filter_by(token_hash=_hash_token(raw_token)).first()
        if not tok:
            return {'valid': False, 'error': 'Verification link is invalid.'}, 404
        iou = db.session.get(IOUTransaction, tok.iou_id)
        owner = db.session.get(User, iou.user_id) if iou else None
        if not iou or not owner:
            return {'valid': False, 'error': 'Transaction not found.'}, 404
        now = datetime.now(timezone.utc)
        exp = tok.expires_at.replace(tzinfo=timezone.utc) if tok.expires_at.tzinfo is None else tok.expires_at
        if tok.consumed_at is not None:
            return {'valid': False, 'error': 'This verification link has already been used.', 'status': tok.response_choice or 'consumed'}, 410
        if exp <= now:
            if tok.purpose == 'initial' and iou.status == 'pending_verification':
                iou.status = 'verification_expired'
                try:
                    db.session.commit()
                except SQLAlchemyError:
                    db.session.rollback()
            return {'valid': False, 'error': 'This verification link has expired.'}, 410

        rep = db.session.get(IOURepayment, tok.repayment_id) if tok.repayment_id else None
        return {
            'valid': True,
            'purpose': tok.purpose,
            'direction': iou.direction,
            'actor_name': owner.username,
            'counterparty_name': iou.counterparty_name,
            'amount': f"{round_decimal(to_decimal(rep.amount if rep else iou.principal_amount), 2):,.2f}",
            'original_amount': f"{round_decimal(to_decimal(iou.principal_amount), 2):,.2f}",
            'total_repaid': f"{round_decimal(to_decimal(iou.total_principal_repaid) + to_decimal(iou.interest_paid), 2):,.2f}",
            'tx_date': rep.repayment_date if rep else iou.transaction_date,
        }, 200

    @classmethod
    def submit_verification_response(cls, raw_token: str, choice: str) -> tuple[dict, int]:
        ans = (choice or '').strip().lower()
        if ans not in ('yes', 'no'):
            return {'success': False, 'error': 'Response must be yes or no.'}, 400

        try:
            tok = IOUVerificationToken.query.filter_by(token_hash=_hash_token(raw_token)).with_for_update().first()
        except SQLAlchemyError:
            db.session.rollback()
            tok = IOUVerificationToken.query.filter_by(token_hash=_hash_token(raw_token)).first()
        if not tok:
            return {'success': False, 'error': 'Verification token is invalid.'}, 404
        iou = db.session.get(IOUTransaction, tok.iou_id)
        owner = db.session.get(User, iou.user_id) if iou else None
        if not iou or not owner:
            return {'success': False, 'error': 'Transaction not found.'}, 404

        now = datetime.now(timezone.utc)
        exp = tok.expires_at.replace(tzinfo=timezone.utc) if tok.expires_at.tzinfo is None else tok.expires_at
        if tok.consumed_at is not None:
            return {'success': False, 'error': 'This verification token has already been used.'}, 409
        if exp <= now:
            if tok.purpose == 'initial' and iou.status == 'pending_verification':
                iou.status = 'verification_expired'
                try:
                    db.session.commit()
                except SQLAlchemyError:
                    db.session.rollback()
            return {'success': False, 'error': 'Verification token has expired.'}, 410

        tok.consumed_at = now
        tok.response_choice = ans

        if tok.purpose == 'initial':
            if iou.status == 'disputed':
                try:
                    db.session.commit()
                except SQLAlchemyError:
                    db.session.rollback()
                return {'success': False, 'error': 'Disputed transactions cannot be auto-verified.'}, 409
            if ans == 'yes':
                iou.status = 'verified'
                iou.verified_at = now
                iou.verification_response = 'accepted'
                event_label = 'Verified'
            else:
                iou.status = 'disputed'
                iou.verification_response = 'disputed'
                iou.reminder_enabled = False
                iou.next_reminder_at = None
                event_label = 'Disputed'
            amt_str = f"{round_decimal(to_decimal(iou.principal_amount), 2):,.2f}"
        elif tok.purpose == 'repayment':
            rep = db.session.get(IOURepayment, tok.repayment_id) if tok.repayment_id else None
            if not rep:
                try:
                    db.session.commit()
                except SQLAlchemyError:
                    db.session.rollback()
                return {'success': False, 'error': 'Repayment record not found.'}, 404
            rep.acknowledgement_status = 'confirmed' if ans == 'yes' else 'disputed'
            rep.acknowledged_at = now
            event_label = 'Repayment Confirmed' if ans == 'yes' else 'Repayment Disputed'
            amt_str = f"{round_decimal(to_decimal(rep.amount), 2):,.2f}"
        elif tok.purpose == 'settlement':
            sett = IOUSettlementRecord.query.filter_by(iou_id=iou.id).order_by(IOUSettlementRecord.id.desc()).first()
            if ans == 'yes':
                iou.status = 'settled'
                iou.settled_at = now
                iou.reminder_enabled = False
                iou.next_reminder_at = None
                if sett:
                    sett.status = 'confirmed'
                    sett.confirmed_at = now
                event_label = 'Final Settlement Confirmed'
            else:
                iou.status = 'disputed'
                iou.reminder_enabled = False
                iou.next_reminder_at = None
                if sett:
                    sett.status = 'disputed'
                event_label = 'Settlement Disputed'
            amt_str = f"{round_decimal(to_decimal(iou.principal_amount), 2):,.2f}"
        else:
            try:
                db.session.commit()
            except SQLAlchemyError:
                db.session.rollback()
            return {'success': False, 'error': 'Unknown verification purpose.'}, 400

        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            return {'success': False, 'error': 'Unable to record verification response right now.'}, 500
        send_iou_status_notice_email(owner.email, owner.username, iou.counterparty_name, amt_str, event_label)
        log_audit('IOU_VERIFICATION_RESPONSE', user_id=owner.id, actor_email=iou.counterparty_email, resource_type='iou', resource_id=iou.iou_uid, details={'purpose': tok.purpose, 'choice': ans})
        return {'success': True, 'status': event_label, 'choice': ans}, 200

    @classmethod
    def record_repayment(cls, user: User, iou_uid: str, data: dict) -> tuple[dict, int]:
        try:
            iou = IOUTransaction.query.filter_by(iou_uid=iou_uid, user_id=user.id).with_for_update().first()
        except SQLAlchemyError:
            db.session.rollback()
            iou = IOUTransaction.query.filter_by(iou_uid=iou_uid, user_id=user.id).first()
        if not iou:
            return {'success': False, 'error': 'Transaction not found.'}, 404
        if iou.status in ('disputed', 'settled'):
            return {'success': False, 'error': f'Cannot record repayment on a {iou.status} transaction.'}, 400

        try:
            amt = to_decimal(data.get('amount'), default=Decimal('-1'))
        except (ValueError, TypeError):
            return {'success': False, 'error': 'Invalid repayment amount.'}, 400
        if amt <= 0 or amt > MAX_IOU_AMOUNT:
            return {'success': False, 'error': 'Repayment amount must be greater than zero.'}, 400

        rep_date = _parse_date(data.get('repayment_date')) or datetime.now().strftime('%Y-%m-%d')
        if rep_date == 'INVALID':
            return {'success': False, 'error': 'Invalid repayment date. Use YYYY-MM-DD.'}, 400

        cid = str(data.get('client_request_id') or '').strip()[:64] or None
        if cid:
            existing = IOURepayment.query.filter_by(iou_id=iou.id, client_request_id=cid).first()
            if existing:
                return {'success': True, 'duplicate': True, 'iou': cls.serialize_iou(iou, include_details=True)}, 200

        accrued_total, _ = cls._accrued_to_today(iou, rep_date)
        int_paid_so_far = to_decimal(iou.interest_paid)
        out_int = max(Decimal('0'), accrued_total - int_paid_so_far)
        out_prin = to_decimal(iou.outstanding_principal)
        total_payable = round_decimal(out_prin + out_int, 2)

        if amt > total_payable:
            return {'success': False, 'error': f'Repayment exceeds total outstanding balance (₹{total_payable}).'}, 400

        if iou.allocation_policy == 'principal_first':
            prin_applied = min(amt, out_prin)
            int_applied = min(amt - prin_applied, out_int)
        else:
            int_applied = min(amt, out_int)
            prin_applied = min(amt - int_applied, out_prin)

        iou.accrued_interest = round_decimal(accrued_total, 2)
        iou.interest_paid = round_decimal(int_paid_so_far + int_applied, 2)
        iou.outstanding_principal = round_decimal(out_prin - prin_applied, 2)
        iou.total_principal_repaid = round_decimal(to_decimal(iou.total_principal_repaid) + prin_applied, 2)
        if rep_date >= (iou.last_interest_calc_date or ''):
            iou.last_interest_calc_date = rep_date

        req_ack = bool(data.get('request_confirmation', False))
        rep = IOURepayment(
            repayment_uid=f"rep_{secrets.token_hex(8)}",
            iou_id=iou.id,
            user_id=user.id,
            amount=round_decimal(amt, 2),
            principal_applied=round_decimal(prin_applied, 2),
            interest_applied=round_decimal(int_applied, 2),
            accrued_interest_before=round_decimal(accrued_total, 2),
            repayment_date=rep_date,
            payment_method=str(data.get('payment_method') or 'UPI').strip()[:64] or 'UPI',
            reference_no=str(data.get('reference_no') or '').strip()[:80],
            notes=str(data.get('notes') or '').strip()[:255],
            acknowledgement_status='pending_confirmation' if req_ack else 'user_reported',
            client_request_id=cid,
        )
        db.session.add(rep)
        db.session.flush()

        # Stop reminders once fully paid
        if to_decimal(iou.outstanding_principal) <= 0 and (to_decimal(iou.accrued_interest) - to_decimal(iou.interest_paid)) <= 0:
            iou.reminder_enabled = False
            iou.next_reminder_at = None

        raw_tok = cls._issue_token(iou.id, 'repayment', iou.counterparty_email, repayment_id=rep.id) if req_ack else None
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            return {'success': False, 'error': 'Duplicate repayment submission.'}, 409
        except SQLAlchemyError:
            db.session.rollback()
            return {'success': False, 'error': 'Unable to record repayment right now.'}, 500

        if raw_tok:
            base = _base_url()
            send_iou_repayment_ack_email(
                recipient_email=iou.counterparty_email,
                recipient_name=iou.counterparty_name,
                actor_name=user.username,
                amount_str=f"{round_decimal(amt, 2):,.2f}",
                repayment_date=rep_date,
                verify_url=f"{base}/iou/verify/{raw_tok}",
                opt_out_url=f"{base}/iou/opt-out/{raw_tok}",
            )

        log_audit('IOU_REPAYMENT_RECORDED', user_id=user.id, actor_email=user.email, resource_type='iou', resource_id=iou.iou_uid, details={'amount': float(round_decimal(amt, 2))})
        return {'success': True, 'iou': cls.serialize_iou(iou, include_details=True)}, 201

    @classmethod
    def initiate_settlement(cls, user: User, iou_uid: str) -> tuple[dict, int]:
        iou = IOUTransaction.query.filter_by(iou_uid=iou_uid, user_id=user.id).first()
        if not iou:
            return {'success': False, 'error': 'Transaction not found.'}, 404
        if iou.status == 'disputed':
            return {'success': False, 'error': 'Disputed transactions cannot be settled automatically.'}, 409
        if iou.status == 'settled':
            return {'success': False, 'error': 'Transaction is already settled.'}, 409

        ser = cls.serialize_iou(iou)
        if ser['total_outstanding'] > 0:
            return {'success': False, 'error': 'Outstanding balance must be ₹0 before initiating final settlement.'}, 400

        sett = IOUSettlementRecord(
            settlement_uid=f"set_{secrets.token_hex(8)}",
            iou_id=iou.id,
            user_id=user.id,
            original_principal=iou.principal_amount,
            total_repaid=round_decimal(to_decimal(iou.total_principal_repaid) + to_decimal(iou.interest_paid), 2),
            final_balance=Decimal('0'),
            status='pending',
        )
        db.session.add(sett)
        raw_tok = cls._issue_token(iou.id, 'settlement', iou.counterparty_email)
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            return {'success': False, 'error': 'Unable to initiate settlement right now.'}, 500

        base = _base_url()
        ok, err = send_iou_settlement_email(
            recipient_email=iou.counterparty_email,
            recipient_name=iou.counterparty_name,
            actor_name=user.username,
            original_str=f"{round_decimal(to_decimal(iou.principal_amount), 2):,.2f}",
            total_repaid_str=f"{round_decimal(to_decimal(sett.total_repaid), 2):,.2f}",
            verify_url=f"{base}/iou/verify/{raw_tok}",
            opt_out_url=f"{base}/iou/opt-out/{raw_tok}",
        )
        return {
            'success': True,
            'settlement_uid': sett.settlement_uid,
            'email_sent': ok,
            'message': 'Final settlement confirmation sent.' if ok else (err or 'Settlement recorded; email delivery failed.'),
        }, 200

    @classmethod
    def manage_reminders(cls, user: User, iou_uid: str, action: str, data: dict) -> tuple[dict, int]:
        iou = IOUTransaction.query.filter_by(iou_uid=iou_uid, user_id=user.id).first()
        if not iou:
            return {'success': False, 'error': 'Transaction not found.'}, 404
        if iou.status in ('disputed', 'settled'):
            return {'success': False, 'error': f'Reminders are disabled for {iou.status} transactions.'}, 400

        act = (action or '').strip().lower()
        if act == 'pause':
            iou.reminder_paused = True
        elif act == 'resume':
            iou.reminder_paused = False
            if iou.reminder_enabled and not iou.next_reminder_at:
                iou.next_reminder_at = compute_next_reminder_at(
                    iou.reminder_frequency, iou.reminder_start_date, iou.reminder_time,
                    iou.reminder_timezone, iou.reminder_custom_days, iou.reminder_calendar_day,
                )
        elif act == 'disable':
            iou.reminder_enabled = False
            iou.next_reminder_at = None
        elif act == 'update':
            freq = str(data.get('reminder_frequency') or iou.reminder_frequency).strip().lower()
            if freq not in ALLOWED_FREQUENCIES:
                return {'success': False, 'error': 'Invalid reminder frequency.'}, 400
            iou.reminder_frequency = freq
            iou.reminder_enabled = freq != 'none'
            iou.reminder_paused = False
            try:
                if 'reminder_custom_days' in data and data['reminder_custom_days']:
                    iou.reminder_custom_days = int(data['reminder_custom_days'])
                if 'reminder_calendar_day' in data and data['reminder_calendar_day']:
                    iou.reminder_calendar_day = int(data['reminder_calendar_day'])
            except (ValueError, TypeError):
                return {'success': False, 'error': 'Invalid reminder interval or calendar day.'}, 400
            if 'reminder_message' in data:
                iou.reminder_message = str(data.get('reminder_message') or '')[:500]
            iou.next_reminder_at = compute_next_reminder_at(
                freq, iou.reminder_start_date, iou.reminder_time,
                iou.reminder_timezone, iou.reminder_custom_days, iou.reminder_calendar_day,
            ) if iou.reminder_enabled else None
        elif act == 'send_now':
            ok, msg = cls._dispatch_single_reminder(iou, force_manual=True)
            if not ok:
                return {'success': False, 'error': msg}, 400
            return {'success': True, 'message': 'Reminder sent.', 'iou': cls.serialize_iou(iou, include_details=True)}, 200
        else:
            return {'success': False, 'error': 'Invalid reminder action.'}, 400

        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            return {'success': False, 'error': 'Unable to update reminders right now.'}, 500
        return {'success': True, 'iou': cls.serialize_iou(iou, include_details=True)}, 200

    @classmethod
    def _dispatch_single_reminder(
        cls,
        iou: IOUTransaction,
        force_manual: bool = False,
        owner: User | None = None,
        opt_out_hashes: set[str] | None = None,
    ) -> tuple[bool, str]:
        owner = owner or db.session.get(User, iou.user_id)
        if not owner:
            return False, 'Owner not found.'
        if iou.status in ('disputed', 'settled'):
            return False, f'Cannot remind on {iou.status} transaction.'
        ser = cls.serialize_iou(iou)
        if ser['total_outstanding'] <= 0:
            iou.reminder_enabled = False
            iou.next_reminder_at = None
            try:
                db.session.commit()
            except SQLAlchemyError:
                db.session.rollback()
                return False, 'Database error while updating reminder.'
            return False, 'Balance is already ₹0.'

        # Lent -> remind borrower; Borrowed -> remind user (unless send_lender_updates is explicitly enabled)
        target_email = iou.counterparty_email if iou.direction == 'lent' else owner.email
        target_name = iou.counterparty_name if iou.direction == 'lent' else owner.username

        target_hash = _hash_email(target_email)
        is_opted_out = (
            target_hash in opt_out_hashes
            if opt_out_hashes is not None
            else bool(IOURecipientOptOut.query.filter_by(email_hash=target_hash).first())
        )
        if is_opted_out:
            db.session.add(IOUReminderLog(
                log_uid=f"remlog_{secrets.token_hex(8)}",
                iou_id=iou.id,
                user_id=iou.user_id,
                recipient_email=target_email,
                scheduled_for=iou.next_reminder_at,
                status='skipped_opt_out',
            ))
            iou.reminder_enabled = False
            iou.next_reminder_at = None
            try:
                db.session.commit()
            except SQLAlchemyError:
                db.session.rollback()
                return False, 'Database error while updating reminder.'
            return False, 'Recipient has opted out of reminders.'

        now = datetime.now(timezone.utc)
        if not force_manual and iou.last_reminder_sent_at:
            last = iou.last_reminder_sent_at.replace(tzinfo=timezone.utc) if iou.last_reminder_sent_at.tzinfo is None else iou.last_reminder_sent_at
            if (now - last).total_seconds() < 3600:
                return False, 'Duplicate reminder skipped within cooldown.'

        base = _base_url()
        raw_opt = cls._issue_token(iou.id, 'opt_out', target_email, ttl_days=30)
        ok, err = send_iou_reminder_email(
            recipient_email=target_email,
            recipient_name=target_name,
            actor_name=owner.username,
            original_str=f"{ser['principal_amount']:,.2f}",
            repaid_str=f"{(ser['total_principal_repaid'] + ser['interest_paid']):,.2f}",
            outstanding_str=f"{ser['total_outstanding']:,.2f}",
            expected_date=iou.expected_repayment_date or '',
            custom_msg=iou.reminder_message or '',
            opt_out_url=f"{base}/iou/opt-out/{raw_opt}",
        )
        log = IOUReminderLog(
            log_uid=f"remlog_{secrets.token_hex(8)}",
            iou_id=iou.id,
            user_id=iou.user_id,
            recipient_email=target_email,
            scheduled_for=iou.next_reminder_at,
            sent_at=now if ok else None,
            status='sent' if ok else 'failed',
            error_message='' if ok else (err or 'Delivery failed')[:255],
        )
        db.session.add(log)
        if ok:
            iou.last_reminder_sent_at = now
            iou.reminders_sent_count = int(iou.reminders_sent_count or 0) + 1
            if not force_manual:
                nxt = compute_next_reminder_at(
                    iou.reminder_frequency, iou.reminder_start_date, iou.reminder_time,
                    iou.reminder_timezone, iou.reminder_custom_days, iou.reminder_calendar_day,
                    after_dt=now,
                )
                if iou.reminder_end_date and nxt:
                    if nxt.date().strftime('%Y-%m-%d') > iou.reminder_end_date:
                        nxt = None
                        iou.reminder_enabled = False
                iou.next_reminder_at = nxt
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            return False, 'Database error while recording reminder.'
        return ok, '' if ok else (err or 'Email delivery failed.')

    @classmethod
    def process_due_reminders(cls) -> dict:
        """Persistent server-side reminder scheduler pass (safe across restarts & deduplicated)."""
        now = datetime.now(timezone.utc)
        due = (
            IOUTransaction.query
            .filter(
                IOUTransaction.reminder_enabled.is_(True),
                IOUTransaction.reminder_paused.is_(False),
                IOUTransaction.status == 'verified',
                IOUTransaction.next_reminder_at.isnot(None),
                IOUTransaction.next_reminder_at <= now,
            )
            .all()
        )
        users_by_id: dict[int, User] = {}
        opt_out_hashes: set[str] = set()
        if due:
            user_ids = {iou.user_id for iou in due}
            users_by_id = {u.id: u for u in User.query.filter(User.id.in_(user_ids)).all()}
            target_emails = set()
            for iou in due:
                if iou.direction == 'lent':
                    if iou.counterparty_email:
                        target_emails.add(iou.counterparty_email)
                else:
                    owner = users_by_id.get(iou.user_id)
                    if owner and owner.email:
                        target_emails.add(owner.email)
            email_hashes = {_hash_email(e) for e in target_emails}
            if email_hashes:
                opt_out_hashes = {
                    o.email_hash
                    for o in IOURecipientOptOut.query.filter(IOURecipientOptOut.email_hash.in_(email_hashes)).all()
                }

        sent = 0
        failed = 0
        skipped = 0
        for iou in due:
            ok, msg = cls._dispatch_single_reminder(
                iou,
                force_manual=False,
                owner=users_by_id.get(iou.user_id),
                opt_out_hashes=opt_out_hashes,
            )
            if ok:
                sent += 1
            elif 'opted out' in msg.lower() or 'duplicate' in msg.lower() or 'already ₹0' in msg.lower():
                skipped += 1
            else:
                failed += 1
        return {'due': len(due), 'sent': sent, 'failed': failed, 'skipped': skipped}

    @classmethod
    def opt_out_recipient(cls, raw_token: str) -> tuple[dict, int]:
        tok = IOUVerificationToken.query.filter_by(token_hash=_hash_token(raw_token)).first()
        if not tok:
            return {'success': False, 'error': 'Invalid opt-out link.'}, 404
        eh = _hash_email(tok.recipient_email)
        if not IOURecipientOptOut.query.filter_by(email_hash=eh).first():
            db.session.add(IOURecipientOptOut(email_hash=eh))
            try:
                db.session.commit()
            except SQLAlchemyError:
                db.session.rollback()
                return {'success': False, 'error': 'Unable to save opt-out preference right now.'}, 500
        return {'success': True, 'message': 'You have been opted out of automated IOU emails.'}, 200
