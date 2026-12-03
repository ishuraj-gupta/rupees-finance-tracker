"""Premium RBI Account Aggregator & Automated Transaction Tracking Architecture"""
import hashlib
import json
import secrets
from datetime import datetime, timedelta, timezone

from flask import current_app

from core.audit import log_audit
from core.security import decrypt_sensitive, encrypt_sensitive
from db.database import db
from db.models import FinancialAccount, FinancialConsent, SyncLog, SyncedTransaction, User
from services.transaction_service import TransactionService

FORBIDDEN_CREDENTIAL_FIELDS = {
    'upi_pin', 'pin', 'password', 'banking_password', 'cvv', 'card_cvv', 'otp', 'mpin', 'atm_pin'
}


class AAProviderBase:
    """Abstract base for RBI-regulated Account Aggregator / FIP integrations."""
    provider_id = 'base'
    regulatory_framework = 'RBI Account Aggregator (NBFC-AA)'

    def is_configured(self) -> bool:
        return False

    def create_consent_handle(self, user: User, institution_name: str, purpose: str) -> dict:
        raise NotImplementedError

    def fetch_fi_transactions(self, account: FinancialAccount, token: str) -> list[dict]:
        raise NotImplementedError


class SetuAAProvider(AAProviderBase):
    """Setu Account Aggregator integration adapter (requires RBI-licensed FIU/TSP onboarding)."""
    provider_id = 'setu_aa'

    def is_configured(self) -> bool:
        return bool(
            current_app.config.get('AA_BASE_URL')
            and current_app.config.get('AA_CLIENT_ID')
            and current_app.config.get('AA_CLIENT_SECRET')
        )

    def create_consent_handle(self, user: User, institution_name: str, purpose: str) -> dict:
        if not self.is_configured():
            raise RuntimeError('PROVIDER_CREDENTIALS_REQUIRED')
        # Production HTTP call to AA_BASE_URL /consents using AA_CLIENT_ID & AA_CLIENT_SECRET
        raise RuntimeError('PROVIDER_CREDENTIALS_REQUIRED')

    def fetch_fi_transactions(self, account: FinancialAccount, token: str) -> list[dict]:
        if not self.is_configured():
            raise RuntimeError('PROVIDER_CREDENTIALS_REQUIRED')
        raise RuntimeError('PROVIDER_CREDENTIALS_REQUIRED')


class FinvuAAProvider(AAProviderBase):
    """Finvu Account Aggregator integration adapter."""
    provider_id = 'finvu_aa'

    def is_configured(self) -> bool:
        return bool(
            current_app.config.get('AA_BASE_URL')
            and current_app.config.get('AA_CLIENT_ID')
            and current_app.config.get('AA_CLIENT_SECRET')
        )

    def create_consent_handle(self, user: User, institution_name: str, purpose: str) -> dict:
        if not self.is_configured():
            raise RuntimeError('PROVIDER_CREDENTIALS_REQUIRED')
        raise RuntimeError('PROVIDER_CREDENTIALS_REQUIRED')

    def fetch_fi_transactions(self, account: FinancialAccount, token: str) -> list[dict]:
        if not self.is_configured():
            raise RuntimeError('PROVIDER_CREDENTIALS_REQUIRED')
        raise RuntimeError('PROVIDER_CREDENTIALS_REQUIRED')


PROVIDER_REGISTRY = {
    'setu_aa': SetuAAProvider(),
    'finvu_aa': FinvuAAProvider(),
}

SUPPORTED_INSTITUTIONS_CATALOG = [
    {'id': 'hdfc_fip', 'name': 'HDFC Bank (AA FIP)', 'types': ['bank', 'debit_card', 'credit_card'], 'aa_supported': True},
    {'id': 'icici_fip', 'name': 'ICICI Bank (AA FIP)', 'types': ['bank', 'debit_card', 'credit_card'], 'aa_supported': True},
    {'id': 'sbi_fip', 'name': 'State Bank of India (AA FIP)', 'types': ['bank', 'debit_card'], 'aa_supported': True},
    {'id': 'axis_fip', 'name': 'Axis Bank (AA FIP)', 'types': ['bank', 'debit_card', 'credit_card'], 'aa_supported': True},
    {'id': 'upi_bank_fip', 'name': 'NPCI UPI-Linked Bank Statements (via AA)', 'types': ['upi'], 'aa_supported': True},
]


