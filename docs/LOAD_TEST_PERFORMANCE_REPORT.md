# Rupees Finance Tracker — 1,000 Concurrent Users Load Test & Targeted Optimization Report

**Date:** 2026-12-28  
**Environment:** Isolated local test harness (`scripts/load_test.py`) using temporary SQLite WAL database (`50,000` transactions, `1,000` synthetic users, `1,000` monthly budgets, `1,000` active sessions).  
**Production Safety:** Zero load tests were executed against `https://rupees-finance-tracker.onrender.com/`. No real user data, `.env`, or production databases were touched.

---

## A. Existing Architecture

| Layer | Configuration |
|---|---|
| **Backend** | Python 3.14 / Flask 3 + SQLAlchemy 2 + Gunicorn (`gthread`: `--workers 1 --threads 8` in `render.yaml` & `Procfile`) |
| **Frontend** | Server-rendered Jinja2 templates + vanilla JS (`dashboard.js`, `saas.js`, `motion.js`) with in-flight GET deduplication |
| **Database** | SQLAlchemy supporting PostgreSQL (`DATABASE_URL`) and local SQLite WAL fallback (`foreign_keys=ON`, `journal_mode=WAL`, `synchronous=NORMAL`, `busy_timeout=5000`) |
| **Connection Pooling** | Previously: SQLite defaulted to SQLAlchemy `QueuePool(pool_size=5, max_overflow=10)` (no explicit `pool_timeout`/`pool_recycle`). PostgreSQL used `pool_pre_ping=True, pool_recycle=280, pool_size=10, max_overflow=20` (no explicit `pool_timeout`). |
| **Security Controls Preserved** | Argon2id (`time_cost=3, memory_cost=65536, parallelism=4`), HS256 JWT + live DB `UserSession` revocation & `session_version`, CSRF double-submit, per-IP rate limiting, strict `user_id` data isolation |
| **Local Test Host** | AMD Ryzen 7 7445HS (6 cores / 12 logical), `15.27 GB` RAM, Windows |
| **Render Hosting (`render.yaml`)** | `plan: free` (`0.1` CPU share, `512 MB` RAM, `--workers 1 --threads 8`) |

> **Important distinction:** *1,000 concurrent virtual users (VUs)* with `1.0s–2.0s` think time and realistic mixed journeys (dashboard bursts, searches, writes, budgets, analytics, reports, 2% Argon2id logins) is **not** equal to *1,000 requests per second (RPS)*. Both metrics are reported separately below.

---

## B. Baseline Load-Test Results (`threads=8`, before fixes)

Harness config: `1,000` synthetic users, `50` tx/user (`50,000` rows), `1,000` budgets, `pool_class=QueuePool` (default `pool_size=5, max_overflow=10`), `seed_elapsed_s=4.03s`.

| Stage (VUs) | Elapsed (s) | ok 2xx | 4xx/5xx/TO/CE | ok RPS | P50 (ms) | P95 (ms) | P99 (ms) | Avg (ms) | CPU Avg/Peak (%) | Peak RSS (MB) | DB Queries | Query P95 (ms) | DB Connects | Lock Err | Worker Queue P95 (ms) |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **50** | 17.23 | 1,011 | 0/0/0/0 | 58.7 | 26.65 | 82.55 | 113.66 | 33.04 | 86.1 / 304.8 | 156.73 | 6,643 | 2.65 | 93 | 0 | 3.53 |
| **100** | 18.18 | 2,074 | 0/0/0/0 | 114.1 | 45.88 | 224.16 | 307.27 | 71.05 | 129.5 / 329.7 | 212.79 | 13,558 | 2.45 | 153 | 0 | 147.92 |
| **250** | 21.72 | 3,020 | 0/0/0/0 | 139.0 | 1,675.76 | 2,123.19 | 2,200.72 | 1,450.66 | 194.6 / 329.4 | 215.76 | 19,672 | 2.48 | 29 | 0 | 2,063.89 |
| **500** | 33.26 | 4,650 | 0/0/0/0 | 139.8 | 5,023.25 | 5,809.93 | 5,928.51 | 4,058.39 | 185.4 / 316.3 | 215.93 | 30,283 | 2.52 | 33 | 0 | 5,746.57 |
| **1,000** | 41.27 | 5,315 | 0/0/0/0 | 128.8 | 11,573.41 | 14,584.22 | 14,707.78 | 9,586.77 | 202.3 / 350.1 | 219.98 | 34,711 | 2.66 | 12 | 0 | 10,447.15 |

**Baseline Integrity Audit:** `passed=True` (`1,771` confirmed writes, `0` missing, `0` duplicates, `0` owner mismatches, `0` amount mismatches, `0` stats mismatches).

---

## C. First Bottleneck Discovered (Evidence-Based)

