"""Bank and UPI statement import service (.csv and .xlsx) with smart Indian auto-categorization."""
import csv
import hashlib
import io
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from openpyxl import load_workbook

from core.finance_tracker import GST_RATES, INDIAN_CATEGORIES, round_decimal, round_money, to_decimal
from db.database import db
from db.models import Transaction, User
from services.transaction_service import resolve_workspace

MAX_IMPORT_BYTES = 2 * 1024 * 1024  # 2 MB
MAX_IMPORT_ROWS = 1500
ALLOWED_EXTENSIONS = ('.csv', '.xlsx')

_VALID_INCOME_CATS = set(INDIAN_CATEGORIES['income'])
_VALID_EXPENSE_CATS = set(INDIAN_CATEGORIES['expense'])

_DATE_HEADERS = (
    'txn date', 'transaction date', 'value date', 'trans date', 'posting date',
    'date', 'txndate', 'dt',
)
_DESC_HEADERS = (
    'narration', 'particulars', 'description', 'transaction details', 'details',
    'remarks', 'merchant', 'merchant name', 'transaction remarks', 'note',
)
_DEBIT_HEADERS = (
    'withdrawal amt', 'withdrawal amt.', 'withdrawal', 'debit amount', 'debit amt',
    'debit', 'dr', 'amount debited', 'paid', 'outflow',
)
_CREDIT_HEADERS = (
    'deposit amt', 'deposit amt.', 'deposit', 'credit amount', 'credit amt',
    'credit', 'cr', 'amount credited', 'received', 'inflow',
)
_AMOUNT_HEADERS = ('amount', 'txn amount', 'transaction amount', 'amt')
_TYPE_HEADERS = ('dr/cr', 'cr/dr', 'type', 'txn type', 'transaction type', 'drcr')

_EXPENSE_RULES = [
    ('Dining Out', (
        'swiggy', 'zomato', 'dominos', 'mcdonald', 'kfc', 'burger king', 'starbucks',
        'cafe', 'coffee', 'chai', 'tea', 'restaurant', 'biryani', 'bakery', 'eatery',
        'haldiram', 'barbeque', 'pizza', 'dineout',
    )),
    ('Groceries', (
        'blinkit', 'zepto', 'instamart', 'bigbasket', 'dmart', 'd-mart', 'jiomart',
        'reliance fresh', 'more supermarket', 'spencer', 'kirana', 'grocery', 'groceries',
        'milk', 'dairy', 'mother dairy', 'amul', 'bbnow', 'dunzo',
    )),
    ('Transportation', (
        'uber', 'ola', 'rapido', 'metro', 'dmrc', 'bmrc', 'irctc', 'redbus', 'abhibus',
        'fastag', 'toll', 'parking', 'auto', 'cab', 'railway', 'train',
    )),
    ('Fuel', (
        'hpcl', 'bpcl', 'iocl', 'indianoil', 'indian oil', 'bharat petroleum',
        'hindustan petroleum', 'petrol', 'diesel', 'shell', 'nayara', 'fuel', 'cng',
    )),
    ('Electricity Bill', (
        'bescom', 'mseb', 'mahavitaran', 'tata power', 'adani electricity', 'cesc',
        'bses', 'torrent power', 'electricity', 'power bill', 'bijli',
    )),
    ('Mobile Recharge', (
        'jio', 'airtel', 'vodafone', 'vi ', 'bsnl', 'recharge', 'prepaid', 'postpaid',
    )),
    ('Internet Bill', (
        'act fibernet', 'jiofiber', 'airtel xstream', 'hathway', 'tikona', 'broadband',
        'wifi', 'internet',
    )),
    ('Gas Cylinder', (
        'indane', 'bharatgas', 'bharat gas', 'hp gas', 'mahanagar gas', 'igl', 'gas bill',
        'lpg', 'cylinder',
    )),
    ('Entertainment', (
        'netflix', 'spotify', 'hotstar', 'jiohotstar', 'prime video', 'youtube',
        'bookmyshow', 'pvr', 'inox', 'cinema', 'movie', 'gaming', 'playstation', 'steam',
    )),
    ('Shopping', (
        'amazon', 'flipkart', 'myntra', 'ajio', 'nykaa', 'meesho', 'decathlon',
        'croma', 'reliance digital', 'tatacliq', 'westside', 'zudio', 'mall',
    )),
    ('Medical Expenses', (
        'apollo', 'pharmeasy', '1mg', 'tata 1mg', 'netmeds', 'medplus', 'pharmacy',
        'chemist', 'hospital', 'clinic', 'diagnostic', 'pathology', 'doctor', 'medical',
    )),
    ('Mutual Fund SIP', (
        'zerodha', 'groww', 'kuvera', 'coin', 'paytm money', 'mutual fund', 'sip',
        'cams', 'kfintech', 'amc', 'iccl', 'nse', 'bse', 'cdsl',
    )),
    ('Rent/EMI', (
        'rent', 'nobroker', 'cred rent', 'house rent', 'emi', 'bajaj finserv', 'loan',
        'home loan', 'car loan', 'repayment',
    )),
    ('Travel', (
        'indigo', 'air india', 'vistara', 'akasa', 'spicejet', 'makemytrip', 'goibibo',
        'cleartrip', 'yatra', 'oyo', 'airbnb', 'hotel', 'flight', 'resort',
    )),
    ('Insurance Premium', (
        'lic', 'hdfc life', 'icici pru', 'sbi life', 'max life', 'policybazaar',
        'acko', 'digit', 'star health', 'insurance', 'premium',
    )),
    ('Subscription Services', (
        'google one', 'icloud', 'apple.com/bill', 'chatgpt', 'openai', 'adobe',
        'microsoft', 'canva', 'notion', 'subscription',
    )),
]

