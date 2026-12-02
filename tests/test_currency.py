def test_currency_rates_and_conversion(auth_client):
    rates_resp = auth_client.get('/api/currency/rates')
    assert rates_resp.status_code == 200
    rates_data = rates_resp.get_json()
    assert rates_data['base_currency'] == 'INR'
    assert 'USD' in rates_data['rates']
    assert 'EUR' in rates_data['rates']

    conv_resp = auth_client.post('/api/currency/convert', json={
        'amount': 1000,
        'from_currency': 'INR',
        'to_currency': 'EUR'
    })
    assert conv_resp.status_code == 200
    conv = conv_resp.get_json()
    assert conv['success'] is True
    assert conv['converted']['amount'] == 11.24


def test_invalid_currency_rejected(auth_client):
    resp = auth_client.post('/api/currency/convert', json={
        'amount': 100,
        'from_currency': 'XYZ',
        'to_currency': 'INR'
    })
    assert resp.status_code == 400
    assert resp.get_json()['success'] is False
