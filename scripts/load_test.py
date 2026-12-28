"""Isolated 1,000-concurrent-user load test, profiling, and financial integrity harness.

Guardrails:
- NEVER targets production or touches rupees_finance.db / user_data / users.json / .env.
- Creates a fresh tempfile.mkdtemp(prefix='rupees_loadtest_') directory for every run.
- Spawns the Flask WSGI server in an isolated subprocess backed by a bounded thread pool
  matching render.yaml (`--workers 1 --threads 8` by default) so server CPU% and RSS MB
  are measured independently via psutil.
- Instruments SQLAlchemy engine events and WSGI thread-pool occupancy only inside this harness.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import math
import os
import random
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from http.server import BaseHTTPRequestHandler
from socketserver import ThreadingMixIn

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return round(ordered[0], 2)
    idx = (pct / 100.0) * (len(ordered) - 1)
    lo = math.floor(idx)
    hi = math.ceil(idx)
    if lo == hi:
        return round(ordered[lo], 2)
    frac = idx - lo
    return round(ordered[lo] * (1.0 - frac) + ordered[hi] * frac, 2)


# =============================================================================
# Server subprocess (--serve-only)
# =============================================================================

def _run_isolated_server(tmp_dir: str, port: int, threads: int, num_users: int, txs_per_user: int) -> None:
    """Boot isolated Flask app, seed synthetic data, instrument DB & workers, and serve."""
    import secrets
    from sqlalchemy import event
    from werkzeug.serving import BaseWSGIServer, WSGIRequestHandler

    db_path = os.path.join(tmp_dir, 'loadtest.db')
    user_data_dir = os.path.join(tmp_dir, 'user_data')
    users_file = os.path.join(tmp_dir, 'users.json')
    manifest_path = os.path.join(tmp_dir, 'seed_manifest.json')
    os.makedirs(user_data_dir, exist_ok=True)

    os.environ['ENVIRONMENT'] = 'development'
    os.environ['DATABASE_URL'] = f'sqlite:///{db_path}'
    os.environ.pop('REDIS_URL', None)

    from core.finance_tracker import GST_RATES, round_decimal, to_decimal
    from core.security import hash_password, hash_refresh_token, issue_access_token, generate_refresh_token
    from db.database import db
    from db.models import Budget, Role, Transaction, User, UserSession, UserSubscription
    from finance_app import create_app

    app = create_app({
        'TESTING': False,
        'ENVIRONMENT': 'development',
        'SECRET_KEY': 'loadtest-' + secrets.token_hex(24),
        'DATABASE_URL': f'sqlite:///{db_path}',
        'USER_DATA_DIR': user_data_dir,
        'USERS_FILE': users_file,
        'CSRF_ENABLED': True,
        'RATE_LIMIT_ENABLED': True,
        'CAPTCHA_ENABLED': False,
        'REDIS_URL': '',
        'SESSION_COOKIE_SECURE': False,
        'EMAIL_OTP_MODE': 'disabled',
        'EMAIL_PROVIDER': 'disabled',
    })

    # Silence structured access log stdout/stderr flooding during load tests
    log_path = os.path.join(tmp_dir, 'server.log')
    fh = logging.FileHandler(log_path, encoding='utf-8')
    fh.setLevel(logging.ERROR)
    app.logger.handlers = [fh]
    app.logger.propagate = False
    logging.getLogger('werkzeug').setLevel(logging.CRITICAL)

    # Seed synthetic accounts, sessions, transactions, and budgets
    seed_t0 = time.perf_counter()
    pw_plain = 'LoadTest!Pass#2026'
    shared_pw_hash = hash_password(pw_plain)
    now = datetime.now(timezone.utc)
    month_str = now.strftime('%Y-%m')

    expense_cats = ['Food & Dining', 'Groceries', 'Transport', 'Shopping', 'Bills & Utilities', 'Healthcare']
    income_cats = ['Salary', 'Freelance', 'Dividend']
    rng = random.Random(42)

    users_manifest = []
    with app.app_context():
        user_role = Role.query.filter_by(name='user').first()
        user_rows = []
        for i in range(1, num_users + 1):
            uname = f'loaduser_{i:04d}'
            email = f'{uname}@loadtest.invalid'
            user_rows.append(User(
                public_id=f'ltpub_{i:04d}_{secrets.token_hex(4)}',
                username=uname,
                email=email,
                password_hash=shared_pw_hash,
                auth_provider='password',
                email_verified=True,
                is_active=True,
                session_version=1,
                role_id=user_role.id,
                plan_selection_completed=True,
                onboarding_completed=True,
                default_monthly_income=85000.0,
                financial_goal='Emergency fund',
            ))
        db.session.bulk_save_objects(user_rows, return_defaults=True)
        db.session.commit()

        all_users = User.query.order_by(User.id.asc()).all()
        sub_rows = []
        sess_rows = []
        budget_rows = []
        tx_rows = []
        cat_budget_json = json.dumps({
            'Food & Dining': 8000,
            'Groceries': 10000,
            'Transport': 5000,
            'Shopping': 6000,
            'Bills & Utilities': 7000,
            'Healthcare': 3000,
        })

        for idx, u in enumerate(all_users):
            sub_rows.append(UserSubscription(
                subscription_id=f'sub_lt_{u.id}',
                user_id=u.id,
                plan_id='free',
                status='active',
                billing_cycle='monthly',
                payment_status='free',
                payment_provider='none',
            ))
            sid = f'sess_lt_{u.id}_{secrets.token_hex(6)}'
            refresh_tok = generate_refresh_token()
            csrf_tok = secrets.token_urlsafe(24)
            sess_rows.append(UserSession(
                session_uid=sid,
                user_id=u.id,
                refresh_token_hash=hash_refresh_token(refresh_tok),
                device_info='loadtest-agent',
                ip_address=f'10.20.{idx // 250}.{(idx % 250) + 1}',
                mfa_verified=False,
                remember_me=False,
                expires_at=now + timedelta(hours=4),
            ))
            budget_rows.append(Budget(
                user_id=u.id,
                month_year=month_str,
                categories_json=cat_budget_json,
                total_budget=39000.0,
            ))

            # Assign role on transient relationship for JWT helper
            u.role = user_role
            access_tok = issue_access_token(u, sid, mfa_verified=False)

            for t in range(txs_per_user):
                days_ago = rng.randint(0, 175)
                tx_dt = now - timedelta(days=days_ago)
                d_str = tx_dt.strftime('%Y-%m-%d')
                m_str = tx_dt.strftime('%Y-%m')
                y_str = tx_dt.strftime('%Y')
                is_inc = (t % 5 == 0)
                if is_inc:
                    cat = rng.choice(income_cats)
                    amt_dec = round_decimal(to_decimal(rng.uniform(15000, 95000)), 2)
                    gst_rate = None
                    gst_amt = None
                    desc = f'{cat} credit #{t}'
                else:
                    cat = rng.choice(expense_cats)
                    amt_dec = round_decimal(to_decimal(rng.uniform(120, 4800)), 2)
                    rate = Decimal(str(GST_RATES.get(cat, GST_RATES['default'])))
                    gst_rate = float(rate) if rate > 0 else None
                    gst_amt = float(round_decimal((amt_dec * rate) / Decimal('100'), 2)) if rate > 0 else None
                    desc = f'Food merchant #{t}' if cat == 'Food & Dining' else f'{cat} spend #{t}'
                tx_rows.append({
                    'user_id': u.id,
                    'type': 'income' if is_inc else 'expense',
                    'amount': float(amt_dec),
                    'category': cat,
                    'date': d_str,
                    'description': desc,
                    'month': m_str,
                    'year': y_str,
                    'currency': 'INR',
                    'gst_amount': gst_amt,
                    'gst_rate': gst_rate,
                    'source': 'manual',
                    'client_request_id': None,
                    'created_at': tx_dt,
                    'updated_at': tx_dt,
                })

            users_manifest.append({
                'user_id': u.id,
                'username': u.username,
                'password': pw_plain,
                'access_token': access_tok,
                'csrf_token': csrf_tok,
                'ip': f'10.20.{idx // 250}.{(idx % 250) + 1}',
            })

        db.session.bulk_save_objects(sub_rows)
        db.session.bulk_save_objects(sess_rows)
        db.session.bulk_save_objects(budget_rows)
        db.session.bulk_insert_mappings(Transaction, tx_rows)
        db.session.commit()

        # Verify SQLite PRAGMAs and engine config
        pragma_info = {}
        for p in ('journal_mode', 'synchronous', 'busy_timeout', 'foreign_keys'):
            row = db.session.execute(db.text(f'PRAGMA {p}')).fetchone()
            pragma_info[p] = row[0] if row else None
        engine_pool_class = db.engine.pool.__class__.__name__
        engine_options = dict(app.config.get('SQLALCHEMY_ENGINE_OPTIONS') or {})

    seed_elapsed_s = round(time.perf_counter() - seed_t0, 2)

    # Instrumentation state
    metrics_lock = threading.Lock()
    metrics = {
        'queries': 0,
        'query_times_ms': [],
        'slow_queries_50ms': 0,
        'checkouts': 0,
        'checkout_waits_ms': [],
        'active_conns': 0,
        'peak_conns': 0,
        'connects': 0,
        'db_errors': 0,
        'lock_errors': 0,
        'active_workers': 0,
        'peak_workers': 0,
        'queue_waits_ms': [],
    }
    conn_checkout_req = threading.local()

    def _reset_metrics():
        with metrics_lock:
            metrics['queries'] = 0
            metrics['query_times_ms'] = []
            metrics['slow_queries_50ms'] = 0
            metrics['checkouts'] = 0
            metrics['checkout_waits_ms'] = []
            metrics['peak_conns'] = metrics['active_conns']
            metrics['connects'] = 0
            metrics['db_errors'] = 0
            metrics['lock_errors'] = 0
            metrics['peak_workers'] = metrics['active_workers']
            metrics['queue_waits_ms'] = []

    with app.app_context():
        eng = db.engine

        @event.listens_for(eng, 'connect')
        def _on_connect(dbapi_conn, conn_rec):
            with metrics_lock:
                metrics['connects'] += 1

        @event.listens_for(eng, 'checkout')
        def _on_checkout(dbapi_conn, conn_rec, conn_proxy):
            t_wait = 0.0
            start = getattr(conn_checkout_req, 't_start', None)
            if start is not None:
                t_wait = (time.perf_counter() - start) * 1000.0
            with metrics_lock:
                metrics['checkouts'] += 1
                metrics['active_conns'] += 1
                if metrics['active_conns'] > metrics['peak_conns']:
                    metrics['peak_conns'] = metrics['active_conns']
                if start is not None and len(metrics['checkout_waits_ms']) < 20000:
                    metrics['checkout_waits_ms'].append(t_wait)

        @event.listens_for(eng, 'checkin')
        def _on_checkin(dbapi_conn, conn_rec):
            with metrics_lock:
                metrics['active_conns'] = max(0, metrics['active_conns'] - 1)

        @event.listens_for(eng, 'before_cursor_execute')
        def _before_exec(conn, cursor, statement, parameters, context, executemany):
            context._lt_start = time.perf_counter()

        @event.listens_for(eng, 'after_cursor_execute')
        def _after_exec(conn, cursor, statement, parameters, context, executemany):
            start = getattr(context, '_lt_start', None)
            if start is None:
                return
            dt_ms = (time.perf_counter() - start) * 1000.0
            with metrics_lock:
                metrics['queries'] += 1
                if len(metrics['query_times_ms']) < 50000:
                    metrics['query_times_ms'].append(dt_ms)
                if dt_ms >= 50.0:
                    metrics['slow_queries_50ms'] += 1

        @event.listens_for(eng, 'handle_error')
        def _on_db_error(exception_context):
            msg = str(exception_context.original_exception or '').lower()
            with metrics_lock:
                metrics['db_errors'] += 1
                if 'locked' in msg or 'busy' in msg:
                    metrics['lock_errors'] += 1

    # Add internal harness endpoints ONLY inside this isolated subprocess
    from flask import jsonify

    @app.route('/_loadtest/reset_metrics', methods=['POST'])
    def _lt_reset():
        _reset_metrics()
        return jsonify({'ok': True})

    @app.route('/_loadtest/metrics', methods=['GET'])
    def _lt_metrics():
        with metrics_lock:
            qts = list(metrics['query_times_ms'])
            cws = list(metrics['checkout_waits_ms'])
            qws = list(metrics['queue_waits_ms'])
            snap = {
                'queries': metrics['queries'],
                'query_avg_ms': round(sum(qts) / len(qts), 3) if qts else 0.0,
                'query_p95_ms': _percentile(qts, 95),
                'query_max_ms': round(max(qts), 2) if qts else 0.0,
                'slow_queries_50ms': metrics['slow_queries_50ms'],
                'checkouts': metrics['checkouts'],
                'checkout_wait_avg_ms': round(sum(cws) / len(cws), 3) if cws else 0.0,
                'checkout_wait_p95_ms': _percentile(cws, 95),
                'active_conns': metrics['active_conns'],
                'peak_conns': metrics['peak_conns'],
                'connects': metrics['connects'],
                'db_errors': metrics['db_errors'],
                'lock_errors': metrics['lock_errors'],
                'active_workers': metrics['active_workers'],
                'peak_workers': metrics['peak_workers'],
                'queue_wait_avg_ms': round(sum(qws) / len(qws), 2) if qws else 0.0,
                'queue_wait_p95_ms': _percentile(qws, 95),
                'queue_wait_max_ms': round(max(qws), 2) if qws else 0.0,
                'configured_threads': threads,
                'pool_class': engine_pool_class,
                'engine_options': {k: str(v) for k, v in engine_options.items()},
                'sqlite_pragmas': pragma_info,
            }
        return jsonify(snap)

    @app.route('/_loadtest/shutdown', methods=['POST'])
    def _lt_shutdown():
        threading.Thread(target=lambda: (time.sleep(0.1), server.shutdown()), daemon=True).start()
        return jsonify({'ok': True})

    # Bounded ThreadPool HTTP/1.1 WSGI server matching gunicorn --workers 1 --threads N
    class KeepAliveWSGIHandler(WSGIRequestHandler):
        protocol_version = 'HTTP/1.1'

        def log_request(self, code='-', size='-'):
            return

    executor = ThreadPoolExecutor(max_workers=threads, thread_name_prefix='lt-wsgi')

    class BoundedPoolWSGIServer(BaseWSGIServer):
        request_queue_size = 2048
        daemon_threads = True
        allow_reuse_address = True

        def process_request(self, request, client_address):
            enqueued_at = time.perf_counter()
            executor.submit(self._run_request, request, client_address, enqueued_at)

        def _run_request(self, request, client_address, enqueued_at):
            started_at = time.perf_counter()
            q_wait_ms = (started_at - enqueued_at) * 1000.0
            conn_checkout_req.t_start = started_at
            with metrics_lock:
                metrics['active_workers'] += 1
                if metrics['active_workers'] > metrics['peak_workers']:
                    metrics['peak_workers'] = metrics['active_workers']
                if len(metrics['queue_waits_ms']) < 50000:
                    metrics['queue_waits_ms'].append(q_wait_ms)
            try:
                self.finish_request(request, client_address)
            except Exception:
                self.handle_error(request, client_address)
            finally:
                self.shutdown_request(request)
                with metrics_lock:
                    metrics['active_workers'] = max(0, metrics['active_workers'] - 1)

    manifest = {
        'port': port,
        'pid': os.getpid(),
        'db_path': db_path,
        'month_str': month_str,
        'threads': threads,
        'num_users': num_users,
        'txs_per_user': txs_per_user,
        'seed_elapsed_s': seed_elapsed_s,
        'pool_class': engine_pool_class,
        'engine_options': {k: str(v) for k, v in engine_options.items()},
        'sqlite_pragmas': pragma_info,
        'users': users_manifest,
    }
    with open(manifest_path, 'w', encoding='utf-8') as f:
        json.dump(manifest, f)

    server = BoundedPoolWSGIServer('127.0.0.1', port, app, handler=KeepAliveWSGIHandler)
    print(f'LOADTEST_READY port={port} pid={os.getpid()} seed_s={seed_elapsed_s}', flush=True)
    try:
        server.serve_forever(poll_interval=0.1)
    finally:
        executor.shutdown(wait=False)
        server.server_close()


# =============================================================================
# Async Load Generator & Integrity Auditor
# =============================================================================

async def _run_stage(
    base_url: str,
    users: list[dict],
    month_str: str,
    vus: int,
    ramp_s: float,
    sustain_s: float,
    server_pid: int,
    confirmed_writes: list[dict],
    integrity_violations: list[str],
    req_timeout_s: float = 15.0,
) -> dict:
    import aiohttp
    import psutil

    proc = psutil.Process(server_pid)
    proc.cpu_percent(interval=None)
    rss_start_mb = round(proc.memory_info().rss / (1024 * 1024), 2)

    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as ctrl:
        await ctrl.post(f'{base_url}/_loadtest/reset_metrics')

    stats_lock = asyncio.Lock()
    latencies: list[float] = []
    endpoint_stats: dict[str, dict] = defaultdict(lambda: {
        'count': 0, 'ok': 0, '4xx': 0, '5xx': 0, 'err': 0, 'timeout': 0, 'lat_ms': []
    })
    counts = {'total': 0, 'ok': 0, '4xx': 0, '5xx': 0, 'timeout': 0, 'conn_err': 0}
    conn_err_types: dict[str, int] = defaultdict(int)

    cpu_samples: list[float] = []
    rss_samples: list[float] = [rss_start_mb]
    stop_event = asyncio.Event()

    async def _sampler():
        while not stop_event.is_set():
            try:
                cpu_samples.append(proc.cpu_percent(interval=None))
                rss_samples.append(proc.memory_info().rss / (1024 * 1024))
            except Exception:
                break
            await asyncio.sleep(0.5)

    total_duration = ramp_s + sustain_s
    t_stage_start = time.perf_counter()
    t_stage_end = t_stage_start + total_duration

    connector = aiohttp.TCPConnector(limit=max(1200, vus + 100), force_close=False, keepalive_timeout=30)
    client_timeout = aiohttp.ClientTimeout(total=req_timeout_s)

    async def _do_req(session: aiohttp.ClientSession, ep_label: str, method: str, path: str, user: dict, json_body=None):
        headers = {
            'X-Forwarded-For': user['ip'],
            'X-CSRF-Token': user['csrf_token'],
            'Cookie': f"rf_access_token={user['access_token']}; rf_csrf_token={user['csrf_token']}",
        }
        t0 = time.perf_counter()
        status_cat = 'ok'
        data = None
        http_status = 0
        try:
            if method == 'GET':
                async with session.get(f'{base_url}{path}', headers=headers) as resp:
                    http_status = resp.status
                    try:
                        data = await resp.json()
                    except Exception:
                        await resp.read()
            else:
                async with session.post(f'{base_url}{path}', headers=headers, json=json_body) as resp:
                    http_status = resp.status
                    try:
                        data = await resp.json()
                    except Exception:
                        await resp.read()
            dt_ms = (time.perf_counter() - t0) * 1000.0
            if 200 <= http_status < 300:
                status_cat = 'ok'
            elif 400 <= http_status < 500:
                status_cat = '4xx'
            elif http_status >= 500:
                status_cat = '5xx'
            else:
                status_cat = 'ok'
        except asyncio.TimeoutError:
            dt_ms = (time.perf_counter() - t0) * 1000.0
            status_cat = 'timeout'
        except Exception as exc:
            dt_ms = (time.perf_counter() - t0) * 1000.0
            status_cat = 'conn_err'
            err_key = f'{type(exc).__name__}: {str(exc)[:100]}'
            conn_err_types[err_key] += 1

        latencies.append(dt_ms)
        counts['total'] += 1
        counts[status_cat] += 1
        es = endpoint_stats[ep_label]
        es['count'] += 1
        if status_cat == 'ok':
            es['ok'] += 1
        elif status_cat == '4xx':
            es['4xx'] += 1
        elif status_cat == '5xx':
            es['5xx'] += 1
        elif status_cat == 'timeout':
            es['timeout'] += 1
            es['err'] += 1
        else:
            es['err'] += 1
        if len(es['lat_ms']) < 20000:
            es['lat_ms'].append(dt_ms)
        return http_status, data

    async def _vu_worker(vu_idx: int, session: aiohttp.ClientSession, start_delay: float):
        await asyncio.sleep(start_delay)
        user = users[vu_idx % len(users)]
        rng = random.Random(100000 * vus + vu_idx)
        step = 0
        while time.perf_counter() < t_stage_end:
            step += 1
            roll = rng.random()
            if roll < 0.30:
                # Realistic dashboard load burst (mirrors dashboard.js)
                await asyncio.gather(
                    _do_req(session, 'GET /api/auth/me', 'GET', '/api/auth/me', user),
                    _do_req(session, 'GET /api/transactions (unfiltered)', 'GET', '/api/transactions', user),
                    _do_req(session, 'GET /api/stats', 'GET', '/api/stats', user),
                    _do_req(session, 'GET /api/monthly', 'GET', '/api/monthly', user),
                )
            elif roll < 0.45:
                st, data = await _do_req(session, 'GET /api/transactions?search=Food', 'GET', '/api/transactions?search=Food&limit=50&offset=0', user)
                if st == 200 and isinstance(data, dict):
                    for tx in (data.get('transactions') or [])[:3]:
                        if 'Food' not in (tx.get('description') or '') and 'Food' not in (tx.get('category') or ''):
                            integrity_violations.append(f'Search mismatch for user {user["user_id"]}')
            elif roll < 0.65:
                cid = f'lt_{vus}_{vu_idx}_{step}_{random.randint(1000,9999)}'
                amt = round(rng.uniform(50.0, 2500.0), 2)
                payload = {
                    'type': 'expense',
                    'amount': amt,
                    'category': 'Food & Dining',
                    'date': f'{month_str}-15',
                    'description': f'LoadTest Food {cid}',
                    'client_request_id': cid,
                }
                st, data = await _do_req(session, 'POST /api/transaction', 'POST', '/api/transaction', user, json_body=payload)
                if st == 200 and isinstance(data, dict) and data.get('success'):
                    tx = data.get('transaction') or {}
                    confirmed_writes.append({
                        'user_id': user['user_id'],
                        'tx_id': tx.get('id'),
                        'client_request_id': cid,
                        'amount': amt,
                    })
            elif roll < 0.80:
                await _do_req(session, 'GET /api/budget/progress', 'GET', f'/api/budget/progress/{month_str}', user)
            elif roll < 0.90:
                await _do_req(session, 'GET /api/daily', 'GET', '/api/daily?days=30', user)
            elif roll < 0.98:
                await _do_req(session, 'GET /api/reports/summary', 'GET', '/api/reports/summary', user)
            else:
                # Real Argon2id login check with unique per-VU IP (no rate-limit collision)
                await _do_req(session, 'POST /api/login', 'POST', '/api/login', user, json_body={
                    'username': user['username'],
                    'password': user['password'],
                })

            think = rng.uniform(1.0, 2.0)
            if time.perf_counter() + think >= t_stage_end:
                break
            await asyncio.sleep(think)

    sampler_task = asyncio.create_task(_sampler())
    async with aiohttp.ClientSession(connector=connector, timeout=client_timeout) as session:
        tasks = [
            asyncio.create_task(_vu_worker(i, session, (ramp_s * i) / max(1, vus)))
            for i in range(vus)
        ]
        await asyncio.gather(*tasks, return_exceptions=True)

    stop_event.set()
    await sampler_task
    elapsed_s = time.perf_counter() - t_stage_start

    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as ctrl:
        async with ctrl.get(f'{base_url}/_loadtest/metrics') as resp:
            srv_metrics = await resp.json()

    per_ep = {}
    for ep, es in sorted(endpoint_stats.items()):
        lats = es['lat_ms']
        per_ep[ep] = {
            'count': es['count'],
            'ok': es['ok'],
            '4xx': es['4xx'],
            '5xx': es['5xx'],
            'timeout': es['timeout'],
            'err': es['err'],
            'avg_ms': round(sum(lats) / len(lats), 2) if lats else 0.0,
            'p50_ms': _percentile(lats, 50),
            'p95_ms': _percentile(lats, 95),
            'p99_ms': _percentile(lats, 99),
        }

    avg_ms = round(sum(latencies) / len(latencies), 2) if latencies else 0.0
    failed = counts['4xx'] + counts['5xx'] + counts['timeout'] + counts['conn_err']
    err_rate_pct = round((failed / counts['total'] * 100.0), 2) if counts['total'] else 0.0
    err_5xx_pct = round(((counts['5xx'] + counts['timeout'] + counts['conn_err']) / counts['total'] * 100.0), 2) if counts['total'] else 0.0

    result = {
        'vus': vus,
        'ramp_s': ramp_s,
        'sustain_s': sustain_s,
        'elapsed_s': round(elapsed_s, 2),
        'total_requests': counts['total'],
        'rps': round(counts['total'] / elapsed_s, 2) if elapsed_s > 0 else 0.0,
        'ok_2xx': counts['ok'],
        'http_4xx': counts['4xx'],
        'http_5xx': counts['5xx'],
        'timeouts': counts['timeout'],
        'conn_errors': counts['conn_err'],
        'conn_error_types': dict(conn_err_types),
        'error_rate_pct': err_rate_pct,
        'server_error_rate_pct': err_5xx_pct,
        'avg_ms': avg_ms,
        'p50_ms': _percentile(latencies, 50),
        'p95_ms': _percentile(latencies, 95),
        'p99_ms': _percentile(latencies, 99),
        'server_cpu_avg_pct': round(sum(cpu_samples) / len(cpu_samples), 1) if cpu_samples else 0.0,
        'server_cpu_peak_pct': round(max(cpu_samples), 1) if cpu_samples else 0.0,
        'server_rss_start_mb': rss_start_mb,
        'server_rss_peak_mb': round(max(rss_samples), 2) if rss_samples else rss_start_mb,
        'db_and_workers': srv_metrics,
        'endpoints': per_ep,
    }
    return result


async def _audit_financial_integrity(base_url: str, db_path: str, users: list[dict], confirmed_writes: list[dict], runtime_violations: list[str]) -> dict:
    """Verify zero lost writes, zero duplicates, exact Decimal totals, and zero cross-user leakage."""
    import aiohttp

    conn = sqlite3.connect(db_path)
    cur = conn.cursor()

    expected_cids = [w['client_request_id'] for w in confirmed_writes]
    expected_set = set(expected_cids)
    duplicate_cids = len(expected_cids) - len(expected_set)

    # Check every confirmed write exists exactly once with exact owner and amount
    cur.execute("SELECT client_request_id, user_id, amount FROM transactions WHERE client_request_id IS NOT NULL")
    db_rows = cur.fetchall()
    db_by_cid = defaultdict(list)
    for cid, uid, amt in db_rows:
        db_by_cid[cid].append((uid, amt))

    missing = 0
    db_dups = 0
    owner_mismatch = 0
    amount_mismatch = 0
    for w in confirmed_writes:
        matches = db_by_cid.get(w['client_request_id'], [])
        if len(matches) == 0:
            missing += 1
        elif len(matches) > 1:
            db_dups += 1
        else:
            uid, amt = matches[0]
            if uid != w['user_id']:
                owner_mismatch += 1
            if abs(float(amt) - float(w['amount'])) > 0.005:
                amount_mismatch += 1

    # Verify independent Decimal SUM matches GET /api/stats for 10 sampled modified users
    sampled_uids = sorted({w['user_id'] for w in confirmed_writes})[:10]
    user_by_id = {u['user_id']: u for u in users}
    stats_mismatches = 0
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:
        for uid in sampled_uids:
            u = user_by_id[uid]
            cur.execute("SELECT type, amount FROM transactions WHERE user_id = ?", (uid,))
            inc = Decimal('0')
            exp = Decimal('0')
            for t_type, amt in cur.fetchall():
                d = Decimal(str(amt))
                if t_type == 'income':
                    inc += d
                else:
                    exp += d
            headers = {
                'X-Forwarded-For': u['ip'],
                'Cookie': f"rf_access_token={u['access_token']}; rf_csrf_token={u['csrf_token']}",
            }
            async with session.get(f'{base_url}/api/stats', headers=headers) as resp:
                data = await resp.json()
            totals = (data or {}).get('totals') or {}
            if abs(Decimal(str(totals.get('income', -1))) - inc.quantize(Decimal('0.01'))) > Decimal('0.02'):
                stats_mismatches += 1
            if abs(Decimal(str(totals.get('expense', -1))) - exp.quantize(Decimal('0.01'))) > Decimal('0.02'):
                stats_mismatches += 1

    cur.execute("SELECT COUNT(*) FROM budgets")
    budget_count = cur.fetchone()[0]
    cur.execute("SELECT COUNT(*) FROM transactions")
    tx_count = cur.fetchone()[0]
    conn.close()

    return {
        'confirmed_writes_checked': len(confirmed_writes),
        'client_duplicate_cids': duplicate_cids,
        'missing_writes': missing,
        'db_duplicate_writes': db_dups,
        'owner_mismatches': owner_mismatch,
        'amount_mismatches': amount_mismatch,
        'sampled_stats_users_checked': len(sampled_uids),
        'stats_mismatches': stats_mismatches,
        'final_transaction_count': tx_count,
        'final_budget_count': budget_count,
        'runtime_violations': runtime_violations[:20],
        'passed': (
            missing == 0
            and db_dups == 0
            and owner_mismatch == 0
            and amount_mismatch == 0
            and stats_mismatches == 0
            and len(runtime_violations) == 0
        ),
    }


def _print_stage_summary(stage: dict) -> None:
    dbw = stage['db_and_workers']
    print(
        f"  VUs={stage['vus']:4d} | RPS={stage['rps']:6.1f} | "
        f"2xx={stage['ok_2xx']:5d} 4xx={stage['http_4xx']:3d} 5xx={stage['http_5xx']:3d} to={stage['timeouts']:3d} ce={stage['conn_errors']:3d} | "
        f"P50={stage['p50_ms']:7.1f}ms P95={stage['p95_ms']:7.1f}ms P99={stage['p99_ms']:7.1f}ms | "
        f"CPU={stage['server_cpu_avg_pct']:5.1f}%/{stage['server_cpu_peak_pct']:5.1f}% RSS={stage['server_rss_peak_mb']:6.1f}MB | "
        f"DBq={dbw['queries']:6d} qP95={dbw['query_p95_ms']:5.2f}ms conn={dbw['connects']} lockErr={dbw['lock_errors']} "
        f"peakConn={dbw['peak_conns']} peakW={dbw['peak_workers']}/{dbw['configured_threads']} "
        f"queueP95={dbw['queue_wait_p95_ms']:7.1f}ms",
        flush=True,
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--serve-only', action='store_true')
    parser.add_argument('--tmp-dir', default='')
    parser.add_argument('--port', type=int, default=0)
    parser.add_argument('--threads', type=int, default=8)
    parser.add_argument('--users', type=int, default=1000)
    parser.add_argument('--txs-per-user', type=int, default=50)
    parser.add_argument('--stages', default='50,100,250,500,1000')
    parser.add_argument('--output', default='')
    args = parser.parse_args()

    if args.serve_only:
        _run_isolated_server(args.tmp_dir, args.port, args.threads, args.users, args.txs_per_user)
        return

    tmp_dir = tempfile.mkdtemp(prefix='rupees_loadtest_')
    port = _find_free_port()
    base_url = f'http://127.0.0.1:{port}'
    proc = None
    try:
        print(f'Starting isolated server on {base_url} (threads={args.threads}, users={args.users}, txs/user={args.txs_per_user})...', flush=True)
        proc = subprocess.Popen(
            [
                sys.executable, os.path.abspath(__file__),
                '--serve-only',
                '--tmp-dir', tmp_dir,
                '--port', str(port),
                '--threads', str(args.threads),
                '--users', str(args.users),
                '--txs-per-user', str(args.txs_per_user),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

        ready_line = ''
        deadline = time.time() + 120
        while time.time() < deadline:
            if proc.poll() is not None:
                err = proc.stderr.read()
                raise RuntimeError(f'Server exited early ({proc.returncode}): {err}')
            line = proc.stdout.readline()
            if line:
                if line.startswith('LOADTEST_READY'):
                    ready_line = line.strip()
                    break
        if not ready_line:
            raise RuntimeError('Timed out waiting for LOADTEST_READY')
        print(ready_line, flush=True)

        with open(os.path.join(tmp_dir, 'seed_manifest.json'), 'r', encoding='utf-8') as f:
            manifest = json.load(f)

        stage_defs = {
            50: (2.0, 15.0),
            100: (3.0, 15.0),
            250: (5.0, 15.0),
            500: (8.0, 20.0),
            1000: (10.0, 20.0),
        }
        requested = [int(x.strip()) for x in args.stages.split(',') if x.strip()]
        stage_results = []
        confirmed_writes: list[dict] = []
        runtime_violations: list[str] = []

        for vus in requested:
            ramp_s, sustain_s = stage_defs.get(vus, (5.0, 15.0))
            print(f'Running stage: {vus} VUs (ramp={ramp_s}s, sustain={sustain_s}s)...', flush=True)
            res = asyncio.run(_run_stage(
                base_url=base_url,
                users=manifest['users'],
                month_str=manifest['month_str'],
                vus=vus,
                ramp_s=ramp_s,
                sustain_s=sustain_s,
                server_pid=manifest['pid'],
                confirmed_writes=confirmed_writes,
                integrity_violations=runtime_violations,
            ))
            stage_results.append(res)
            _print_stage_summary(res)

        print('Running post-load financial integrity audit...', flush=True)
        integrity = asyncio.run(_audit_financial_integrity(
            base_url=base_url,
            db_path=manifest['db_path'],
            users=manifest['users'],
            confirmed_writes=confirmed_writes,
            runtime_violations=runtime_violations,
        ))
        print(f'Integrity audit passed={integrity["passed"]} writes={integrity["confirmed_writes_checked"]} missing={integrity["missing_writes"]} dups={integrity["db_duplicate_writes"]} stats_mismatches={integrity["stats_mismatches"]}', flush=True)

        report = {
            'timestamp': datetime.now(timezone.utc).isoformat(),
            'environment': {
                'threads': manifest['threads'],
                'num_users': manifest['num_users'],
                'txs_per_user': manifest['txs_per_user'],
                'seed_elapsed_s': manifest['seed_elapsed_s'],
                'pool_class': manifest['pool_class'],
                'engine_options': manifest['engine_options'],
                'sqlite_pragmas': manifest['sqlite_pragmas'],
            },
            'stages': stage_results,
            'integrity': integrity,
        }

        if args.output:
            os.makedirs(os.path.dirname(os.path.abspath(args.output)), exist_ok=True)
            with open(args.output, 'w', encoding='utf-8') as f:
                json.dump(report, f, indent=2)
            print(f'Saved results to {args.output}', flush=True)
    finally:
        if proc is not None and proc.poll() is None:
            try:
                import urllib.request
                req = urllib.request.Request(f'{base_url}/_loadtest/shutdown', method='POST')
                urllib.request.urlopen(req, timeout=3).read()
                proc.wait(timeout=5)
            except Exception:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except Exception:
                    proc.kill()
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == '__main__':
    main()
