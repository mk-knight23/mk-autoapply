"""Resource-aware dispatcher for public job discovery.

Implements the engineering pattern adopted from Crawl4AI (``MemoryAdaptiveDispatcher``):
bounded concurrency, streaming results, per-origin rate limiting, retry budgets, cooldowns,
backpressure and graceful cancellation — plus admission gated by MK AutoApply's existing
resource governor (``core.orchestration.resources``).

Deliberately stdlib-only and thread-based: the engine's Playwright workers are synchronous,
so a thread pool avoids nested asyncio loops while keeping network/parse concurrency bounded.
No nested browser pools: providers handed to this dispatcher must be browser-free unless an
explicit browser worker is passed in by the caller.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Iterator
from urllib.parse import urlparse


class DiscoveryProviderError(Exception):
    """Base provider error; ``retryable`` decides whether the dispatcher retries."""

    retryable = False

    def __init__(self, message: str, *, retryable: bool | None = None, status: int | None = None):
        super().__init__(message)
        if retryable is not None:
            self.retryable = retryable
        self.status = status


class RetryableError(DiscoveryProviderError):
    retryable = True


class RateLimitError(DiscoveryProviderError):
    retryable = True

    def __init__(self, message: str = "rate limited", *, status: int = 429, retry_after: float | None = None):
        super().__init__(message, retryable=True, status=status)
        self.retry_after = retry_after


class PermanentError(DiscoveryProviderError):
    retryable = False


def host_of(item: Any) -> str:
    """Extract a rate-limit origin key from a URL string or dict item."""
    url = item if isinstance(item, str) else (item.get("url") or item.get("apply_url") or "") if isinstance(item, dict) else ""
    try:
        return (urlparse(str(url)).hostname or "").lower()
    except ValueError:
        return ""


class _OriginGate:
    """Per-origin concurrency + minimum interval + cooldown gate."""

    def __init__(self, concurrency: int = 1, min_interval_sec: float = 0.0):
        self._sem = threading.BoundedSemaphore(max(1, int(concurrency)))
        self._interval = max(0.0, float(min_interval_sec))
        self._lock = threading.Lock()
        self._next_allowed = 0.0
        self._cooldown_until = 0.0

    def acquire(self, cancel: threading.Event | None = None) -> bool:
        while True:
            with self._lock:
                now = time.monotonic()
                wait_for = 0.0
                if now < self._cooldown_until:
                    wait_for = self._cooldown_until - now
                elif now < self._next_allowed:
                    wait_for = self._next_allowed - now
                else:
                    self._next_allowed = now + self._interval
                    break
            if cancel is not None and cancel.is_set():
                return False
            time.sleep(min(wait_for, 0.25) if wait_for else 0.01)
        if cancel is not None and cancel.is_set():
            return False
        self._sem.acquire()
        return True

    def release(self) -> None:
        self._sem.release()

    def cool_down(self, seconds: float) -> None:
        with self._lock:
            self._cooldown_until = max(self._cooldown_until, time.monotonic() + max(0.0, float(seconds)))


@dataclass
class DispatcherStats:
    total: int = 0
    processed: int = 0
    succeeded: int = 0
    failed: int = 0
    retried: int = 0
    rate_limited: int = 0
    cancelled: bool = False
    throttled_samples: int = 0
    max_inflight: int = 0
    elapsed_sec: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "total": self.total,
            "processed": self.processed,
            "succeeded": self.succeeded,
            "failed": self.failed,
            "retried": self.retried,
            "rate_limited": self.rate_limited,
            "cancelled": self.cancelled,
            "throttled_samples": self.throttled_samples,
            "max_inflight": self.max_inflight,
            "elapsed_sec": round(self.elapsed_sec, 3),
        }


@dataclass
class DispatchOutcome:
    item: Any
    ok: bool
    result: Any = None
    error: str = ""
    attempts: int = 1
    origin: str = ""


class AdaptiveDispatcher:
    """Bounded, streaming, memory-adaptive work dispatcher."""

    def __init__(
        self,
        *,
        max_concurrency: int = 4,
        per_origin_concurrency: int = 1,
        per_origin_min_interval_sec: float = 0.0,
        max_attempts: int = 3,
        backoff_sec: float = 0.5,
        rate_limit_cooldown_sec: float = 30.0,
        admission: Callable[[], bool] | None = None,
        cancel_event: threading.Event | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.max_concurrency = max(1, int(max_concurrency))
        self.per_origin_concurrency = max(1, int(per_origin_concurrency))
        self.per_origin_min_interval_sec = max(0.0, float(per_origin_min_interval_sec))
        self.max_attempts = max(1, int(max_attempts))
        self.backoff_sec = max(0.0, float(backoff_sec))
        self.rate_limit_cooldown_sec = max(0.0, float(rate_limit_cooldown_sec))
        self.admission = admission
        self.cancel_event = cancel_event or threading.Event()
        self._sleep = sleep
        self._gates: dict[str, _OriginGate] = {}
        self._gates_lock = threading.Lock()

    def _gate(self, origin: str) -> _OriginGate:
        with self._gates_lock:
            gate = self._gates.get(origin)
            if gate is None:
                gate = _OriginGate(self.per_origin_concurrency, self.per_origin_min_interval_sec)
                self._gates[origin] = gate
            return gate

    def _admitted(self) -> bool:
        if self.admission is None:
            return True
        try:
            return bool(self.admission())
        except Exception:
            return True

    def _run_one(self, item: Any, worker: Callable[[Any], Any], stats: DispatcherStats) -> DispatchOutcome:
        origin = host_of(item)
        attempt = 0
        while True:
            attempt += 1
            if self.cancel_event.is_set():
                return DispatchOutcome(item=item, ok=False, error="cancelled", attempts=attempt - 1, origin=origin)
            gate = self._gate(origin) if origin else None
            acquired = False
            try:
                if gate is not None:
                    if not gate.acquire(self.cancel_event):
                        return DispatchOutcome(item=item, ok=False, error="cancelled", attempts=attempt - 1, origin=origin)
                    acquired = True
                result = worker(item)
                return DispatchOutcome(item=item, ok=True, result=result, attempts=attempt, origin=origin)
            except DiscoveryProviderError as exc:
                if isinstance(exc, RateLimitError):
                    stats.rate_limited += 1
                    cooldown = exc.retry_after if exc.retry_after is not None else self.rate_limit_cooldown_sec
                    if gate is not None:
                        gate.cool_down(cooldown)
                    if cooldown > 0:
                        self._sleep(min(cooldown, 1.0))
                if not exc.retryable or attempt >= self.max_attempts:
                    return DispatchOutcome(item=item, ok=False, error=f"{type(exc).__name__}: {exc}", attempts=attempt, origin=origin)
                stats.retried += 1
                self._sleep(min(self.backoff_sec * (2 ** (attempt - 1)), 8.0))
                continue
            except Exception as exc:  # noqa: BLE001 - provider failures must not kill the run
                return DispatchOutcome(item=item, ok=False, error=f"{type(exc).__name__}: {exc}", attempts=attempt, origin=origin)
            finally:
                if acquired and gate is not None:
                    gate.release()

    def stream(
        self,
        items: Iterable[Any],
        worker: Callable[[Any], Any],
        *,
        stats: DispatcherStats | None = None,
    ) -> Iterator[DispatchOutcome]:
        """Yield outcomes as they complete; never holds more than ``max_concurrency`` in flight."""
        stats = stats or DispatcherStats()
        started = time.monotonic()
        pending: deque[Any] = deque(items)
        stats.total = len(pending)
        inflight: dict[Future, Any] = {}
        executor = ThreadPoolExecutor(max_workers=self.max_concurrency, thread_name_prefix="mk-discovery")
        try:
            while pending or inflight:
                if self.cancel_event.is_set():
                    stats.cancelled = True
                    pending.clear()
                while pending and len(inflight) < self.max_concurrency:
                    if self.cancel_event.is_set():
                        stats.cancelled = True
                        pending.clear()
                        break
                    if not self._admitted():
                        stats.throttled_samples += 1
                        break
                    item = pending.popleft()
                    fut = executor.submit(self._run_one, item, worker, stats)
                    inflight[fut] = item
                    stats.max_inflight = max(stats.max_inflight, len(inflight))
                if not inflight:
                    if not pending:
                        break
                    if self.cancel_event.is_set():
                        stats.cancelled = True
                        break
                    if not self._admitted():
                        stats.throttled_samples += 1
                        self._sleep(0.05)
                    continue
                done, _ = wait(list(inflight.keys()), timeout=0.2, return_when=FIRST_COMPLETED)
                for fut in done:
                    inflight.pop(fut, None)
                    try:
                        outcome = fut.result()
                    except Exception as exc:  # pragma: no cover - defensive
                        outcome = DispatchOutcome(item=None, ok=False, error=f"dispatcher_error: {exc}")
                    stats.processed += 1
                    if outcome.ok:
                        stats.succeeded += 1
                    else:
                        stats.failed += 1
                    yield outcome
                stats.max_inflight = max(stats.max_inflight, len(inflight))
                if not done and self._admitted() is False:
                    # throttle: brief backoff instead of busy-spinning
                    self._sleep(0.05)
        finally:
            stats.elapsed_sec = time.monotonic() - started
            executor.shutdown(wait=True, cancel_futures=True)

    def run(
        self,
        items: Iterable[Any],
        worker: Callable[[Any], Any],
        *,
        on_result: Callable[[DispatchOutcome], None] | None = None,
    ) -> tuple[list[DispatchOutcome], DispatcherStats]:
        """Materialize a streaming run, optionally invoking ``on_result`` per outcome."""
        stats = DispatcherStats()
        outcomes: list[DispatchOutcome] = []
        for outcome in self.stream(items, worker, stats=stats):
            outcomes.append(outcome)
            if on_result is not None:
                on_result(outcome)
        return outcomes, stats
