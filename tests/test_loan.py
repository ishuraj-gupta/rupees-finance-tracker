def test_loan_emi_and_affordability(auth_client):
    emi_resp = auth_client.post('/api/loan/calculate-emi', json={
        'principal': 5000000,
        'annual_rate': 8.5,
        'tenure_years': 20
    })
    assert emi_resp.status_code == 200
    emi_data = emi_resp.get_json()
    assert emi_data['success'] is True
    assert emi_data['details']['principal'] == 5000000.0
    assert emi_data['details']['interest_percentage'] == 108.28
    assert emi_data['details']['tax_benefits']['section_24'] == 200000.0
    # Year-1 amortized principal repayment on ₹50L @ 8.5% / 20yr is ₹99,511.43 (< ₹1.5L cap)
    assert emi_data['details']['tax_benefits']['section_80c'] == 99511.43

    aff_resp = auth_client.post('/api/loan/affordability', json={
        'monthly_income': 100000,
        'existing_emis': 20000,
        'loan_amount': 5000000,
        'tenure_years': 20,
        'interest_rate': 8.5
    })
    assert aff_resp.status_code == 200
    aff = aff_resp.get_json()
    assert aff['success'] is True
    assert aff['affordability']['is_affordable'] is False
    assert aff['affordability']['risk_level'] == 'High'