_INCOME_RULES = [
    ('Salary', ('salary', 'payroll', 'stipend', 'wages', 'sal cr')),
    ('Refunds', ('refund', 'reversal', 'cashback', 'chargeback', 'return')),
    ('Interest', ('interest', 'int.pd', 'int pd', 'int cr', 'sb int', 'fd int')),
    ('Dividends', ('dividend', 'div cr')),
    ('Freelance', ('freelance', 'consulting', 'upwork', 'fiverr', 'invoice')),
    ('Rental Income', ('rent received', 'rental')),
]


def _normalize_header(val) -> str:
    return re.sub(r'\s+', ' ', str(val or '').strip().lower())


def _normalize_desc(text: str) -> str:
    cleaned = re.sub(r'[\x00-\x1f\x7f]', ' ', str(text or '')).strip()
    if cleaned and cleaned[0] in ('=', '+', '-', '@'):
        cleaned = cleaned.lstrip('=+-@').strip()
    return re.sub(r'\s+', ' ', cleaned)[:500]


def _desc_key(text: str) -> str:
    return re.sub(r'[^a-z0-9]+', ' ', str(text or '').lower()).strip()[:120]


def _parse_date(val) -> str | None:
    if isinstance(val, datetime):
        return val.strftime('%Y-%m-%d')
    if isinstance(val, date):
        return val.strftime('%Y-%m-%d')
    s = str(val or '').strip()
    if not s:
        return None
    # Strip trailing time if present (e.g. "12/05/2026 14:22:01")
    s_date = s.split(' ')[0].strip() if re.match(r'^\d{1,4}[/-]\d{1,2}[/-]\d{1,4}\s+\d', s) else s
    for fmt in (
        '%Y-%m-%d', '%d/%m/%Y', '%d-%m-%Y', '%d/%m/%y', '%d-%m-%y',
        '%d %b %Y', '%d-%b-%Y', '%d %b %y', '%d-%b-%y', '%d %B %Y',
        '%m/%d/%Y', '%Y/%m/%d',
    ):
        try:
            return datetime.strptime(s_date, fmt).strftime('%Y-%m-%d')
        except ValueError:
            continue
    return None


def _parse_amount(val) -> Decimal | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float, Decimal)):
        try:
            d = round_decimal(Decimal(str(val)), 2)
            return d if d != 0 else None
        except InvalidOperation:
            return None
    s = str(val).strip()
    if not s or s in ('-', '--', 'nil', 'NIL', 'N/A', 'NA'):
        return None
    negative = False
    if s.startswith('(') and s.endswith(')'):
        negative = True
        s = s[1:-1].strip()
    s = re.sub(r'(?i)(rs\.?|inr|₹|\s|,)', '', s)
    if s.endswith('Dr') or s.endswith('DR'):
        s = s[:-2].strip()
    elif s.endswith('Cr') or s.endswith('CR'):
        s = s[:-2].strip()
    if not s:
        return None
    try:
        d = round_decimal(Decimal(s), 2)
        if negative and d > 0:
            d = -d
        return d if d != 0 else None
    except InvalidOperation:
        return None


