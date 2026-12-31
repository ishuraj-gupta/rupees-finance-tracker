"""Transaction API endpoints"""
from flask import Blueprint, jsonify, request

from core.security import csrf_protect, get_json_dict, rate_limit
from services.entitlement_service import require_feature
from services.transaction_service import TransactionService

transactions_bp = Blueprint('transactions', __name__)
transaction_service = TransactionService()


@transactions_bp.route('/transaction', methods=['POST'])
@require_feature('transaction_management', 'free')
@csrf_protect
@rate_limit(120, 60, 'tx_write')
def api_add_transaction():
    data = get_json_dict()
    result = transaction_service.add_transaction(data)
    return jsonify(result), (200 if result.get('success') else 400)


@transactions_bp.route('/transaction/<int:transaction_id>', methods=['PUT'])
@require_feature('transaction_management', 'free')
@csrf_protect
@rate_limit(120, 60, 'tx_write')
def api_update_transaction(transaction_id):
    data = get_json_dict()
    result = transaction_service.update_transaction(transaction_id, data)
    status = 200 if result.get('success') else (404 if result.get('error') == 'Transaction not found' else 400)
    return jsonify(result), status


@transactions_bp.route('/transaction/<int:transaction_id>', methods=['DELETE'])
@require_feature('transaction_management', 'free')
@csrf_protect
@rate_limit(120, 60, 'tx_write')
def api_delete_transaction(transaction_id):
    result = transaction_service.delete_transaction(transaction_id)
    return jsonify(result), (200 if result.get('success') else 404)


@transactions_bp.route('/transactions', methods=['GET'])
@require_feature('transaction_management', 'free')
def api_get_transactions():
    try:
        from services.recurring_service import RecurringService
        RecurringService.process_due_rules()
    except Exception:
        pass
    filters = {
        'type': request.args.get('type'),
        'month': request.args.get('month'),
        'year': request.args.get('year'),
        'category': request.args.get('category'),
        'start_date': request.args.get('start_date'),
        'end_date': request.args.get('end_date'),
        'search': request.args.get('search'),
    }
    raw_limit = request.args.get('limit')
    raw_offset = request.args.get('offset')
    try:
        limit = int(raw_limit) if raw_limit not in (None, '') else None
        offset = int(raw_offset) if raw_offset not in (None, '') else 0
    except ValueError:
        return jsonify({'success': False, 'error': 'Invalid pagination parameters'}), 400
    if (limit is not None and limit <= 0) or offset < 0:
        return jsonify({'success': False, 'error': 'Pagination parameters must be non-negative and limit must be greater than zero'}), 400

    result = transaction_service.get_transactions_paginated(filters=filters, limit=limit, offset=offset)
    return jsonify(result)


@transactions_bp.route('/export', methods=['GET'])
@require_feature('transaction_management', 'free')
@rate_limit(20, 60, 'json_export')
def api_export():
    return jsonify(transaction_service.export_data())


def _safe_excel_text(value) -> str:
    """Neutralize spreadsheet formula injection while preserving empty values cleanly."""
    s = '' if value is None else str(value)
    if s and s[0] in ('=', '+', '-', '@', '\t', '\r'):
        return "'" + s
    return s


