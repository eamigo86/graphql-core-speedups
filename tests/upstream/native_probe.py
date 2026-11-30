"""Count native usage of ``FastExecutor`` by proxying ``executor._native``."""

from __future__ import annotations

import types
from dataclasses import asdict, dataclass
from typing import Any

from graphql_core_speedups import FastExecutor, executor


@dataclass
class Counters:
    """Native usage counters."""

    executors: int = 0
    eligible_executors: int = 0
    native_completions: int = 0  # every call that did not abort, including those that raised
    raises: int = 0  # the subset of completions that ended in an exception for graphql-core
    aborts: int = 0


COUNTERS = Counters()
_saved: dict[str, Any] = {}


class _CountingPlan:
    """Wrap a native ``Plan`` and count how each ``complete`` call ends."""

    def __init__(self, real: Any) -> None:
        """Wrap ``real``.

        Args:
            real: The native ``Plan``.
        """
        self._real = real

    def complete(self, *args: Any) -> Any:
        """Complete a value natively and count the outcome.

        Args:
            *args: The arguments of ``Plan.complete``.

        Returns:
            The native result, or ``ABORT``.

        Raises:
            BaseException: Whatever the native walk propagates.
        """
        try:
            result = self._real.complete(*args)
        except BaseException:
            COUNTERS.native_completions += 1
            COUNTERS.raises += 1
            raise
        if result is executor.ABORT:
            COUNTERS.aborts += 1
        else:
            COUNTERS.native_completions += 1
        return result


def snapshot() -> dict[str, int]:
    """Return a copy of the counters.

    Returns:
        The counters as a plain dict.
    """
    return asdict(COUNTERS)


def install() -> None:
    """Replace ``executor._native`` with a counting proxy and count executors."""
    real = executor._native
    assert real is not None, "native extension is required"
    _saved["native"] = real
    _saved["init"] = FastExecutor.__init__
    orig_init = FastExecutor.__init__

    def counting_init(self: FastExecutor, *args: Any, **kwargs: Any) -> None:
        """Build the executor, then count it and its eligibility."""
        orig_init(self, *args, **kwargs)
        COUNTERS.executors += 1
        COUNTERS.eligible_executors += bool(self._fast)

    proxy = types.ModuleType("native_proxy")
    proxy.Plan = lambda *a: _CountingPlan(real.Plan(*a))  # type: ignore[attr-defined]
    executor._native = proxy
    FastExecutor.__init__ = counting_init  # type: ignore[method-assign]
    executor._global_plans.clear()  # plans built before the proxy are not counted


def uninstall() -> None:
    """Undo ``install``."""
    executor._native = _saved["native"]
    FastExecutor.__init__ = _saved["init"]  # type: ignore[method-assign]
    executor._global_plans.clear()
