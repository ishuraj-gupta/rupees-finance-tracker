import io
from openpyxl import Workbook


def test_csv_statement_preview_categorize_commit_and_dedup(auth_client):
    # Pre-seed a transaction so merchant memory learns "RAJU CHAI" -> "Dining Out"
    seed = auth_client.post('/api/transaction', json={
        'type': 'expense',
        'amount': 30,
        'category': 'Dining Out',
        'date': '2026-12-01',
        'description': 'RAJU CHAI',
    })
    assert seed.status_code == 200

    csv_content = (
        "HDFC Bank Statement\n"
        "Account: XXXX1234\n"
        "Txn Date,Narration,Withdrawal Amt.,Deposit Amt.\n"
        "10/12/2026,UPI-SWIGGY-ORDER-123,450.00,\n"
        "11/12/2026,UPI-UBER-RIDE,220.50,\n"
        "12/12/2026,ZERODHA BROKING SIP,\"5,000.00\",\n"
        "13/12/2026,RAJU CHAI,40.00,\n"
        "15/12/2026,NEFT CR-ACME SALARY,,\"65,000.00\"\n"
    ).encode('utf-8')

    prev = auth_client.post(
        '/api/transactions/import/preview',
        data={'file': (io.BytesIO(csv_content), 'hdfc_dec.csv')},
        content_type='multipart/form-data',
    )
    assert prev.status_code == 200
    body = prev.get_json()
    assert body['success'] is True
    rows = body['rows']
    assert len(rows) == 5

    cats = {r['description']: (r['type'], r['category']) for r in rows}
    assert cats['UPI-SWIGGY-ORDER-123'] == ('expense', 'Dining Out')
    assert cats['UPI-UBER-RIDE'] == ('expense', 'Transportation')
    assert cats['ZERODHA BROKING SIP'] == ('expense', 'Mutual Fund SIP')
    assert cats['RAJU CHAI'] == ('expense', 'Dining Out')
    assert cats['NEFT CR-ACME SALARY'] == ('income', 'Salary')
    assert all(not r['is_duplicate'] for r in rows)

    commit = auth_client.post('/api/transactions/import/commit', json={'transactions': rows})
    assert commit.status_code == 200
    cjson = commit.get_json()
    assert cjson['success'] is True
    assert cjson['imported_count'] == 5
    assert cjson['skipped_count'] == 0

    # Re-uploading the exact same CSV should mark all 5 rows as duplicates and skip on commit
    prev2 = auth_client.post(
        '/api/transactions/import/preview',
        data={'file': (io.BytesIO(csv_content), 'hdfc_dec.csv')},
        content_type='multipart/form-data',
    )
    assert prev2.status_code == 200
    p2 = prev2.get_json()
    assert p2['summary']['duplicates'] == 5
    assert p2['summary']['new'] == 0
    assert all(r['is_duplicate'] for r in p2['rows'])

    commit2 = auth_client.post('/api/transactions/import/commit', json={'transactions': p2['rows']})
    assert commit2.status_code == 200
    assert commit2.get_json()['imported_count'] == 0
    assert commit2.get_json()['skipped_count'] == 5


def test_xlsx_statement_single_amount_and_drcr(auth_client):
    wb = Workbook()
    ws = wb.active
    ws.append(['Transaction Date', 'Particulars', 'Amount', 'Dr/Cr'])
    ws.append(['2026-12-20', 'BLINKIT GROCERY', 780.25, 'DR'])
    ws.append(['2026-12-21', 'CASHBACK REFUND', 120.00, 'CR'])
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)

    prev = auth_client.post(
        '/api/transactions/import/preview',
        data={'file': (buf, 'statement.xlsx')},
        content_type='multipart/form-data',
    )
    assert prev.status_code == 200
    rows = prev.get_json()['rows']
    assert len(rows) == 2
    assert rows[0]['type'] == 'expense'
    assert rows[0]['category'] == 'Groceries'
    assert rows[0]['amount'] == 780.25
    assert rows[1]['type'] == 'income'
    assert rows[1]['category'] == 'Refunds'
    assert rows[1]['amount'] == 120.0


def test_statement_import_security_and_validation(app, auth_client):
    # Unsupported extension
    bad = auth_client.post(
        '/api/transactions/import/preview',
        data={'file': (io.BytesIO(b'%PDF-1.4 fake'), 'bank.pdf')},
        content_type='multipart/form-data',
    )
    assert bad.status_code == 400
    assert bad.get_json()['success'] is False

    # Oversized file (> 2 MB) rejected either by Flask MAX_CONTENT_LENGTH (413) or app guard (400)
    big = auth_client.post(
        '/api/transactions/import/preview',
        data={'file': (io.BytesIO(b'a' * (2 * 1024 * 1024 + 10)), 'big.csv')},
        content_type='multipart/form-data',
    )
    assert big.status_code in (400, 413)

    # Unauthenticated request
    anon = app.test_client()
    unauth = anon.post('/api/transactions/import/commit', json={'transactions': []})
    assert unauth.status_code == 401