@transactions_bp.route('/export/excel', methods=['GET'])
@require_feature('transaction_management', 'free')
@rate_limit(20, 60, 'excel_export')
def api_export_excel():
    """Generate a professionally formatted, user-scoped .xlsx workbook for transactions."""
    from datetime import datetime, timedelta, timezone
    from decimal import Decimal
    from io import BytesIO
    from flask import Response
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.table import Table, TableStyleInfo
    from core.finance_tracker import round_decimal, to_decimal

    filters = {
        'type': request.args.get('type'),
        'month': request.args.get('month'),
        'year': request.args.get('year'),
        'category': request.args.get('category'),
        'start_date': request.args.get('start_date'),
        'end_date': request.args.get('end_date'),
        'search': request.args.get('search'),
    }
    transactions = transaction_service.get_transactions(filters=filters if any(filters.values()) else None)

    wb = Workbook()
    ws = wb.active
    ws.title = 'Transactions'

    headers = ['Date', 'Description', 'Category', 'Type', 'Amount (₹)']
    ws.append(headers)

    header_fill = PatternFill(start_color='111827', end_color='111827', fill_type='solid')
    header_font = Font(name='Calibri', size=11, bold=True, color='FFFFFF')
    body_font = Font(name='Calibri', size=10, color='111827')
    income_font = Font(name='Calibri', size=10, bold=False, color='166534')
    expense_font = Font(name='Calibri', size=10, bold=False, color='991B1B')
    zebra_fill = PatternFill(start_color='F8FAFC', end_color='F8FAFC', fill_type='solid')
    thin_side = Side(border_style='thin', color='E2E8F0')
    cell_border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

    for col_idx in range(1, len(headers) + 1):
        c = ws.cell(row=1, column=col_idx)
        c.fill = header_fill
        c.font = header_font
        c.border = cell_border
        c.alignment = Alignment(horizontal='right' if col_idx == 5 else 'left', vertical='center')
    ws.row_dimensions[1].height = 24

    total_income = Decimal('0')
    total_expense = Decimal('0')

    for idx, tx in enumerate(transactions, start=2):
        raw_date = str(tx.get('date') or '')[:10]
        try:
            date_val = datetime.strptime(raw_date, '%Y-%m-%d').date()
        except ValueError:
            date_val = _safe_excel_text(raw_date)

        desc_val = _safe_excel_text(tx.get('description') or '')
        cat_val = _safe_excel_text(tx.get('category') or '')
        tx_type_raw = (tx.get('type') or '').strip().lower()
        type_val = 'Income' if tx_type_raw == 'income' else 'Expense'
        amt_dec = round_decimal(to_decimal(tx.get('amount', 0)), 2)

        if tx_type_raw == 'income':
            total_income += amt_dec
        else:
            total_expense += amt_dec

        ws.cell(row=idx, column=1, value=date_val)
        ws.cell(row=idx, column=2, value=desc_val)
        ws.cell(row=idx, column=3, value=cat_val)
        ws.cell(row=idx, column=4, value=type_val)
        ws.cell(row=idx, column=5, value=float(amt_dec))

        is_zebra = idx % 2 == 1
        for col_idx in range(1, 6):
            cell = ws.cell(row=idx, column=col_idx)
            cell.border = cell_border
            if is_zebra:
                cell.fill = zebra_fill
            if col_idx == 1:
                cell.font = body_font
                cell.number_format = 'yyyy-mm-dd'
                cell.alignment = Alignment(horizontal='left', vertical='center')
            elif col_idx == 5:
                cell.font = income_font if tx_type_raw == 'income' else expense_font
                cell.number_format = '₹#,##,##0.00;[Red]-₹#,##,##0.00'
                cell.alignment = Alignment(horizontal='right', vertical='center')
            else:
                cell.font = body_font
                cell.alignment = Alignment(horizontal='left', vertical='center')
        ws.row_dimensions[idx].height = 20

    last_row = max(1, len(transactions) + 1)
    ws.freeze_panes = 'A2'
    ws.auto_filter.ref = f'A1:E{last_row}'

    if len(transactions) > 0:
        tbl = Table(displayName='TransactionsTable', ref=f'A1:E{last_row}')
        tbl.tableStyleInfo = TableStyleInfo(
            name='TableStyleMedium2',
            showFirstColumn=False,
            showLastColumn=False,
            showRowStripes=True,
            showColumnStripes=False,
        )
        ws.add_table(tbl)

    col_widths = [14, 38, 22, 12, 18]
    for idx, width in enumerate(col_widths, start=1):
        ws.column_dimensions[get_column_letter(idx)].width = width

    # Clean separate Summary sheet (keeps Transactions table sortable/filterable)
    summary_ws = wb.create_sheet(title='Summary')
    summary_rows = [
        ('Metric', 'Value'),
        ('Total Income', float(round_decimal(total_income, 2))),
        ('Total Expenses', float(round_decimal(total_expense, 2))),
        ('Net Cash Flow', float(round_decimal(total_income - total_expense, 2))),
        ('Number of Transactions', len(transactions)),
    ]
    for r_idx, (label, val) in enumerate(summary_rows, start=1):
        c1 = summary_ws.cell(row=r_idx, column=1, value=label)
        c2 = summary_ws.cell(row=r_idx, column=2, value=val)
        c1.border = cell_border
        c2.border = cell_border
        if r_idx == 1:
            c1.fill = header_fill
            c2.fill = header_fill
            c1.font = header_font
            c2.font = header_font
            c2.alignment = Alignment(horizontal='right', vertical='center')
        else:
            c1.font = Font(name='Calibri', size=11, bold=True, color='111827')
            c2.font = Font(name='Calibri', size=11, bold=(r_idx == 4), color='111827')
            c2.alignment = Alignment(horizontal='right', vertical='center')
            c2.number_format = '#,##0' if r_idx == 5 else '₹#,##,##0.00;[Red]-₹#,##,##0.00'
        summary_ws.row_dimensions[r_idx].height = 22
    summary_ws.column_dimensions['A'].width = 26
    summary_ws.column_dimensions['B'].width = 20

    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)

    ist = timezone(timedelta(hours=5, minutes=30))
    today_str = datetime.now(ist).strftime('%Y-%m-%d')
    filename = f'Rupees_Finance_Transactions_{today_str}.xlsx'
    resp = Response(
        buf.getvalue(),
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )
    resp.headers['Content-Disposition'] = f'attachment; filename="{filename}"'
    resp.headers['X-Content-Type-Options'] = 'nosniff'
    resp.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate'
    return resp


