"""Tests for structured JSON logging, trace correlation, circuit breakers, retries, DB indexes, and SQLi defense."""
import json
import logging
import os

import httpx
import pytest
from sqlalchemy import text

from core.observability import emit_structured_log, redact_dict
from core.resilience import CircuitBreaker, CircuitOpenError, get_breaker, resilient_call
from db.database import db
from db.models import User


def test_trace_headers_and_structured_log_redaction(app, client):
    r = client.get('/health', headers={'traceparent': '00-0123456789abcdef0123456789abcdef-1111222233334444-01'})
    assert r.status_code == 200
    assert r.headers.get('X-Request-Id', '').startswith('req_')
    assert r.headers.get('X-Trace-Id') == '0123456789abcdef0123456789abcdef'
    assert r.headers.get('traceparent', '').startswith('00-0123456789abcdef0123456789abcdef-')

    redacted = redact_dict({
        'password': 'secret-value',
        'otp_code': '123456',
        'access_token': 'jwt.secret',
        'nested': {'api_key': 'sk_123', 'safe': 'ok'},
    })
    assert redacted['password'] == '[REDACTED]'
    assert redacted['otp_code'] == '[REDACTED]'
    assert redacted['access_token'] == '[REDACTED]'
    assert redacted['nested']['api_key'] == '[REDACTED]'
    assert redacted['nested']['safe'] == 'ok'


def test_circuit_breaker_opens_and_retries_only_when_idempotent():
    br = CircuitBreaker('test_svc', failure_threshold=2, recovery_timeout=30.0)

    # Non-idempotent calls MUST NOT retry automatically
    attempts = {'n': 0}

    def _fail():
        attempts['n'] += 1
        raise httpx.ConnectTimeout('timeout')

    with pytest.raises(httpx.ConnectTimeout):
        resilient_call(br, _fail, retries=2, idempotent=False)
    assert attempts['n'] == 1

    # Second failure trips breaker OPEN
    with pytest.raises(httpx.ConnectTimeout):
        resilient_call(br, _fail, retries=2, idempotent=False)
    assert br.state == 'OPEN'

    # Subsequent calls fail fast with CircuitOpenError without invoking fn
    with pytest.raises(CircuitOpenError):
        resilient_call(br, _fail, retries=2, idempotent=True)
    assert attempts['n'] == 2

    # Idempotent calls DO retry transient errors before succeeding
    br.reset()
    flaky = {'n': 0}

    def _flaky_ok():
        flaky['n'] += 1
        if flaky['n'] < 2:
            raise RuntimeError('transient')
        return 'ok'

    assert resilient_call(br, _flaky_ok, retries=2, base_delay=0.01, idempotent=True) == 'ok'
    assert flaky['n'] == 2


def test_ai_circuit_breaker_returns_503_when_open(app, auth_client, monkeypatch):
    from db.models import User
    from services.subscription_service import SubscriptionService

    with app.app_context():
        u = User.query.filter_by(username='testuser').first()
        SubscriptionService.activate_paid_plan(u, 'pro', 'razorpay', 'pay_cb_test')

    app.config['GEMINI_API_KEY'] = 'mock-key'
    br = get_breaker('ai_provider')
    br.reset()
    for _ in range(5):
        br.record_failure()

    res = auth_client.post('/api/ai/budget/generate', json={'monthly_income': 50000, 'period_type': 'monthly'})
    assert res.status_code == 503
    assert res.get_json()['code'] == 'AI_CIRCUIT_OPEN'
    br.reset()


def test_sql_injection_payloads_cannot_leak_or_corrupt(app, auth_client):
    auth_client.post('/api/transaction', json={
        'type': 'income', 'amount': 1000, 'category': 'Salary', 'date': '2026-12-01', 'description': 'Legit',
    })
    # SQLi attempt in search filter and login identifier must be treated as literal strings
    sqli = auth_client.get("/api/transactions?search=' OR '1'='1'; DROP TABLE users; --")
    assert sqli.status_code == 200
    assert len(sqli.get_json()['transactions']) == 0
    with app.app_context():
        assert User.query.count() >= 1


def test_perf_indexes_and_css_reduced_motion(app):
    with app.app_context():
        idx_names = {
            r[0]
            for r in db.session.execute(text("SELECT name FROM sqlite_master WHERE type='index'")).fetchall()
        }
        assert 'ix_audit_logs_created_at' in idx_names
        assert 'ix_user_sessions_active' in idx_names

    with open('static/css/style.css', 'r', encoding='utf-8') as f:
        css = f.read()
    assert 'prefers-reduced-motion: reduce' in css
