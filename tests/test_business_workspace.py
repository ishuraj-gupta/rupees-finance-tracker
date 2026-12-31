def test_personal_and_business_workspace_isolation(auth_client):
    # Personal transaction
    r1 = auth_client.post('/api/transaction', json={
        'type': 'expense',
        'amount': 500,
        'category': 'Groceries',
        'date': '2026-12-20',
        'description': 'Personal Groceries',
    })
    assert r1.status_code == 200

    # Business transaction via X-Workspace header
    r2 = auth_client.post(
        '/api/transaction',
        json={
            'type': 'income',
            'amount': 25000,
            'category': 'Business Income',
            'date': '2026-12-20',
            'description': 'Client Invoice #1',
        },
        headers={'X-Workspace': 'business'},
    )
    assert r2.status_code == 200

    # Personal view sees only Personal transaction
    p_txs = auth_client.get('/api/transactions').get_json()['transactions']
    assert len(p_txs) == 1
    assert p_txs[0]['description'] == 'Personal Groceries'
    p_stats = auth_client.get('/api/stats').get_json()
    assert p_stats['totals']['income'] == 0.0
    assert p_stats['totals']['expense'] == 500.0

    # Business view sees only Business transaction
    b_txs = auth_client.get('/api/transactions', headers={'X-Workspace': 'business'}).get_json()['transactions']
    assert len(b_txs) == 1
    assert b_txs[0]['description'] == 'Client Invoice #1'
    b_stats = auth_client.get('/api/stats', headers={'X-Workspace': 'business'}).get_json()
    assert b_stats['totals']['income'] == 25000.0
    assert b_stats['totals']['expense'] == 0.0

    # Clearing Business does not delete Personal
    assert auth_client.delete('/api/clear', headers={'X-Workspace': 'business'}).status_code == 200
    assert auth_client.get('/api/transactions', headers={'X-Workspace': 'business'}).get_json()['transactions'] == []
    assert len(auth_client.get('/api/transactions').get_json()['transactions']) == 1


def test_business_profile_validation_and_persistence(app, auth_client):
    get_res = auth_client.get('/api/business/profile')
    assert get_res.status_code == 200
    body = get_res.get_json()
    assert body['success'] is True
    assert body['profile']['configured'] is False
    assert any(s['code'] == '27' for s in body['states'])

    # Invalid GSTIN rejected
    bad_gst = auth_client.put('/api/business/profile', json={
        'business_name': 'Acme Startup',
        'gstin': 'INVALID123',
    })
    assert bad_gst.status_code == 400

    # Valid GSTIN auto-extracts PAN and State Code (27 = Maharashtra)
    good = auth_client.put('/api/business/profile', json={
        'business_name': 'Acme Startup Pvt Ltd',
        'gstin': '27ABCDE1234F1Z5',
        'invoice_prefix': 'ACME-',
    })
    assert good.status_code == 200
    prof = good.get_json()['profile']
    assert prof['configured'] is True
    assert prof['pan'] == 'ABCDE1234F'
    assert prof['state_code'] == '27'
    assert prof['state_name'] == 'Maharashtra'
    assert prof['invoice_prefix'] == 'ACME-'

    # Unauthenticated user cannot access
    anon = app.test_client()
    assert anon.get('/api/business/profile').status_code == 401