@transactions_bp.route('/clear', methods=['DELETE'])
@require_feature('transaction_management', 'free')
@rate_limit(10, 60, 'clear_data')
@csrf_protect
def api_clear():
    return jsonify(transaction_service.clear_data())


@transactions_bp.route('/transactions/recurring', methods=['GET'])
@require_feature('transaction_management', 'free')
def api_list_recurring():
    from services.recurring_service import RecurringService
    RecurringService.process_due_rules()
    return jsonify({'success': True, 'rules': RecurringService.list_rules()})


@transactions_bp.route('/transactions/recurring', methods=['POST'])
@require_feature('transaction_management', 'free')
@csrf_protect
@rate_limit(60, 60, 'recurring_write')
def api_create_recurring():
    from services.recurring_service import RecurringService
    res = RecurringService.create_rule(get_json_dict())
    return jsonify(res), (201 if res.get('success') else 400)


@transactions_bp.route('/transactions/recurring/<rule_uid>/toggle', methods=['POST'])
@require_feature('transaction_management', 'free')
@csrf_protect
@rate_limit(60, 60, 'recurring_write')
def api_toggle_recurring(rule_uid):
    from services.recurring_service import RecurringService
    res = RecurringService.toggle_rule(rule_uid)
    return jsonify(res), (200 if res.get('success') else 404)


@transactions_bp.route('/transactions/recurring/<rule_uid>', methods=['DELETE'])
@require_feature('transaction_management', 'free')
@csrf_protect
@rate_limit(60, 60, 'recurring_write')
def api_delete_recurring(rule_uid):
    from services.recurring_service import RecurringService
    res = RecurringService.delete_rule(rule_uid)
    return jsonify(res), (200 if res.get('success') else 404)


@transactions_bp.route('/transactions/import/preview', methods=['POST'])
@require_feature('transaction_management', 'free')
@csrf_protect
@rate_limit(20, 60, 'tx_import')
def api_import_statement_preview():
    import json
    from services.entitlement_service import get_authenticated_user
    from services.statement_import_service import MAX_IMPORT_BYTES, preview_statement

    user = get_authenticated_user()
    if not user:
        return jsonify({'success': False, 'error': 'Not authenticated'}), 401

    uploaded = request.files.get('file')
    if not uploaded or not uploaded.filename:
        return jsonify({'success': False, 'error': 'Please choose a .csv or .xlsx file to upload.'}), 400

    raw_bytes = uploaded.read(MAX_IMPORT_BYTES + 1)
    if len(raw_bytes) > MAX_IMPORT_BYTES:
        return jsonify({'success': False, 'error': 'File exceeds the 2 MB upload limit.'}), 400

    column_map = None
    raw_map = request.form.get('column_map')
    if raw_map:
        try:
            column_map = json.loads(raw_map)
        except ValueError:
            return jsonify({'success': False, 'error': 'Invalid column mapping format.'}), 400

    res = preview_statement(uploaded.filename, raw_bytes, user, column_map=column_map)
    return jsonify(res), (200 if res.get('success') else 400)


@transactions_bp.route('/transactions/import/commit', methods=['POST'])
@require_feature('transaction_management', 'free')
@csrf_protect
@rate_limit(20, 60, 'tx_import')
def api_import_statement_commit():
    from services.entitlement_service import get_authenticated_user
    from services.statement_import_service import commit_statement_rows

    user = get_authenticated_user()
    if not user:
        return jsonify({'success': False, 'error': 'Not authenticated'}), 401

    data = get_json_dict()
    res = commit_statement_rows(data.get('transactions', []), user)
    return jsonify(res), (200 if res.get('success') else 400)
