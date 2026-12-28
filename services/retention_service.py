"""Owner-only Data Retention, Legal Holds, Private Admin Exports (CSV/PDF), and Backup Lifecycle Service."""
import csv
import io
import json
import os
import secrets
from datetime import datetime, timedelta, timezone

from flask import current_app
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from core.audit import log_audit
from db.database import db
from db.migrations import DEFAULT_RETENTION_POLICIES
from db.models import (
    AdminExportArtifact,
    AnalyticsEvent,
    AuditLog,
    BackupRecord,
    DeletedAccountTombstone,
    LegalHold,
    Payment,
    PromoCode,
    RetainedAccountingRecord,
    RetentionCleanupRun,
    RetentionPolicy,
    SupportAccessGrant,
    User,
    UserSubscription,
)


def _utc(dt):
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def _export_dir() -> str:
    base = current_app.config.get('USER_DATA_DIR', 'user_data')
    path = os.path.abspath(os.path.join(base, 'private_admin_exports'))
    os.makedirs(path, exist_ok=True)
    return path


def _active_hold_categories() -> set[str]:
    rows = LegalHold.query.filter_by(status='active').all()
    return {r.category for r in rows}


def _has_active_hold(category: str, record_ref: str | None = None) -> bool:
    q = LegalHold.query.filter_by(status='active', category=category)
    holds = q.all()
    for h in holds:
        if not h.record_ref or (record_ref and str(h.record_ref) == str(record_ref)):
            return True
    return False


