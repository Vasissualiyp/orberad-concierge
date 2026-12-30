"""Recording, faults and concurrency of the fake backend's calls."""

from __future__ import annotations

import functools
import time
from collections.abc import Callable
from typing import Any


def backend_call(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Record one backend call, arm faults and track concurrency."""

    @functools.wraps(fn)
    def wrapper(self: Any, *args: Any, **kwargs: Any) -> Any:
        with self._lock:
            self.calls.append((fn.__name__, args, dict(kwargs)))
            self.in_flight += 1
            self.max_in_flight = max(self.max_in_flight, self.in_flight)
            fault = self._faults.pop(fn.__name__, None)
        try:
            if self.delay > 0:
                time.sleep(self.delay)
            if fault is not None:
                if isinstance(fault, BaseException):
                    raise fault
                if isinstance(fault, type) and issubclass(fault, BaseException):
                    raise fault()
                raise RuntimeError(str(fault))
            return fn(self, *args, **kwargs)
        finally:
            with self._lock:
                self.in_flight -= 1

    return wrapper
