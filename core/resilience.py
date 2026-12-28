"""Resilience primitives: thread-safe circuit breakers and safe idempotent retries with jitter."""
import random
import threading
import time


class CircuitOpenError(RuntimeError):
    """Raised when an external dependency circuit breaker is open."""


class CircuitBreaker:
    """Thread-safe three-state circuit breaker (CLOSED -> OPEN -> HALF_OPEN)."""

    def __init__(self, name: str, failure_threshold: int = 5, recovery_timeout: float = 30.0):
        self.name = name
        self.failure_threshold = max(1, int(failure_threshold))
        self.recovery_timeout = max(1.0, float(recovery_timeout))
        self._lock = threading.Lock()
        self._state = 'CLOSED'
        self._failures = 0
        self._opened_at = 0.0

    @property
    def state(self) -> str:
        with self._lock:
            if self._state == 'OPEN' and (time.monotonic() - self._opened_at) >= self.recovery_timeout:
                self._state = 'HALF_OPEN'
            return self._state

    def before_call(self) -> None:
        if self.state == 'OPEN':
            raise CircuitOpenError(f'Service "{self.name}" is temporarily unavailable (circuit open).')

    def record_success(self) -> None:
        with self._lock:
            self._failures = 0
            self._state = 'CLOSED'

    def record_failure(self) -> None:
        with self._lock:
            self._failures += 1
            if self._failures >= self.failure_threshold or self._state == 'HALF_OPEN':
                self._state = 'OPEN'
                self._opened_at = time.monotonic()

    def reset(self) -> None:
        with self._lock:
            self._failures = 0
            self._state = 'CLOSED'
            self._opened_at = 0.0


_BREAKERS: dict[str, CircuitBreaker] = {}
_BREAKERS_LOCK = threading.Lock()


def get_breaker(name: str, failure_threshold: int = 5, recovery_timeout: float = 30.0) -> CircuitBreaker:
    with _BREAKERS_LOCK:
        br = _BREAKERS.get(name)
        if br is None:
            br = CircuitBreaker(name, failure_threshold=failure_threshold, recovery_timeout=recovery_timeout)
            _BREAKERS[name] = br
        return br


def resilient_call(breaker: CircuitBreaker, fn, *, retries: int = 0, base_delay: float = 0.15, idempotent: bool = False):
    """Execute fn guarded by circuit breaker; only retry when idempotent=True."""
    breaker.before_call()
    attempts = (1 + max(0, int(retries))) if idempotent else 1
    last_exc = None
    for idx in range(attempts):
        try:
            result = fn()
            breaker.record_success()
            return result
        except Exception as exc:
            last_exc = exc
            if idx + 1 < attempts:
                jitter = random.uniform(0.0, base_delay * 0.5)
                time.sleep(base_delay * (2 ** idx) + jitter)
                continue
            breaker.record_failure()
            raise last_exc
