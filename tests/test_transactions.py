from datetime import datetime


def test_transaction_lifecycle_and_gst_stats(auth_client):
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
    assert stats['totals']['gst_paid'] == 399.96
    assert stats['metrics']['savings_rate'] == 85.6
    assert stats['transaction_counts']['total'] == 5

    txs = auth_client.get('/api/transactions').get_json()['transactions']
    assert len(txs) == 5

    monthly = auth_client.get('/api/monthly').get_json()
    assert len(monthly['months']) == 1
    assert monthly['income'][0] == 50000.0
    assert monthly['expense'][0] == 7222.0

    # Delete one transaction
    del_id = txs[0]['id']
    del_resp = auth_client.delete(f'/api/transaction/{del_id}')
    assert del_resp.status_code == 200
    assert len(auth_client.get('/api/transactions').get_json()['transactions']) == 4

    # Export and clear
    export = auth_client.get('/api/export').get_json()
    assert export['currency'] == 'INR'
    assert len(export['transactions']) == 4

    clear = auth_client.delete('/api/clear')
    assert clear.status_code == 200
    assert auth_client.get('/api/transactions').get_json()['transactions'] == []


def test_invalid_transaction_rejected(auth_client):
    resp = auth_client.post('/api/transaction', json={
        'type': 'expense', 'amount': -10, 'category': 'Groceries', 'date': '2026-04-04'
    })
    assert resp.status_code == 400
    assert resp.get_json()['success'] is False