class RetentionService:
    """Enforce privacy-conscious retention schedules, legal holds, private exports, and deletion reapplication."""

    @staticmethod
    def ensure_policies_seeded() -> None:
        changed = False
        for cat, label, days, min_days, floor, mode, desc in DEFAULT_RETENTION_POLICIES:
            if not RetentionPolicy.query.filter_by(category=cat).first():
                db.session.add(RetentionPolicy(
                    category=cat, label=label, retention_days=days,
                    min_retention_days=min_days, is_statutory_floor=floor,
                    handling_mode=mode, description=desc,
                ))
                changed = True
        if changed:
            db.session.commit()

    @staticmethod
    def get_retention_overview() -> dict:
        RetentionService.ensure_policies_seeded()
        now = datetime.now(timezone.utc)
        policies = RetentionPolicy.query.order_by(RetentionPolicy.id.asc()).all()
        active_holds = LegalHold.query.filter_by(status='active').order_by(LegalHold.created_at.desc()).all()
        holds_by_cat = {}
        for h in active_holds:
            holds_by_cat[h.category] = holds_by_cat.get(h.category, 0) + 1

        policy_map = {p.category: p for p in policies}
        ra_days = policy_map['raw_analytics_events'].retention_days if ('raw_analytics_events' in policy_map and policy_map['raw_analytics_events'].retention_days) else 90
        audit_days = policy_map['admin_audit_logs'].retention_days if ('admin_audit_logs' in policy_map and policy_map['admin_audit_logs'].retention_days) else 730

        pending_map = {
            'raw_analytics_events': AnalyticsEvent.query.filter(
                AnalyticsEvent.created_at < now - timedelta(days=ra_days)
            ).count(),
            'temporary_admin_exports': AdminExportArtifact.query.filter(
                AdminExportArtifact.deleted_at.is_(None),
                AdminExportArtifact.expires_at < now,
            ).count(),
            'temporary_support_grants': SupportAccessGrant.query.filter(
                SupportAccessGrant.status == 'active',
                SupportAccessGrant.expires_at < now,
            ).count(),
            'backups': BackupRecord.query.filter(
                BackupRecord.status == 'active',
                BackupRecord.expires_at < now,
            ).count(),
            'admin_audit_logs': AuditLog.query.filter(
                AuditLog.created_at < now - timedelta(days=audit_days)
            ).count(),
        }

        last_run = RetentionCleanupRun.query.order_by(RetentionCleanupRun.started_at.desc()).first()
        failed_runs = RetentionCleanupRun.query.filter_by(status='failed').count()
        active_backups = BackupRecord.query.filter_by(status='active').count()
        expired_backups = BackupRecord.query.filter(BackupRecord.status.in_(['expired', 'deleted'])).count()
        active_exports = AdminExportArtifact.query.filter(AdminExportArtifact.deleted_at.is_(None)).count()
        expired_exports_awaiting = pending_map['temporary_admin_exports']

        return {
            'policies': [
                {
                    'category': p.category,
                    'label': p.label,
                    'retention_days': p.retention_days,
                    'min_retention_days': p.min_retention_days,
                    'is_statutory_floor': bool(p.is_statutory_floor),
                    'handling_mode': p.handling_mode,
                    'description': p.description,
                    'awaiting_deletion': pending_map.get(p.category, 0),
                    'protected_by_hold': holds_by_cat.get(p.category, 0),
                    'updated_by_email': p.updated_by_email,
                    'updated_at': p.updated_at.isoformat() if p.updated_at else None,
                }
                for p in policies
            ],
            'legal_holds_count': len(active_holds),
            'last_cleanup_run': {
                'run_uid': last_run.run_uid,
                'triggered_by': last_run.triggered_by,
                'status': last_run.status,
                'summary': json.loads(last_run.summary_json or '{}'),
                'error_message': last_run.error_message,
                'started_at': last_run.started_at.isoformat() if last_run.started_at else None,
                'completed_at': last_run.completed_at.isoformat() if last_run.completed_at else None,
            } if last_run else None,
            'failed_cleanup_jobs': failed_runs,
            'backups_status': {'active': active_backups, 'expired_or_deleted': expired_backups},
            'exports_status': {'active': active_exports, 'awaiting_deletion': expired_exports_awaiting},
            'retained_accounting_records_count': RetainedAccountingRecord.query.count(),
            'deleted_account_tombstones_count': DeletedAccountTombstone.query.count(),
        }

    @staticmethod
    def update_policy(category: str, retention_days: int | None, admin_user: User, reason: str) -> tuple[dict, int]:
        policy = RetentionPolicy.query.filter_by(category=category).first()
        if not policy:
            return {'success': False, 'error': 'Retention category not found.'}, 404
        if retention_days is not None:
            try:
                days_val = int(retention_days)
            except (TypeError, ValueError):
                return {'success': False, 'error': 'retention_days must be an integer.'}, 400
            if days_val < 1:
                return {'success': False, 'error': 'retention_days must be at least 1 day.'}, 400
            if policy.min_retention_days and days_val < policy.min_retention_days:
                return {
                    'success': False,
                    'error': f'Cannot lower retention below the minimum floor of {policy.min_retention_days} days.',
                    'code': 'STATUTORY_FLOOR_VIOLATION',
                }, 400
            if policy.category == 'temporary_support_grants' and days_val > 1:
                return {'success': False, 'error': 'Temporary support grants cannot exceed the strict 30-minute limit.'}, 400
        else:
            if policy.is_statutory_floor:
                return {'success': False, 'error': 'Cannot remove retention window on a statutory-floor category.'}, 400
            days_val = None

        prev = {'retention_days': policy.retention_days}
        policy.retention_days = days_val
        policy.updated_by_email = admin_user.email
        db.session.commit()

        log_audit(
            'RETENTION_POLICY_UPDATED',
            user_id=admin_user.id, actor_email=admin_user.email,
            resource_type='retention_policy', resource_id=category,
            reason=reason, previous_value=prev, new_value={'retention_days': days_val},
        )
        return {'success': True, 'category': category, 'retention_days': days_val}, 200

    @staticmethod
    def run_retention_cleanup(triggered_by: str = 'scheduled') -> dict:
        """Idempotent retention cleanup respecting legal holds, statutory floors, and sole-backup protection."""
        RetentionService.ensure_policies_seeded()
        now = datetime.now(timezone.utc)
        run = RetentionCleanupRun(
            run_uid=f"rcr_{secrets.token_hex(6)}",
            triggered_by=triggered_by,
            status='completed',
            started_at=now,
        )
        db.session.add(run)
        db.session.flush()

        summary = {
            'expired_exports_deleted': 0,
            'expired_support_grants_revoked': 0,
            'raw_analytics_deleted': 0,
            'expired_backups_marked': 0,
            'skipped_due_to_legal_hold': [],
            'protected_sole_backup': False,
        }
        try:
            policies = {p.category: p for p in RetentionPolicy.query.all()}

            # 1. Expire temporary support-access grants (hard max 30 min)
            grants = SupportAccessGrant.query.filter(
                SupportAccessGrant.status == 'active',
                SupportAccessGrant.expires_at <= now,
            ).all()
            for g in grants:
                g.status = 'expired'
                g.revoked_at = now
                summary['expired_support_grants_revoked'] += 1

            # 2. Delete expired temporary admin exports (24h default) unless held
            if _has_active_hold('temporary_admin_exports'):
                summary['skipped_due_to_legal_hold'].append('temporary_admin_exports')
            else:
                exp_exports = AdminExportArtifact.query.filter(
                    AdminExportArtifact.deleted_at.is_(None),
                    AdminExportArtifact.expires_at <= now,
                ).all()
                for exp in exp_exports:
                    if _has_active_hold('temporary_admin_exports', exp.export_uid):
                        continue
                    removed = True
                    if exp.file_path and os.path.isfile(exp.file_path):
                        try:
                            os.remove(exp.file_path)
                        except OSError:
                            removed = False
                            summary.setdefault('failed_export_deletions', []).append(exp.export_uid)
                    if removed:
                        exp.deleted_at = now
                        summary['expired_exports_deleted'] += 1

            # 3. Prune raw analytics events older than policy days unless held
            ra_policy = policies.get('raw_analytics_events')
            ra_days = ra_policy.retention_days if ra_policy and ra_policy.retention_days else 90
            if _has_active_hold('raw_analytics_events'):
                summary['skipped_due_to_legal_hold'].append('raw_analytics_events')
            else:
                cutoff = now - timedelta(days=ra_days)
                deleted = AnalyticsEvent.query.filter(AnalyticsEvent.created_at < cutoff).delete(synchronize_session=False)
                summary['raw_analytics_deleted'] = int(deleted or 0)

            # 4. Mark expired backups while NEVER deleting the sole remaining recoverable backup
            if _has_active_hold('backups'):
                summary['skipped_due_to_legal_hold'].append('backups')
            else:
                active_backups = BackupRecord.query.filter_by(status='active').order_by(BackupRecord.created_at.asc()).all()
                remaining = len(active_backups)
                for b in active_backups:
                    exp_dt = _utc(b.expires_at)
                    if exp_dt and exp_dt <= now:
                        if remaining <= 1:
                            summary['protected_sole_backup'] = True
                            break
                        b.status = 'expired'
                        b.deleted_at = now
                        remaining -= 1
                        summary['expired_backups_marked'] += 1

            # NOTE: AdminAuditLogs (2yr floor), SupportAccessRecords (2yr floor),
            # Payment/Tax Accounting Records, and Subscriptions are intentionally NEVER purged by routine cleanup.
            run.status = 'completed'
            run.summary_json = json.dumps(summary)
            run.completed_at = datetime.now(timezone.utc)
            db.session.commit()

            log_audit(
                'RETENTION_CLEANUP_EXECUTED',
                actor_email=triggered_by,
                resource_type='retention_cleanup',
                resource_id=run.run_uid,
                details=summary,
            )
            return {'success': True, 'run_uid': run.run_uid, 'status': run.status, 'summary': summary}
        except Exception as exc:
            db.session.rollback()
            run.status = 'failed'
            run.error_message = str(exc)[:480]
            run.summary_json = json.dumps(summary)
            run.completed_at = datetime.now(timezone.utc)
            db.session.add(run)
            db.session.commit()
            return {'success': False, 'run_uid': run.run_uid, 'status': 'failed', 'error': run.error_message}

    @staticmethod
    def reapply_deletions_after_restore() -> dict:
        """Reapply deleted-account tombstones after restoring an older backup without removing statutory records."""
        from db.models import (
            AdminPreference, AIBudgetPlan, Budget, FinancialAccount, FinancialConsent,
            MFARecoveryCode, PasswordResetToken, PromoRedemption, SyncLog, SyncedTransaction,
            Transaction, UserSession,
        )
        now = datetime.now(timezone.utc)
        tombstones = DeletedAccountTombstone.query.all()
        reapplied = 0
        for t in tombstones:
            user = User.query.filter_by(public_id=t.public_id).first()
            if not user:
                continue
            uid = user.id
            MFARecoveryCode.query.filter_by(user_id=uid).delete()
            UserSession.query.filter_by(user_id=uid).delete()
            PasswordResetToken.query.filter_by(user_id=uid).delete()
            AIBudgetPlan.query.filter_by(user_id=uid).delete()
            Budget.query.filter_by(user_id=uid).delete()
            SyncedTransaction.query.filter_by(user_id=uid).delete()
            SyncLog.query.filter_by(user_id=uid).delete()
            Transaction.query.filter_by(user_id=uid).delete()
            FinancialAccount.query.filter_by(user_id=uid).delete()
            FinancialConsent.query.filter_by(user_id=uid).delete()
            # Archive verified/refunded statutory payments anonymously before removing user-linked rows
            import hashlib
            anon_ref = hashlib.sha256(f'deleted:{t.public_id}'.encode('utf-8')).hexdigest()[:32]
            for p in Payment.query.filter(
                Payment.user_id == uid,
                Payment.status.in_(['verified', 'refunded', 'partially_refunded']),
            ).all():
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
            AuditLog.query.filter_by(user_id=uid).update({'user_id': None, 'actor_email': None})
            AdminPreference.query.filter_by(owner_user_id=uid).delete()
            PromoRedemption.query.filter_by(user_id=uid).update({'user_id': None})
            SupportAccessGrant.query.filter_by(target_user_id=uid).update({'target_user_id': None})
            SupportAccessGrant.query.filter_by(owner_user_id=uid).update({'owner_user_id': None})
            AnalyticsEvent.query.filter_by(user_id=uid).update({'user_id': None})
            UserSubscription.query.filter_by(user_id=uid).delete()
            Payment.query.filter_by(user_id=uid).delete()
            db.session.delete(user)
            t.reapplied_after_restore_at = now
            reapplied += 1
        db.session.commit()
        return {'success': True, 'tombstones_checked': len(tombstones), 'accounts_redeleted': reapplied}

    @staticmethod
    def _build_report_rows(report_type: str) -> tuple[list[str], list[list]]:
        if report_type == 'users':
            headers = ['public_id', 'username', 'email_verified', 'is_active', 'created_at', 'last_login']
            rows = [
                [u.public_id, u.username, u.email_verified, u.is_active,
                 u.created_at.isoformat() if u.created_at else '',
                 u.last_login.isoformat() if u.last_login else '']
                for u in User.query.order_by(User.created_at.desc()).all()
            ]
            return headers, rows
        if report_type == 'subscriptions':
            headers = ['subscription_id', 'plan_id', 'status', 'billing_cycle', 'payment_provider', 'renewal_date']
            rows = [
                [s.subscription_id, s.plan_id, s.status, s.billing_cycle, s.payment_provider,
                 s.renewal_date.isoformat() if s.renewal_date else '']
                for s in UserSubscription.query.order_by(UserSubscription.created_at.desc()).all()
            ]
            return headers, rows
        if report_type == 'payments':
            headers = ['payment_uid', 'invoice_number', 'plan_id', 'currency', 'amount_cents', 'discount_cents', 'refunded_cents', 'status', 'provider', 'created_at']
            rows = [
                [p.payment_uid, p.invoice_number, p.plan_id, p.currency, p.amount_cents,
                 p.discount_cents or 0, p.refunded_amount_cents or 0, p.status, p.provider,
                 p.created_at.isoformat() if p.created_at else '']
                for p in Payment.query.order_by(Payment.created_at.desc()).all()
            ]
            return headers, rows
        if report_type == 'revenue':
            headers = ['currency', 'plan_id', 'verified_count', 'gross_cents', 'refunded_cents', 'net_cents']
            from sqlalchemy import func
            agg = (
                db.session.query(
                    Payment.currency, Payment.plan_id,
                    func.count(Payment.id),
                    func.coalesce(func.sum(Payment.amount_cents), 0),
                    func.coalesce(func.sum(Payment.refunded_amount_cents), 0),
                )
                .filter(Payment.status.in_(['verified', 'refunded', 'partially_refunded']))
                .group_by(Payment.currency, Payment.plan_id)
                .all()
            )
            rows = [[c, pl, int(cnt), int(gr), int(rf), max(0, int(gr) - int(rf))] for c, pl, cnt, gr, rf in agg]
            return headers, rows
        if report_type == 'promos':
            headers = ['code', 'discount_type', 'discount_value', 'currency', 'total_redemptions', 'max_redemptions', 'is_active', 'expires_at']
            rows = [
                [p.code, p.discount_type, p.discount_value, p.currency, p.total_redemptions,
                 p.max_redemptions if p.max_redemptions is not None else 'unlimited',
                 p.is_active, p.expires_at.isoformat() if p.expires_at else '']
                for p in PromoCode.query.order_by(PromoCode.created_at.desc()).all()
            ]
            return headers, rows
        if report_type == 'campaigns':
            from db.models import AnnouncementCampaign
            headers = ['campaign_uid', 'title', 'status', 'target_segment', 'impressions', 'clicks', 'ctr_pct']
            rows = []
            for c in AnnouncementCampaign.query.order_by(AnnouncementCampaign.created_at.desc()).all():
                ctr = round((c.clicks / c.impressions * 100.0), 2) if c.impressions else 0.0
                rows.append([c.campaign_uid, c.title, c.status, c.target_segment, c.impressions, c.clicks, ctr])
            return headers, rows
        if report_type == 'analytics':
            from sqlalchemy import func
            headers = ['event_type', 'section', 'count']
            agg = (
                db.session.query(AnalyticsEvent.event_type, AnalyticsEvent.section, func.count(AnalyticsEvent.id))
                .group_by(AnalyticsEvent.event_type, AnalyticsEvent.section)
                .all()
            )
            rows = [[et, sec, int(cnt)] for et, sec, cnt in agg]
            return headers, rows
        if report_type == 'audit':
            headers = ['id', 'action', 'resource_type', 'resource_id', 'status', 'reason', 'request_id', 'created_at']
            rows = [
                [l.id, l.action, l.resource_type, l.resource_id, l.status or 'success',
                 l.reason or '', l.request_id or '', l.created_at.isoformat() if l.created_at else '']
                for l in AuditLog.query.order_by(AuditLog.created_at.desc()).limit(1000).all()
            ]
            return headers, rows
        raise ValueError('Unsupported report type.')

    @staticmethod
    def create_admin_export(report_type: str, file_format: str, admin_user: User) -> tuple[dict, int]:
        report_type = (report_type or '').strip().lower()
        file_format = (file_format or 'csv').strip().lower()
        if file_format not in ('csv', 'pdf'):
            return {'success': False, 'error': 'Format must be csv or pdf.'}, 400
        try:
            headers, rows = RetentionService._build_report_rows(report_type)
        except ValueError as exc:
            return {'success': False, 'error': str(exc)}, 400

        export_uid = f"exp_{secrets.token_hex(8)}"
        ext = file_format
        file_path = os.path.join(_export_dir(), f"{export_uid}_{report_type}.{ext}")

        if file_format == 'csv':
            with open(file_path, 'w', newline='', encoding='utf-8') as f:
                writer = csv.writer(f)
                writer.writerow(headers)
                for r in rows:
                    # Spreadsheet formula-injection defense
                    safe = [f"'{v}" if isinstance(v, str) and v and v[0] in ('=', '+', '-', '@', '\t', '\r') else v for v in r]
                    writer.writerow(safe)
        else:
            doc = SimpleDocTemplate(file_path, pagesize=landscape(A4), topMargin=24, bottomMargin=24, leftMargin=24, rightMargin=24)
            styles = getSampleStyleSheet()
            elems = [
                Paragraph(f"Rupees Finance Tracker — Owner Report: {report_type.title()}", styles['Title']),
                Paragraph(f"Generated: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')} · Expires in 24h · Strictly Confidential", styles['Normal']),
                Spacer(1, 12),
            ]
            data = [headers] + [[str(x)[:40] for x in r] for r in rows[:250]]
            tbl = Table(data, repeatRows=1)
            tbl.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#0F172A')),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                ('FONTSIZE', (0, 0), (-1, -1), 7.5),
                ('GRID', (0, 0), (-1, -1), 0.25, colors.HexColor('#CBD5E1')),
                ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#F8FAFC')]),
            ]))
            elems.append(tbl)
            doc.build(elems)

        ttl_hours = max(1, int(current_app.config.get('ADMIN_EXPORT_TTL_HOURS', 24)))
        now = datetime.now(timezone.utc)
        size_bytes = os.path.getsize(file_path)
        art = AdminExportArtifact(
            export_uid=export_uid,
            report_type=report_type,
            file_format=file_format,
            file_path=file_path,
            row_count=len(rows),
            size_bytes=size_bytes,
            created_by_email=admin_user.email,
            expires_at=now + timedelta(hours=ttl_hours),
        )
        db.session.add(art)
        db.session.commit()

        log_audit(
            'ADMIN_EXPORT_CREATED',
            user_id=admin_user.id, actor_email=admin_user.email,
            resource_type='admin_export', resource_id=export_uid,
            details={'report_type': report_type, 'format': file_format, 'row_count': len(rows)},
        )
        return {
            'success': True,
            'export': {
                'export_uid': art.export_uid,
                'report_type': art.report_type,
                'file_format': art.file_format,
                'row_count': art.row_count,
                'size_bytes': art.size_bytes,
                'expires_at': art.expires_at.isoformat(),
                'download_url': f'/api/admin/exports/{art.export_uid}/download',
            },
        }, 201
