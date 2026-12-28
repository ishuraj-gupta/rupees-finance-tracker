"""Tests for the Motion Design System & Micro-Interactions assets and template hooks."""


def test_motion_assets_served_with_expected_primitives(client):
    css_resp = client.get('/static/css/motion.css')
    assert css_resp.status_code == 200
    css = css_resp.get_data(as_text=True)
    for token in (
        '--motion-fast',
        '--ease-out-expo',
        '--ease-spring',
        '.rf-toggle',
        'rfKnobStretchRight',
        'rfKnobStretchLeft',
        '.rf-hold-btn',
        '[data-magnetic]',
        '.rf-tab-pill',
        '.rf-reveal',
        '.rf-btn-progress',
        '.glass-dropdown-menu',
        '.rf-search-expand',
        'prefers-reduced-motion: reduce',
    ):
        assert token in css, f'Missing {token} in motion.css'

    js_resp = client.get('/static/js/motion.js')
    assert js_resp.status_code == 200
    js = js_resp.get_data(as_text=True)
    for fn in (
        'window.RupeesMotion',
        'syncTabPill',
        'initMagneticButtons',
        'initHoldToConfirm',
        'initSquashToggles',
        'positionOriginMenu',
        'initExpandableSearch',
        'revealContent',
        'setButtonProgressState',
        'prefersReducedMotion',
    ):
        assert fn in js, f'Missing {fn} in motion.js'


def test_public_template_wires_motion_hooks(client):
    home = client.get('/').get_data(as_text=True)
    assert 'static/css/motion.css' in home
    assert 'static/js/motion.js' in home
    assert 'data-magnetic' in home
    assert 'syncTabPill' in home


def test_dashboard_template_wires_motion_hooks(auth_client):
    dash = auth_client.get('/dashboard').get_data(as_text=True)
    assert 'static/css/motion.css' in dash
    assert 'static/js/motion.js' in dash
    assert 'data-magnetic' in dash
    assert 'data-hold-confirm="1200"' in dash
    assert 'data-hold-action="clearAllData"' in dash
    assert 'rf-search-expand' in dash
    assert 'rf-toggle' in dash
    assert 'rf-btn-progress' in dash
    # Confirm single-click immediate clearAllData() is no longer attached to Clear All
    assert 'onclick="clearAllData()"' not in dash
