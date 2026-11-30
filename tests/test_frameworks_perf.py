"""The framework benchmark refuses to time results that differ, and records the ones that match."""

from __future__ import annotations

from typing import Any

import pytest

from bench.frameworks_perf import Report, ResultMismatch


def _report() -> Report:
    """Return a two-round report, enough to exercise ``compare``."""
    return Report("test", repeat=2, large=1, packages=())


def _compare(plain: dict[str, Any], fast: dict[str, Any]) -> dict[str, Any]:
    """Compare two constant results through a report."""
    return _report().compare("small", "constant", lambda: plain, lambda: fast, min_sample_s=0.001)


def test_identical_results_are_timed() -> None:
    """Identical results produce a row with both medians and a speed-up."""
    row = _compare({"data": {"a": 1}}, {"data": {"a": 1}})
    assert row["identical"] is True
    assert row["speedup"] > 0
    assert row["native"] is None  # no FastExecutor was built by these calls


def test_differing_data_is_a_mismatch() -> None:
    """A different value in the with arm fails before anything is timed."""
    with pytest.raises(ResultMismatch, match="results differ"):
        _compare({"data": {"a": 1}}, {"data": {"a": 2}})


def test_differing_errors_are_a_mismatch() -> None:
    """An error only one arm reports is a mismatch."""
    with pytest.raises(ResultMismatch, match="results differ"):
        _compare({"data": {"a": 1}}, {"data": {"a": 1}, "errors": [{"message": "x"}]})


def test_identical_errors_are_not_a_benchmark() -> None:
    """Both arms failing the same way is not a workload: it must not be timed."""
    failed = {"data": None, "errors": [{"message": "x"}]}
    with pytest.raises(ResultMismatch, match="errors or no data"):
        _compare(failed, failed)
