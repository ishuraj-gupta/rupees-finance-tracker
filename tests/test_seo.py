import os
from finance_app import create_app


def test_public_homepage_and_authenticated_pricing_seo(client):
    resp = client.get('/')
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert '<meta name="description"' in html
    assert '<meta name="robots" content="index, follow">' in html
    assert '<link rel="canonical" href="http://localhost/">' in html
    assert '"@type": "WebApplication"' in html

    # /pricing is now an authenticated subscription selection route
    pricing = client.get('/pricing')
    assert pricing.status_code == 302
    assert '/login' in pricing.location
    assert pricing.headers.get('X-Robots-Tag') == 'noindex, nofollow'


def test_robots_txt_and_sitemap_xml(tmp_path):
    app = create_app({
        'TESTING': True,
        'USERS_FILE': os.path.join(tmp_path, 'users.json'),
        'USER_DATA_DIR': os.path.join(tmp_path, 'user_data'),
        'SITE_URL': 'https://rupees.example.in',
        'GOOGLE_SITE_VERIFICATION': 'test-gsc-token-123',
    })
    c = app.test_client()

    home = c.get('/')
    assert '<link rel="canonical" href="https://rupees.example.in/">' in home.get_data(as_text=True)
    assert '<meta name="google-site-verification" content="test-gsc-token-123">' in home.get_data(as_text=True)

    robots = c.get('/robots.txt').get_data(as_text=True)
    assert 'Allow: /' in robots
    assert 'Disallow: /pricing' in robots
    assert 'Disallow: /dashboard' in robots
    assert 'Disallow: /transactions' in robots
    assert 'Disallow: /ai-budget-planner' in robots
    assert 'Disallow: /automation' in robots
    assert 'Disallow: /admin' in robots
    assert 'Sitemap: https://rupees.example.in/sitemap.xml' in robots

    sitemap = c.get('/sitemap.xml').get_data(as_text=True)
    assert '<loc>https://rupees.example.in/</loc>' in sitemap
    assert '<loc>https://rupees.example.in/privacy-policy</loc>' in sitemap
    assert '<loc>https://rupees.example.in/account-deletion</loc>' in sitemap
    assert '<loc>https://rupees.example.in/pricing</loc>' not in sitemap

    assert c.get('/privacy-policy').status_code == 200
    assert c.get('/account-deletion').status_code == 200
    assert c.get('/.well-known/assetlinks.json').status_code == 200

    health = c.get('/health')
    assert health.status_code == 200
    assert health.get_json()['database'] == 'connected'
