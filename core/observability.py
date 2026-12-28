"""Structured JSON logging and OpenTelemetry-compatible distributed tracing."""
import json
import logging
import secrets
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from flask import current_app, g, has_app_context, has_request_context, request

try:
    from opentelemetry import trace as otel_trace
except ImportError:
    otel_trace = None

SENSITIVE_KEYS = {
    'password', 'new_password', 'current_password', 'repeat_password',
    'otp', 'otp_code', 'token', 'access_token', 'refresh_token',
    'secret', 'api_key', 'authorization', 'cookie', 'set-cookie',
    'purchase_token', 'totp_code', 'cvv', 'pin', 'upi_pin',
}


def redact_dict(payload: dict | None) -> dict:
    if not isinstance(payload, dict):
        return {}
    out = {}
    for k, v in payload.items():
        if str(k).strip().lower() in SENSITIVE_KEYS:
            out[k] = '[REDACTED]'
        elif isinstance(v, dict):
            out[k] = redact_dict(v)
        elif isinstance(v, list):
            out[k] = [redact_dict(x) if isinstance(x, dict) else x for x in v]
        else:
            out[k] = v
    return out


def _parse_traceparent(header_val: str | None) -> tuple[str, str]:
    raw = (header_val or '').strip()
    parts = raw.split('-')
    if len(parts) == 4 and len(parts[1]) == 32 and len(parts[2]) == 16:
        return parts[1].lower(), secrets.token_hex(8)
    return secrets.token_hex(16), secrets.token_hex(8)


def start_request_trace():
    """Initialize request_id, trace_id, span_id, and start timer on flask.g."""
    g.req_start_ts = time.perf_counter()
    req_id = (request.headers.get('X-Request-Id') or '').strip()[:64]
    g.request_id = req_id or f"req_{secrets.token_hex(8)}"
    trace_id, span_id = _parse_traceparent(request.headers.get('traceparent'))
    g.trace_id = trace_id
    g.span_id = span_id


def emit_structured_log(level: str, event: str, **fields) -> None:
    """Emit a single-line JSON structured log without exposing sensitive fields."""
    env = current_app.config.get('ENVIRONMENT', 'development') if has_app_context() else 'development'
    record = {
        'timestamp': datetime.now(timezone.utc).isoformat(),
        'level': level.upper(),
        'service': 'rupees-finance-tracker',
        'environment': env,
        'event': event,
    }
    if has_request_context():
        record['request_id'] = getattr(g, 'request_id', None)
        record['trace_id'] = getattr(g, 'trace_id', None)
        record['span_id'] = getattr(g, 'span_id', None)
        record['method'] = request.method
        record['endpoint'] = request.path
    record.update(redact_dict(fields))

    logger = current_app.logger if has_app_context() else logging.getLogger('rupees')
    msg = json.dumps(record, default=str)
    lvl = level.upper()
    if lvl == 'ERROR':
        logger.error(msg)
    elif lvl == 'WARNING':
        logger.warning(msg)
    else:
        logger.info(msg)


def finish_request_trace(response):
    """Attach correlation headers and emit structured HTTP access log."""
    start = getattr(g, 'req_start_ts', None)
    duration_ms = round((time.perf_counter() - start) * 1000, 2) if start is not None else 0.0
    req_id = getattr(g, 'request_id', None)
    trace_id = getattr(g, 'trace_id', None)
    span_id = getattr(g, 'span_id', None)

    if req_id:
        response.headers.setdefault('X-Request-Id', req_id)
    if trace_id and span_id:
        response.headers.setdefault('X-Trace-Id', trace_id)
        response.headers.setdefault('traceparent', f'00-{trace_id}-{span_id}-01')

    status_code = getattr(response, 'status_code', 200)
    err_cat = 'server_error' if status_code >= 500 else ('client_error' if status_code >= 400 else None)
    if not (has_app_context() and current_app.config.get('TESTING')):
        level = 'ERROR' if status_code >= 500 else ('WARNING' if duration_ms > 500 else 'INFO')
        emit_structured_log(
            level,
            'http_request',
            http_status=status_code,
            duration_ms=duration_ms,
            error_category=err_cat,
        )
    return response


@contextmanager
def traced_span(name: str, attributes: dict | None = None):
    """Context manager creating an OpenTelemetry span when SDK is installed plus duration timing."""
    start = time.perf_counter()
    safe_attrs = redact_dict(attributes or {})
    if otel_trace is not None:
        tracer = otel_trace.get_tracer('rupees-finance-tracker')
        with tracer.start_as_current_span(name) as span:
            for k, v in safe_attrs.items():
                span.set_attribute(str(k), str(v))
            yield span
    else:
        yield None
    elapsed_ms = round((time.perf_counter() - start) * 1000, 2)
    if elapsed_ms > 500 and not (has_app_context() and current_app.config.get('TESTING')):
        emit_structured_log('WARNING', 'slow_operation', span_name=name, duration_ms=elapsed_ms, **safe_attrs)