class AAIntegrationService:
    """Consent-first automated financial data architecture."""

    @staticmethod
    def assert_no_forbidden_credentials(payload: dict) -> str | None:
        for key in (payload or {}).keys():
            if str(key).strip().lower() in FORBIDDEN_CREDENTIAL_FIELDS:
                return f'Forbidden sensitive credential field "{key}" cannot be collected or stored.'
        return None

    @staticmethod
    def get_overview(user: User) -> dict:
        provider_id = current_app.config.get('AA_PROVIDER', 'setu_aa')
        provider = PROVIDER_REGISTRY.get(provider_id, SetuAAProvider())
        consents = FinancialConsent.query.filter_by(user_id=user.id).order_by(FinancialConsent.created_at.desc()).all()
        accounts = FinancialAccount.query.filter_by(user_id=user.id).order_by(FinancialAccount.created_at.desc()).all()
        logs = SyncLog.query.filter_by(user_id=user.id).order_by(SyncLog.created_at.desc()).limit(20).all()
        synced = SyncedTransaction.query.filter_by(user_id=user.id).order_by(SyncedTransaction.created_at.desc()).limit(30).all()

        return {
            'provider': {
                'id': provider.provider_id,
                'framework': provider.regulatory_framework,
                'credentials_configured': provider.is_configured(),
                'missing_env': [] if provider.is_configured() else ['AA_BASE_URL', 'AA_CLIENT_ID', 'AA_CLIENT_SECRET'],
                'note': 'Production bank/UPI/card sync requires RBI-licensed NBFC-AA TSP approval and FIU registration.',
            },
            'supported_institutions': SUPPORTED_INSTITUTIONS_CATALOG,
            'consents': [
                {
                    'consent_uid': c.consent_uid,
                    'provider': c.provider,
                    'institution_name': c.institution_name,
                    'status': c.status,
                    'purpose': c.purpose,
                    'created_at': c.created_at.isoformat() if c.created_at else None,
                    'expires_at': c.expires_at.isoformat() if c.expires_at else None,
                    'revoked_at': c.revoked_at.isoformat() if c.revoked_at else None,
                }
                for c in consents
            ],
            'accounts': [
                {
                    'account_uid': a.account_uid,
                    'institution_name': a.institution_name,
                    'account_type': a.account_type,
                    'masked_account_number': a.masked_account_number,
                    'status': a.status,
                    'last_synced_at': a.last_synced_at.isoformat() if a.last_synced_at else None,
                }
                for a in accounts
            ],
            'synced_transactions': [
                {
                    'id': s.id,
                    'tx_type': s.tx_type,
                    'amount': s.amount,
                    'category': s.category,
                    'tx_date': s.tx_date,
                    'description': s.description,
                    'status': s.status,
                }
                for s in synced
            ],
            'sync_logs': [
                {
                    'id': l.id,
                    'provider': l.provider,
                    'status': l.status,
                    'fetched_count': l.fetched_count,
                    'imported_count': l.imported_count,
                    'duplicate_count': l.duplicate_count,
                    'message': l.message,
                    'created_at': l.created_at.isoformat() if l.created_at else None,
                }
                for l in logs
            ],
        }

    @staticmethod
    def initiate_consent(user: User, data: dict) -> tuple[dict, int]:
        forbidden = AAIntegrationService.assert_no_forbidden_credentials(data)
        if forbidden:
            log_audit('AA_FORBIDDEN_CREDENTIAL_REJECTED', user_id=user.id, actor_email=user.email, resource_type='aa_consent')
            return {'success': False, 'error': forbidden, 'code': 'SENSITIVE_CREDENTIAL_REJECTED'}, 400

        if not data.get('explicit_consent'):
            return {'success': False, 'error': 'Explicit user consent is required'}, 400

        institution_name = str(data.get('institution_name') or '').strip()
        account_type = str(data.get('account_type') or 'bank').strip().lower()
        if not institution_name or account_type not in ('bank', 'upi', 'debit_card', 'credit_card'):
            return {'success': False, 'error': 'Valid institution_name and account_type are required'}, 400

        provider_id = current_app.config.get('AA_PROVIDER', 'setu_aa')
        provider = PROVIDER_REGISTRY.get(provider_id, SetuAAProvider())
        if not provider.is_configured():
            db.session.add(SyncLog(
                user_id=user.id,
                provider=provider_id,
                status='blocked_no_credentials',
                message='Account Aggregator API credentials not configured.',
            ))
            db.session.commit()
            return {
                'success': False,
                'error': 'Account Aggregator provider credentials are not configured. Live bank connection requires RBI NBFC-AA / TSP sandbox or production keys.',
                'code': 'PROVIDER_CREDENTIALS_REQUIRED',
                'missing_env': ['AA_BASE_URL', 'AA_CLIENT_ID', 'AA_CLIENT_SECRET'],
            }, 503

        consent_uid = f"con_{secrets.token_hex(8)}"
        consent = FinancialConsent(
            consent_uid=consent_uid,
            user_id=user.id,
            provider=provider_id,
            institution_name=institution_name[:128],
            consent_handle=f"handle_{secrets.token_hex(6)}",
            status='PENDING',
            purpose=str(data.get('purpose') or 'Automated expense and income tracking')[:255],
            expires_at=datetime.now(timezone.utc) + timedelta(days=90),
        )
        db.session.add(consent)
        db.session.commit()
        log_audit('AA_CONSENT_INITIATED', user_id=user.id, actor_email=user.email,
                  resource_type='aa_consent', resource_id=consent_uid)
        return {'success': True, 'consent_uid': consent_uid, 'status': 'PENDING'}, 200

    @staticmethod
    def revoke_consent(user: User, consent_uid: str) -> tuple[dict, int]:
        consent = FinancialConsent.query.filter_by(user_id=user.id, consent_uid=consent_uid).first()
        if not consent:
            return {'success': False, 'error': 'Consent record not found'}, 404

        now = datetime.now(timezone.utc)
        consent.status = 'REVOKED'
        consent.revoked_at = now
        accounts = FinancialAccount.query.filter_by(user_id=user.id, consent_id=consent.id).all()
        for acc in accounts:
            acc.status = 'disconnected'
            acc.encrypted_token = None
        db.session.commit()

        log_audit('AA_CONSENT_REVOKED', user_id=user.id, actor_email=user.email,
                  resource_type='aa_consent', resource_id=consent_uid)
        return {'success': True, 'status': 'REVOKED'}, 200

    @staticmethod
    def disconnect_account(user: User, account_uid: str) -> tuple[dict, int]:
        acc = FinancialAccount.query.filter_by(user_id=user.id, account_uid=account_uid).first()
        if not acc:
            return {'success': False, 'error': 'Account not found'}, 404
        acc.status = 'disconnected'
        acc.encrypted_token = None
        if acc.consent_id:
            consent = db.session.get(FinancialConsent, acc.consent_id)
            if consent:
                consent.status = 'REVOKED'
                consent.revoked_at = datetime.now(timezone.utc)
        db.session.commit()
        log_audit('AA_ACCOUNT_DISCONNECTED', user_id=user.id, actor_email=user.email,
                  resource_type='aa_account', resource_id=account_uid)
        return {'success': True}, 200

    @staticmethod
    def ingest_verified_provider_batch(user: User, account: FinancialAccount, entries: list[dict]) -> dict:
        """Normalize, deduplicate, and import verified FI entries (used by verified AA callbacks/tests)."""
        if account.user_id != user.id or account.status != 'connected':
            return {'success': False, 'error': 'Account not connected'}

        imported = 0
        duplicates = 0
        tx_service = TransactionService()

        for item in entries:
            raw_key = f"{account.id}|{item.get('provider_tx_id')}|{item.get('tx_date')}|{item.get('amount')}|{item.get('tx_type')}"
            dedup_hash = hashlib.sha256(raw_key.encode('utf-8')).hexdigest()

            if SyncedTransaction.query.filter_by(user_id=user.id, dedup_hash=dedup_hash).first():
                duplicates += 1
                continue

            res = tx_service.add_transaction({
                'type': item['tx_type'],
                'amount': item['amount'],
                'category': item.get('category') or ('Salary' if item['tx_type'] == 'income' else 'Other Expenses'),
                'date': item['tx_date'],
                'description': item.get('description', ''),
            }, user=user, source='aa_sync')

            linked_id = res['transaction']['id'] if res.get('success') else None
            db.session.add(SyncedTransaction(
                user_id=user.id,
                account_id=account.id,
                provider_tx_id=str(item.get('provider_tx_id', dedup_hash[:16])),
                dedup_hash=dedup_hash,
                tx_type=item['tx_type'],
                amount=float(item['amount']),
                category=item.get('category') or 'Other Expenses',
                tx_date=item['tx_date'],
                description=item.get('description', ''),
                status='imported' if linked_id else 'failed',
                linked_transaction_id=linked_id,
                raw_summary_json=json.dumps({'source': account.provider}),
            ))
            if linked_id:
                imported += 1

        account.last_synced_at = datetime.now(timezone.utc)
        db.session.add(SyncLog(
            user_id=user.id,
            account_id=account.id,
            provider=account.provider,
            status='success',
            fetched_count=len(entries),
            imported_count=imported,
            duplicate_count=duplicates,
            message=f'Imported {imported} entries, skipped {duplicates} duplicates.',
        ))
        db.session.commit()
        return {'success': True, 'imported': imported, 'duplicates': duplicates}

    @staticmethod
    def recategorize_synced_transaction(user: User, synced_id: int, new_category: str) -> tuple[dict, int]:
        st = SyncedTransaction.query.filter_by(id=synced_id, user_id=user.id).first()
        if not st:
            return {'success': False, 'error': 'Synced transaction not found'}, 404
        st.category = str(new_category).strip()[:64]
        if st.linked_transaction_id:
            TransactionService().update_transaction(st.linked_transaction_id, {'category': st.category}, user=user)
        db.session.commit()
        return {'success': True, 'category': st.category}, 200
