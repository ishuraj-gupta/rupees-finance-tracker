def test_budget_suggestions_and_progress(auth_client):
    sugg_resp = auth_client.post('/api/budget/suggestions', json={
        'income': 50000,
        'savings_target': 30
    })
    assert sugg_resp.status_code == 200
    sugg = sugg_resp.get_json()
    assert sugg['success'] is True
    assert sugg['suggestions']['Essentials']['Groceries'] == 6300.0
    assert sugg['suggestions']['Lifestyle']['Dining Out'] == 3150.0
    assert sugg['suggestions']['Savings & Investments']['Mutual Fund SIP'] == 7500.0

    # Flatten categories and verify full 100% income allocation
    flat = {}
    for group in sugg['suggestions'].values():
        flat.update(group)
    assert sum(flat.values()) == 50000.0

    create_resp = auth_client.post('/api/budget/create', json={
        'month_year': '2026-03',
        'category_budgets': flat
    })
    assert create_resp.status_code == 200
    assert create_resp.get_json()['total_budget'] == 50000.0

    # Add an expense in 2026-03
    auth_client.post('/api/transaction', json={
        'type': 'expense',
        'amount': 5000,
        'category': 'Groceries',
        'date': '2026-03-10',
        'description': 'Monthly groceries'
    })

    prog_resp = auth_client.get('/api/budget/progress/2026-03')
    assert prog_resp.status_code == 200
    prog = prog_resp.get_json()
    assert prog['success'] is True
    assert prog['progress']['total_actual'] == 5000.0
    assert prog['progress']['category_progress']['Groceries']['actual'] == 5000.0