def _read_raw_rows(filename: str, raw_bytes: bytes) -> list[list]:
    lower = (filename or '').lower()
    if lower.endswith('.csv'):
        text = None
        for enc in ('utf-8-sig', 'utf-8', 'latin-1'):
            try:
                text = raw_bytes.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        if text is None:
            raise ValueError('Unable to decode CSV file. Please export as UTF-8 CSV.')
        sample = text[:4096]
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=',;\t|')
        except csv.Error:
            dialect = csv.excel
        reader = csv.reader(io.StringIO(text), dialect)
        return [list(row) for row in reader if any(str(c or '').strip() for c in row)]

    if lower.endswith('.xlsx'):
        wb = load_workbook(io.BytesIO(raw_bytes), read_only=True, data_only=True)
        try:
            ws = wb.active
            rows = []
            for row in ws.iter_rows(values_only=True):
                vals = list(row)
                if any(v is not None and str(v).strip() for v in vals):
                    rows.append(vals)
                if len(rows) > MAX_IMPORT_ROWS + 30:
                    break
            return rows
        finally:
            wb.close()

    raise ValueError('Only .csv and .xlsx statement files are supported.')


def _match_header_index(headers: list[str], candidates: tuple[str, ...]) -> int | None:
    norm = [_normalize_header(h) for h in headers]
    for cand in candidates:
        for idx, h in enumerate(norm):
            if h == cand:
                return idx
    for cand in candidates:
        for idx, h in enumerate(norm):
            if cand in h and h:
                return idx
    return None


def _detect_header_and_map(raw_rows: list[list], user_map: dict | None = None) -> tuple[int, list[str], dict]:
    header_idx = 0
    best_score = -1
    for i, row in enumerate(raw_rows[:15]):
        norm_cells = [_normalize_header(c) for c in row]
        score = 0
        if any(any(d == c or d in c for d in _DATE_HEADERS) for c in norm_cells if c):
            score += 2
        if any(any(d == c or d in c for d in _DESC_HEADERS) for c in norm_cells if c):
            score += 2
        if any(any(d == c or d in c for d in _DEBIT_HEADERS + _CREDIT_HEADERS + _AMOUNT_HEADERS) for c in norm_cells if c):
            score += 2
        if score > best_score:
            best_score = score
            header_idx = i

    headers = [str(c or f'Column {idx + 1}').strip() for idx, c in enumerate(raw_rows[header_idx])]
    if user_map and isinstance(user_map, dict):
        col_map = {
            'date': user_map.get('date'),
            'description': user_map.get('description'),
            'debit': user_map.get('debit'),
            'credit': user_map.get('credit'),
            'amount': user_map.get('amount'),
            'type': user_map.get('type'),
        }
    else:
        col_map = {
            'date': _match_header_index(headers, _DATE_HEADERS),
            'description': _match_header_index(headers, _DESC_HEADERS),
            'debit': _match_header_index(headers, _DEBIT_HEADERS),
            'credit': _match_header_index(headers, _CREDIT_HEADERS),
            'amount': _match_header_index(headers, _AMOUNT_HEADERS),
            'type': _match_header_index(headers, _TYPE_HEADERS),
        }
    return header_idx, headers, col_map


def _build_user_merchant_memory(user: User) -> dict[str, tuple[str, str]]:
    """Learn narration -> (type, category) from the user's most recent transactions."""
    recent = (
        Transaction.query
        .filter_by(user_id=user.id)
        .order_by(Transaction.id.desc())
        .limit(500)
        .all()
    )
    memory: dict[str, tuple[str, str]] = {}
    for tx in recent:
        key = _desc_key(tx.description or '')
        if key and key not in memory:
            memory[key] = (tx.type, tx.category)
    return memory


def categorize_narration(description: str, tx_type: str, memory: dict[str, tuple[str, str]] | None = None) -> str:
    """Choose the best matching INDIAN_CATEGORIES label for a bank/UPI narration."""
    key = _desc_key(description)
    if memory and key in memory:
        mem_type, mem_cat = memory[key]
        if mem_type == tx_type:
            valid = _VALID_INCOME_CATS if tx_type == 'income' else _VALID_EXPENSE_CATS
            if mem_cat in valid:
                return mem_cat

    low = f" {str(description or '').lower()} "
    rules = _INCOME_RULES if tx_type == 'income' else _EXPENSE_RULES
    for category, keywords in rules:
        if any(kw in low for kw in keywords):
            return category
    return 'Other Income' if tx_type == 'income' else 'Other Expenses'


