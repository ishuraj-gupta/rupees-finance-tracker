from datetime import datetime


def test_transaction_crud_and_user_isolation(app, auth_client):
    today = datetime.now().strftime('%Y-%m-%d')
    entries = [
        {'type': 'income', 'amount': 10000, 'category': 'Salary', 'date': today, 'description': 'Bonus'},
        {'type': 'expense', 'amount': 1111, 'category': 'Rent/EMI', 'date': today, 'description': 'Rent'},
        {'type': 'expense', 'amount': 1111, 'category': 'Books', 'date': today, 'description': 'Reading'},
        {'type': 'income', 'amount': 40000, 'category': 'Salary', 'date': today, 'description': 'Pay'},
        {'type': 'expense', 'amount': 5000, 'category': 'Groceries', 'date': today, 'description': 'Food'},
    ]
    for entry in entries:
        r = auth_client.post('/api/transaction', json=entry)
        assert r.status_code == 200
        assert r.get_json()['success'] is True

    stats = auth_client.get('/api/stats').get_json()
    assert stats['totals']['income'] == 50000.0
    assert stats['totals']['expense'] == 7222.0
    assert stats['totals']['savings'] == 42778.0
    # Rent/EMI is GST-exempt (0%), Groceries (0%), Books defaults to 18% on 1111 = 199.98
    assert stats['totals']['gst_paid'] == 199.98

    txs = auth_client.get('/api/transactions').get_json()['transactions']
    assert len(txs) == 5

    # Edit transaction
    edit_id = txs[0]['id']
    upd = auth_client.put(f'/api/transaction/{edit_id}', json={'amount': 6000, 'description': 'Updated Food'})
    assert upd.status_code == 200
    assert upd.get_json()['transaction']['amount'] == 6000.0

    # Cross-user isolation check with a second independent client
    other = app.test_client()
    other.post('/api/register', json={'username': 'otheruser', 'email': 'other@example.in', 'password': 'StrongPass!2026'})
    other.post('/api/login', json={'username': 'otheruser', 'password': 'StrongPass!2026'})
    assert other.post('/api/subscription/activate-free').status_code == 200
    assert other.get('/api/transactions').get_json()['transactions'] == []
    assert other.put(f'/api/transaction/{edit_id}', json={'amount': 1}).status_code == 404
    assert other.delete(f'/api/transaction/{edit_id}').status_code == 404

    # Delete & export
    assert auth_client.delete(f'/api/transaction/{edit_id}').status_code == 200
    export = auth_client.get('/api/export').get_json()
    assert export['currency'] == 'INR'
    assert len(export['transactions']) == 4

    assert auth_client.delete('/api/clear').status_code == 200
    assert auth_client.get('/api/transactions').get_json()['transactions'] == []


def test_invalid_transaction_rejected(auth_client):
    resp = auth_client.post('/api/transaction', json={
        'type': 'expense', 'amount': -10, 'category': 'Groceries', 'date': '2026-04-04'
    })
    assert resp.status_code == 400
    assert resp.get_json()['success'] is False


def test_offline_sync_client_request_id_deduplicates(auth_client):
    payload = {
        'type': 'expense',
        'amount': 250,
        'category': 'Groceries',
        'date': '2026-12-03',
        'description': 'Offline entry',
        'client_request_id': 'req_offline_12345',
    }
    first = auth_client.post('/api/transaction', json=payload)
    assert first.status_code == 200
    assert first.get_json().get('deduplicated') is not True

    second = auth_client.post('/api/transaction', json=payload)
    assert second.status_code == 200
    assert second.get_json()['deduplicated'] is True
    assert len(auth_client.get('/api/transactions').get_json()['transactions']) == 1
