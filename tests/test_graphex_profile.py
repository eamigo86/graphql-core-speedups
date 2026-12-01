"""Tests for the exclusive phase timer and the aggregation of the django-graphex profile."""

from __future__ import annotations

from collections.abc import Callable, Iterator

import pytest

from bench.graphex_profile import PhaseTimer, summarize


def _clock(*ticks: int) -> Callable[[], int]:
    """Return a fake clock that reads the given instants in order."""
    it: Iterator[int] = iter(ticks)
    return lambda: next(it)


def test_nested_phase_time_is_subtracted_from_the_parent() -> None:
    """The parent's time is exclusive of the instrumented phases it calls."""
    timer = PhaseTimer(_clock(0, 10, 40, 100))
    inner = timer.wrap("inner", lambda: "x")
    outer = timer.wrap("outer", inner)
    assert outer() == "x"
    assert timer.ns == {"outer": 70, "inner": 30}
    assert timer.calls == {"outer": 1, "inner": 1}


def test_repeated_calls_accumulate_time_and_count() -> None:
    """Two calls of one phase add up, and a grandchild is only charged to its direct parent."""
    # outer 0..100 holds inner 10..40 (which holds leaf 20..30) and inner 50..60.
    timer = PhaseTimer(_clock(0, 10, 20, 30, 40, 50, 60, 100))
    leaf = timer.wrap("leaf", lambda: None)
    first = timer.wrap("inner", leaf)
    second = timer.wrap("inner", lambda: None)
    outer = timer.wrap("outer", lambda: (first(), second()))
    outer()
    assert timer.ns == {"leaf": 10, "inner": 20 + 10, "outer": 100 - 30 - 10}
    assert timer.calls == {"leaf": 1, "inner": 2, "outer": 1}


def test_a_raising_phase_still_closes_and_reset_clears() -> None:
    """The timer pops its frame on an exception, so the next call is not nested in the failure."""
    timer = PhaseTimer(_clock(0, 5, 10, 20))

    def boom() -> None:
        raise ValueError

    failing = timer.wrap("a", boom)
    with pytest.raises(ValueError):
        failing()
    timer.wrap("b", lambda: None)()
    assert timer.ns == {"a": 5, "b": 10}
    timer.reset()
    assert timer.ns == {} and timer.calls == {}


def test_summarize_takes_medians_and_derives_other() -> None:
    """``other`` is the total minus the phases; medians, shares and call counts per phase."""
    samples = [
        {
            "total_ns": 100_000_000,
            "ns": {"orm": 30_000_000, "execute": 50_000_000},
            "calls": {"orm": 2},
        },
        {
            "total_ns": 200_000_000,
            "ns": {"orm": 60_000_000, "execute": 100_000_000},
            "calls": {"orm": 2},
        },
        {
            "total_ns": 150_000_000,
            "ns": {"orm": 45_000_000, "execute": 75_000_000},
            "calls": {"orm": 2},
        },
    ]
    out = summarize(samples, ("orm", "parse", "execute", "other"))
    assert out["total_ms"] == 150.0
    phases = out["phases"]
    assert phases["orm"] == {"ms": 45.0, "pct": 30.0, "calls": 2}
    assert phases["execute"]["ms"] == 75.0
    assert phases["parse"] == {"ms": 0.0, "pct": 0.0, "calls": 0}
    assert phases["other"] == {"ms": 30.0, "pct": 20.0, "calls": 0}


def test_a_disabled_timer_calls_through_and_records_nothing() -> None:
    """The resolver wrappers stay in the schema; ``enabled = False`` makes them inert."""
    timer = PhaseTimer(_clock())  # a clock that raises StopIteration if it were read
    timer.enabled = False
    assert timer.wrap("a", lambda x: x + 1)(1) == 2
    assert timer.ns == {} and timer.calls == {}
