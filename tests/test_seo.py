import os
from finance_app import create_app


def test_public_homepage_and_pricing_seo(client):
    resp = client.get('/')
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert '<meta name="description"' in html
    assert '<meta name="robots" content="index, follow">' in html
    assert '<link rel="canonical" href="http://localhost/">' in html
    assert '"@type": "WebApplication"' in html

    pricing = client.get('/pricing')
    assert pricing.status_code == 200
    phtml = pricing.get_data(as_text=True)
    assert '$0' in phtml
    assert '$6' in phtml
    assert '$19' in phtml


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
    assert 'Disallow: /dashboard' in robots
    assert 'Disallow: /admin' in robots
    assert 'Sitemap: https://rupees.example.in/sitemap.xml' in robots

    sitemap = c.get('/sitemap.xml').get_data(as_text=True)
    assert '<loc>https://rupees.example.in/</loc>' in sitemap
    assert '<loc>https://rupees.example.in/pricing</loc>' in sitemap

    health = c.get('/health')
    assert health.status_code == 200
    assert health.get_json()['database'] == 'connected'
