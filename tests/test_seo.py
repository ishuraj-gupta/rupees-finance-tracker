import os
from finance_app import create_app


def test_public_homepage_seo_metadata(client):
    resp = client.get('/')
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)

    assert '<meta name="description"' in html
    assert '<meta name="robots" content="index, follow">' in html
    assert '<link rel="canonical" href="http://localhost/">' in html
    assert '<meta property="og:title"' in html
    assert '<meta property="og:description"' in html
    assert '"@type": "WebApplication"' in html
    assert '"priceCurrency": "INR"' in html
    assert '<h1>' in html or '<h1 ' in html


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
    assert home.status_code == 200
    home_html = home.get_data(as_text=True)
    assert '<link rel="canonical" href="https://rupees.example.in/">' in home_html
    assert '<meta name="google-site-verification" content="test-gsc-token-123">' in home_html

    robots = c.get('/robots.txt')
    assert robots.status_code == 200
    assert 'text/plain' in robots.content_type
    robots_body = robots.get_data(as_text=True)
    assert 'Allow: /' in robots_body
    assert 'Disallow: /login' in robots_body
    assert 'Disallow: /dashboard' in robots_body
    assert 'Disallow: /api/' in robots_body
    assert 'Sitemap: https://rupees.example.in/sitemap.xml' in robots_body

    sitemap = c.get('/sitemap.xml')
    assert sitemap.status_code == 200
    assert 'xml' in sitemap.content_type
    sitemap_body = sitemap.get_data(as_text=True)
    assert '<loc>https://rupees.example.in/</loc>' in sitemap_body
    assert '/login' not in sitemap_body
    assert '/dashboard' not in sitemap_body

    health = c.get('/health')
    assert health.status_code == 200
    assert health.get_json() == {'status': 'ok'}