**Primary Bottleneck #1: Per-request CPU & SQL query amplification causing worker-thread saturation (`8/8` threads pinned at ~`139 RPS`).**

Evidence from baseline measurements and `cProfile`:
1. **Queue wait dominated latency above 100 VUs:**
   - At `250 VUs`: `avg_ms = 1,450.7ms`, **`queue_wait_avg = 1,397.3ms`** (**96.3%** of request time spent queued waiting for a worker thread).
   - At `500 VUs`: `avg_ms = 4,058.4ms`, **`queue_wait_avg = 4,002.8ms`** (**98.6%** queued).
   - DB queries themselves were fast (`query_p95_ms = 2.45–2.66ms`, `slow_queries_50ms = 0`, `lock_errors = 0`).
2. **6.57 SQL queries per HTTP request** (`6,643 / 1,011` at 50 VUs; `34,711 / 5,315` at 1,000 VUs):
   - Every authenticated request ran **5 queries before the route handler even started**: `User` lookup, `UserSession` lookup, lazy `Role` load, `UserSubscription` lookup, and static `FeatureEntitlement` lookup.
   - `GET /api/auth/me` alone took `24.34ms` avg unqueued at 50 VUs.
3. **Full ORM object hydration & repeated parsing in `services/transaction_service.py`:**
   - `cProfile` (100 reqs): `GET /api/stats` executed **782,001 Python calls** (`5,000` `_strptime` calls, `20,600` `to_decimal` calls converting each row's amount ~4×, `58,100` SQLAlchemy attribute `__get__` calls).
   - `GET /api/reports/summary` executed **1,060,101 Python calls** and loaded all user transactions **3 separate times** (`get_stats` + `get_monthly_data` + GST loop).
4. **Secondary finding (Cycle 3): SQLite `QueuePool(pool_size=5)` connection churn** above 5 concurrent threads caused `93–153` reconnects in Baseline and spiked to `574` reconnects at 1,000 VUs once Cycle 2 raised throughput.

---

## D. Targeted Fixes Implemented (One Cause Per Cycle)

### Cycle 1 — `services/entitlement_service.py` (Auth & Entitlement Query Amplification)
- Replaced separate `db.session.get(User)` + `UserSession.query` + lazy `User.role` queries with a **single JOIN + `joinedload(User.role)`** query inside `get_authenticated_user()` (also eager-loaded `User.role` on session fallback). Live `is_active`, `session_version`, `revoked_at`, and `expires_at` checks remain enforced on every request.
- Added a thread-safe, DB-URL-scoped 60-second TTL cache (`_get_plan_features`) + `clear_feature_entitlement_cache()` for the static `FeatureEntitlement` matrix. Live `UserSubscription` checks remain uncached so plan upgrades/cancellations take effect immediately.

### Cycle 2 — `services/transaction_service.py` (ORM Hydration & Triple-Loading)
- Added `_load_tx_tuples(user_id)` returning lightweight scalar column tuples `(type, amount, category, date, month, gst_amount)` instead of full ORM `Transaction` objects.
- Rewrote `get_stats()` as a **single pass** converting `to_decimal(amount)` once per row and using ISO date string comparisons (`fy_start_s <= d_str <= fy_end_s`) instead of per-row `datetime.strptime()` (preserving exact `Decimal` precision and rounding).
- Updated `get_monthly_data()` and `get_daily_data()` to read scalar tuples; replaced per-row `re.match` with fast fixed-length string validation.
- Updated `get_reports_summary()` to load `_load_tx_tuples()` **once** and pass `_rows` into `get_stats()` and `get_monthly_data()` (3 queries → 1 query).
- Skipped redundant `q.count()` in `get_transactions_paginated()` when `limit is None`.

### Cycle 3 — `db/database.py` (Connection Pool Churn & Explicit Timeouts)
- Configured explicit env-configurable pool settings for file-backed SQLite (`pool_size=16, max_overflow=16, pool_timeout=10, pool_recycle=1800`; skipped on `:memory:` SQLite for `StaticPool` compatibility) and explicit `pool_timeout=10` (plus `DB_POOL_SIZE` / `DB_MAX_OVERFLOW` / `DB_POOL_RECYCLE` / `DB_POOL_TIMEOUT` env overrides) for PostgreSQL.
- `render.yaml` and `Procfile` were intentionally kept at `--workers 1 --threads 8` to avoid OOM risk on Render Free Tier (`512 MB` RAM).

---

## E. Before-and-After Load-Test Comparison (`threads=8`)

### `cProfile` Micro-Benchmark (100 single-thread requests each)

| Endpoint | Before (calls / cumtime) | After Cycle 2 (calls / cumtime) | Improvement |
|---|---:|---:|---:|
| `GET /api/stats` | `782,001` calls / `0.570s` (`get_stats`: `0.210s`) | `466,101` calls / `0.374s` (`get_stats`: `0.069s`) | **`3.0×` faster** `get_stats`, `-40.4%` calls, `0` `_strptime` |
| `GET /api/reports/summary` | `1,060,101` calls / `0.802s` (`4.10ms/req`) | `511,001` calls / `0.420s` (`2.74ms/req`) | **`1.9×` faster**, `-51.8%` calls |

### Progressive Stage Comparison (Baseline → Cycle 1 → Cycle 2 → Cycle 3)

| Stage | Metric | Baseline | Cycle 1 (Auth JOIN + Cache) | Cycle 2 (Tuples + Single Pass) | Cycle 3 (DB Pool Fix) | Delta (Base → C3) |
|---|---|---:|---:|---:|---:|---:|
| **50 VUs** | ok RPS | 58.7 | 58.6 | 59.1 | **59.1** | +0.7% |
| | P50 / P95 (ms) | 26.65 / 82.55 | 20.27 / 72.26 | 11.16 / 31.86 | **12.68 / 35.35** | **-52% / -57%** |
| | CPU Avg (%) | 86.1 | 70.1 | 46.9 | **38.2** | **-56%** |
| | DB Queries / Connects | 6,643 / 93 | 3,639 / 83 | 3,415 / 50 | **3,415 / 7** | **-49% / -92%** |
| **100 VUs** | ok RPS | 114.1 | 112.9 | 116.8 | **118.1** | +3.5% |
| | P50 / P95 (ms) | 45.88 / 224.16 | 47.28 / 210.19 | 23.01 / 109.95 | **21.44 / 82.94** | **-53% / -63%** |
| | DB Queries / Connects | 13,558 / 153 | 7,310 / 138 | 7,022 / 186 | **7,072 / 0** | **-48% / -100%** |
| **250 VUs** | ok RPS | 139.0 | 131.0 | 178.3 | **205.7** | **+48.0%** |
| | P50 / P95 (ms) | 1,675.76 / 2,123.19 | 1,686.40 / 3,064.29 | 912.07 / 1,209.90 | **559.42 / 999.38** | **-67% / -53%** |
| | DB Queries / Connects | 19,672 / 29 | 10,276 / 35 | 12,485 / 51 | **13,972 / 0** | **-100% connects** |
| **500 VUs** | ok RPS | 139.8 | 148.0 | 190.9 | **197.1** | **+41.0%** |
| | P50 / P95 (ms) | 5,023.25 / 5,809.93 | 4,571.86 / 5,165.76 | 3,120.28 / 3,641.10 | **3,008.04 / 3,891.20** | **-40% / -33%** |
| | DB Queries / Connects | 30,283 / 33 | 17,077 / 22 | 19,881 / 88 | **20,563 / 0** | **-100% connects** |
| **1,000 VUs** | ok 2xx / ok RPS | 5,315 / 128.8 | 5,740 / 140.4 | 6,333 / 196.6 | **6,311 / 187.5** | **+45.6%** |
| | HTTP 4xx / 5xx / TO | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | **0 / 0 / 0** | — |
| | Client `conn_err` (*) | 0 | 182 | 6,553 | 5,474 | Windows port limit (*) |
| | P50 / P95 (ms) | 11,573.41 / 14,584.22 | 9,145.26 / 13,090.41 | 435.96 / 6,311.99 | **675.87 / 6,099.83** | Queue-bound |
| | DB Queries / Connects | 34,711 / 12 | 20,388 / 58 | 22,079 / 574 | **22,068 / 0** | **-100% connects** |
| | Worker Queue P95 (ms) | 10,447.15 | 9,024.60 | 5,999.62 | **5,990.03** | **-42.7%** |
| | Peak RSS (MB) | 219.98 | 229.83 | 254.43 | **220.10** | Stable |

*(\*) Exact error recorded in `loadtest_cycle3.json` for all `5,474` errors:*  
`ClientConnectorError: Cannot connect to host 127.0.0.1:60508 ssl:default [You were not connected because a duplicate name ...]`  
Because `BaseWSGIServer` closed each TCP socket after 1 request, completing ~`20,000` requests across Stages 1–5 exhausted Windows' default ~`16,384` loopback ephemeral `TIME_WAIT` ports during Stage 5. Zero HTTP 4xx, zero HTTP 5xx, zero timeouts, and zero SQLite lock errors occurred in any stage.

---

## F. Financial Data Integrity Under Load

| Run | Confirmed Writes Checked | Missing | DB Duplicates | Owner Mismatches | Amount Mismatches | Stats Decimal Mismatches | Result |
|---|---:|---:|---:|---:|---:|---:|---|
| Baseline | 1,771 | 0 | 0 | 0 | 0 | 0 | **PASS** |
| Cycle 1 | 1,817 | 0 | 0 | 0 | 0 | 0 | **PASS** |
| Cycle 2 | 2,334 | 0 | 0 | 0 | 0 | 0 | **PASS** |
| Cycle 3 | 2,415 | 0 | 0 | 0 | 0 | 0 | **PASS** |
| **Total** | **8,337** | **0** | **0** | **0** | **0** | **0** | **100% PASS** |

Automated regression suite (`pytest -v` including new `tests/test_load_integrity.py`): **`63 passed in 15.02s`** (concurrent writes & `client_request_id` deduplication, exact Decimal paisa rounding across `0.10 + 0.20`, `limit=None` & bounded pagination, SQLite/`:memory:`/PostgreSQL pool config, and live session revocation / `session_version` bump checks).

---

## G. Remaining Bottlenecks & Scalability Readiness

### Remaining Bottlenecks
1. **Worker Thread / GIL CPU Ceiling (`~190–206 ok RPS` per 8-thread process):** Still saturates at `peakW=8/8`, causing `queueP95 = 3.85s` at 500 VUs and `5.99s` at 1,000 VUs. Native Argon2id (`64 MB`, 4 threads) logins (~`2%` of traffic ≈ `4 logins/sec`) share CPU with request workers.
2. **Render Free Tier Compute (`0.1` CPU, `512 MB` RAM):** Our local 6-core host peaked at `~196%` CPU (~2 full cores) and `~220 MB` RSS. Render Free Tier will throttle heavily well below `50` simultaneous active users and is **not** sized for `1,000` concurrent users.
3. **Production Verification on Real PostgreSQL:** Local tests used SQLite WAL. Real PostgreSQL latency, connection limits, and network RTT must be verified in a staging Postgres environment before claiming full production SLA.

### PostgreSQL Connection Budget Math
Safe formula: `(instances × workers × (pool_size + max_overflow)) + admin/migration_headroom <= postgres_max_connections`
- Current `1 instance × 1 worker`: `DB_POOL_SIZE=10, DB_MAX_OVERFLOW=20` → max `30` connections (fits comfortably inside typical managed Postgres tiers).
- Scaled `2 instances × 2 workers = 4 workers`: set `DB_POOL_SIZE=5, DB_MAX_OVERFLOW=5` (`4 × 10 = 40` max) — **never** multiply defaults blindly!

### Architecture Recommendation Matrix

| Category | Item | Reason |
|---|---|---|
| **Required now (done in this PR)** | Auth JOIN + `FeatureEntitlement` TTL cache, tuple-based single-pass analytics, explicit DB pool sizing & timeouts | Proven `-49%` SQL queries, `3.0×` faster `get_stats`, `-100%` pool churn, `+48%` throughput at 250 VUs |
| **Required for 1,000 live VUs** | Paid Compute (e.g. Render Standard / 2+ instances with 2–4 Gunicorn workers), Managed PostgreSQL, Managed Redis (`REDIS_URL`) | Required for CPU headroom, RAM (`64 MB`/Argon2id login), durable multi-worker rate-limit/CAPTCHA/OTP state |
| **Recommended later** | Paginated default `GET /api/transactions?limit=50` on initial dashboard load; PgBouncer when worker count exceeds ~`8–10`; Linux `k6`/`locust` staging run against PostgreSQL | Cuts dashboard payload size for power users with thousands of rows; PgBouncer unnecessary until >100 total pool connections |
| **Unnecessary at current scale** | Kafka, microservices split, Google Analytics as perf monitor | Zero measured bottleneck justifies distributed event-bus or multi-service operational complexity |

---

## H. Final Verdict

### **`CONDITIONAL PASS`**

- **Why not `FAIL`:** Zero HTTP 4xx, zero HTTP 5xx, zero DB lock errors, zero connection pool churn (`conn=0`), stable memory (`220 MB` peak RSS), **100% financial data integrity across `8,337` verified concurrent writes**, and **`+41%` to `+48%` higher sustained throughput** (`~188–206 ok RPS`) with **`-52%` to `-67%` lower P50 latency** at 50–250 VUs.
- **Why not unconditional `PASS`:** On a single `1×8` Python process, `1,000` concurrent VUs still experience `~6.0s` worker-queue wait (`P95 = 6,099ms`), Render Free Tier (`0.1` CPU / `512 MB` RAM) cannot handle `1,000` concurrent users, Stage 5 local load generation hit Windows loopback `TIME_WAIT` ephemeral port exhaustion (`ERROR_DUP_NAME`), and tests ran against isolated SQLite WAL rather than staging PostgreSQL. Re-verify with Linux `k6`/`locust` against staging PostgreSQL + Redis + multi-worker compute before committing to a `1,000`-VU production SLA (`P95 < 500ms`).
