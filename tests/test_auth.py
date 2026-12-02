def test_login_page_has_no_demo_account(client):
    resp = client.get('/login')
    assert resp.status_code == 200
    assert resp.headers.get('X-Robots-Tag') == 'noindex, nofollow'
    html = resp.get_data(as_text=True)
    assert 'Rupees Finance Tracker' in html
    assert 'noindex, nofollow' in html
    assert 'demo' not in html.lower()


def test_unauthenticated_homepage_public_and_dashboard_protected(client):
    resp = client.get('/')
    assert resp.status_code == 200
    assert 'X-Robots-Tag' not in resp.headers
    assert 'Personal Finance Management' in resp.get_data(as_text=True)

    resp_dash = client.get('/dashboard')
    assert resp_dash.status_code == 302
    assert '/login' in resp_dash.location

    resp_api = client.get('/api/user')
    assert resp_api.status_code == 401
    assert resp_api.headers.get('X-Robots-Tag') == 'noindex, nofollow'


def test_register_login_and_logout(client):
    demo_attempt = client.post('/api/login', json={'username': 'demo', 'password': 'demo123'})
    assert demo_attempt.status_code == 401

    reg = client.post('/api/register', json={
        'username': 'raj',
        'email': 'raj@example.in',
        'password': 'password123'
    })
    assert reg.status_code == 200
    assert reg.get_json()['success'] is True

    dup = client.post('/api/register', json={
        'username': 'raj',
        'email': 'raj2@example.in',
        'password': 'password123'
    })
    assert dup.status_code == 400
    assert dup.get_json()['success'] is False

    login = client.post('/api/login', json={'username': 'raj', 'password': 'password123'})
    assert login.status_code == 200
    assert login.get_json()['username'] == 'raj'

    dash = client.get('/dashboard')
    assert dash.status_code == 200
    assert dash.headers.get('X-Robots-Tag') == 'noindex, nofollow'
    dash_html = dash.get_data(as_text=True)
    assert 'Financial Overview' in dash_html

    user_resp = client.get('/api/user')
    assert user_resp.status_code == 200
    assert user_resp.get_json()['username'] == 'raj'

    logout_resp = client.post('/api/logout')
    assert logout_resp.status_code == 200
    assert client.get('/api/user').status_code == 401