def _build_fingerprint(date_str: str, tx_type: str, amount_dec: Decimal, description: str, occ: int) -> str:
    raw = f"{date_str}|{tx_type}|{amount_dec:.2f}|{_desc_key(description)}|{occ}"
    return 'imp_' + hashlib.sha256(raw.encode('utf-8')).hexdigest()[:24]


def preview_statement(filename: str, raw_bytes: bytes, user: User, column_map: dict | None = None) -> dict:
    """Parse uploaded CSV/XLSX bank statement in memory and return preview rows + duplicate flags."""
    if not filename or not filename.lower().endswith(ALLOWED_EXTENSIONS):
        return {'success': False, 'error': 'Please upload a .csv or .xlsx bank/UPI statement.'}
    if not raw_bytes or len(raw_bytes) > MAX_IMPORT_BYTES:
        return {'success': False, 'error': 'File must be between 1 byte and 2 MB.'}

    try:
        raw_rows = _read_raw_rows(filename, raw_bytes)
    except ValueError as exc:
        return {'success': False, 'error': str(exc)}
    except Exception:
        return {'success': False, 'error': 'Could not read this file. Please check that it is a valid CSV or Excel (.xlsx) statement.'}

    if len(raw_rows) < 2:
        return {'success': False, 'error': 'The uploaded file does not contain any transaction rows.'}

    header_idx, headers, col_map = _detect_header_and_map(raw_rows, column_map)
    date_col = col_map.get('date')
    desc_col = col_map.get('description')
    debit_col = col_map.get('debit')
    credit_col = col_map.get('credit')
    amount_col = col_map.get('amount')
    type_col = col_map.get('type')

    if date_col is None or (debit_col is None and credit_col is None and amount_col is None):
        return {
            'success': False,
            'needs_mapping': True,
            'detected_headers': headers,
            'column_map': col_map,
            'error': 'Could not auto-detect Date and Amount columns. Please select the matching columns.',
        }

    ws = resolve_workspace()
    existing_txs = Transaction.query.filter_by(user_id=user.id, workspace_type=ws).all()
    existing_req_ids = {t.client_request_id for t in existing_txs if t.client_request_id}
    existing_tuples = {
        (t.date, t.type, f"{round_decimal(to_decimal(t.amount), 2):.2f}", _desc_key(t.description or ''))
        for t in existing_txs
    }
    memory = _build_user_merchant_memory(user)

    occ_counter: dict[tuple, int] = {}
    parsed_rows = []
    skipped_unparseable = 0

    for row in raw_rows[header_idx + 1:]:
        if len(parsed_rows) >= MAX_IMPORT_ROWS:
            break
        date_val = row[date_col] if date_col < len(row) else None
        parsed_date = _parse_date(date_val)
        if not parsed_date:
            skipped_unparseable += 1
            continue

        desc_raw = row[desc_col] if (desc_col is not None and desc_col < len(row)) else ''
        description = _normalize_desc(desc_raw) or 'Bank Transaction'

        tx_type = None
        amount_dec = None

        debit_amt = _parse_amount(row[debit_col]) if (debit_col is not None and debit_col < len(row)) else None
        credit_amt = _parse_amount(row[credit_col]) if (credit_col is not None and credit_col < len(row)) else None

        if debit_amt is not None and debit_amt > 0:
            tx_type = 'expense'
            amount_dec = debit_amt
        elif credit_amt is not None and credit_amt > 0:
            tx_type = 'income'
            amount_dec = credit_amt
        elif amount_col is not None and amount_col < len(row):
            raw_amt = _parse_amount(row[amount_col])
            if raw_amt is not None:
                type_str = str(row[type_col] if (type_col is not None and type_col < len(row)) else '').strip().lower()
                if type_str in ('cr', 'credit', 'c', 'in', 'deposit') or ('cr' in type_str and 'dr' not in type_str):
                    tx_type = 'income'
                    amount_dec = abs(raw_amt)
                elif type_str in ('dr', 'debit', 'd', 'out', 'withdrawal') or ('dr' in type_str and 'cr' not in type_str):
                    tx_type = 'expense'
                    amount_dec = abs(raw_amt)
                elif raw_amt < 0:
                    tx_type = 'expense'
                    amount_dec = abs(raw_amt)
                else:
                    tx_type = 'income'
                    amount_dec = raw_amt

        if not tx_type or amount_dec is None or amount_dec <= 0:
            skipped_unparseable += 1
            continue

        base_tuple = (parsed_date, tx_type, f"{amount_dec:.2f}", _desc_key(description))
        occ = occ_counter.get(base_tuple, 0) + 1
        occ_counter[base_tuple] = occ

        fingerprint = _build_fingerprint(parsed_date, tx_type, amount_dec, description, occ)
        is_duplicate = (fingerprint in existing_req_ids) or (base_tuple in existing_tuples)

        category = categorize_narration(description, tx_type, memory=memory)
        parsed_rows.append({
            'date': parsed_date,
            'description': description,
            'type': tx_type,
            'amount': round_money(amount_dec, 2),
            'category': category,
            'is_duplicate': is_duplicate,
            'client_request_id': fingerprint,
        })

    if not parsed_rows:
        return {
            'success': False,
            'needs_mapping': True,
            'detected_headers': headers,
            'column_map': col_map,
            'error': 'No valid transaction rows were found. Check the column mapping and try again.',
        }

    new_count = sum(1 for r in parsed_rows if not r['is_duplicate'])
    dup_count = len(parsed_rows) - new_count

    return {
        'success': True,
        'rows': parsed_rows,
        'detected_headers': headers,
        'column_map': col_map,
        'categories': INDIAN_CATEGORIES,
        'summary': {
            'total': len(parsed_rows),
            'new': new_count,
            'duplicates': dup_count,
            'ignored_rows': skipped_unparseable,
        },
    }


def commit_statement_rows(rows: list, user: User) -> dict:
    """Validate and atomically insert confirmed statement rows for the authenticated user."""
    if not isinstance(rows, list) or not rows:
        return {'success': False, 'error': 'No transactions selected for import.'}
    if len(rows) > MAX_IMPORT_ROWS:
        return {'success': False, 'error': f'Cannot import more than {MAX_IMPORT_ROWS} rows at once.'}

    ws = resolve_workspace()
    existing_req_ids = {
        t.client_request_id
        for t in Transaction.query.filter_by(user_id=user.id, workspace_type=ws).with_entities(Transaction.client_request_id).all()
        if t.client_request_id
    }

    imported = 0
    skipped = 0
    to_insert: list[Transaction] = []

    try:
        for item in rows:
            if not isinstance(item, dict):
                skipped += 1
                continue
            tx_type = item.get('type')
            if tx_type not in ('income', 'expense'):
                return {'success': False, 'error': 'Invalid transaction type in import batch.'}

            try:
                amount_dec = round_decimal(to_decimal(item.get('amount', '')), 2)
                parsed_date = datetime.strptime(str(item.get('date') or '').strip()[:10], '%Y-%m-%d')
            except (ValueError, InvalidOperation):
                return {'success': False, 'error': 'Invalid amount or date format in import batch.'}

            if amount_dec <= 0:
                return {'success': False, 'error': 'All imported amounts must be greater than zero.'}

            category = str(item.get('category') or '').strip()[:64]
            valid_cats = _VALID_INCOME_CATS if tx_type == 'income' else _VALID_EXPENSE_CATS
            if category not in valid_cats:
                category = 'Other Income' if tx_type == 'income' else 'Other Expenses'

            description = _normalize_desc(item.get('description') or 'Bank Transaction')
            client_req_id = str(item.get('client_request_id') or '').strip()[:64] or None
            if client_req_id and client_req_id in existing_req_ids:
                skipped += 1
                continue
            if client_req_id:
                existing_req_ids.add(client_req_id)

            gst_amount = None
            gst_rate = None
            if tx_type == 'expense':
                rate = Decimal(str(GST_RATES.get(category, GST_RATES['default'])))
                if rate > 0:
                    gst_rate = float(rate)
                    gst_amount = float(round_decimal((amount_dec * rate) / Decimal('100'), 2))

            to_insert.append(Transaction(
                user_id=user.id,
                type=tx_type,
                amount=float(amount_dec),
                category=category,
                date=parsed_date.strftime('%Y-%m-%d'),
                description=description,
                month=parsed_date.strftime('%Y-%m'),
                year=parsed_date.strftime('%Y'),
                currency='INR',
                gst_amount=gst_amount,
                gst_rate=gst_rate,
                source='statement_import',
                workspace_type=ws,
                client_request_id=client_req_id,
            ))
            imported += 1

        if to_insert:
            db.session.add_all(to_insert)
            db.session.commit()

        return {
            'success': True,
            'imported_count': imported,
            'skipped_count': skipped,
        }
    except Exception:
        db.session.rollback()
        return {'success': False, 'error': 'Unable to import transactions right now.'}
