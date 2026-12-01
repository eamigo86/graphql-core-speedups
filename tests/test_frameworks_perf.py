"""The framework benchmark refuses to time results that differ, and records the ones that match."""

from __future__ import annotations

import sys
from typing import Any

import pytest

from bench import _harness as harness
from bench import frameworks_perf
from bench.frameworks_perf import Report, ResultMismatch, machine_line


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


def _linux_env(**over: Any) -> dict[str, Any]:
    """Return an ``environment()`` mapping as a Linux runner reports it."""
    env: dict[str, Any] = {
        "python_version": "3.12.1",
        "cpu_brand": "AMD EPYC 7763 64-Core Processor",
        "cpu_count": 4,
        "os": "Linux",
        "os_release": "6.8.0-azure",
        "power_source": None,
    }
    env.update(over)
    return env


def test_machine_line_on_linux_has_no_power_or_none() -> None:
    """Linux has no ``pmset``: the header names the CPU and drops the power clause."""
    line = machine_line(_linux_env())
    assert line == "python 3.12.1, AMD EPYC 7763 64-Core Processor (4 cpus), Linux 6.8.0-azure"


def test_machine_line_on_macos_is_unchanged() -> None:
    """The Darwin header keeps the power source."""
    line = machine_line(
        _linux_env(cpu_brand="Apple M3 Max", os="Darwin", os_release="25.0", power_source="AC")
    )
    assert line == "python 3.12.1, Apple M3 Max (4 cpus), Darwin 25.0, power: AC"


def test_machine_line_with_unknown_cpu_falls_back_to_machine() -> None:
    """A CPU that cannot be named is reported as ``unknown CPU``, never ``None``."""
    assert "unknown CPU" in machine_line(_linux_env(cpu_brand=None))


def test_cpu_brand_on_linux_falls_back_to_lscpu(monkeypatch: pytest.MonkeyPatch) -> None:
    """An aarch64 ``/proc/cpuinfo`` has no ``model name``: ``lscpu`` supplies it."""
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(harness, "_read_cpuinfo", lambda: "processor\t: 0\nBogoMIPS\t: 50\n")
    monkeypatch.setattr(
        harness, "_run", lambda *cmd: "Architecture: aarch64\nModel name:   Neoverse-N1\n"
    )
    assert harness._cpu_brand() == "Neoverse-N1"


class _SetupCalled(Exception):
    """Stops ``django_graphex`` once it has configured Django."""


def test_django_graphex_pages_the_whole_large_list(monkeypatch: pytest.MonkeyPatch) -> None:
    """django-graphex's default page size (100) would cut ``large`` to 100 of its persons.

    The harness raises ``DEFAULT_PAGE_SIZE`` to the number of persons, so the list query returns
    all of them, as in the other frameworks.
    """
    seen: dict[str, Any] = {}

    def setup(*apps: str, **extra: Any) -> None:
        seen.update(extra)
        raise _SetupCalled

    monkeypatch.setattr(frameworks_perf, "_django_setup", setup)
    with pytest.raises(_SetupCalled):
        frameworks_perf.django_graphex(Report("test", repeat=2, large=5000, packages=()))
    assert seen["DJANGO_GRAPHEX"] == {"DEFAULT_PAGE_SIZE": 5000}


def test_django_orm_is_a_registered_django_only_case() -> None:
    """``django-orm`` is the DB-backed control of the plain ``django`` case: same package set."""
    run, packages = frameworks_perf.FRAMEWORKS["django-orm"]
    assert run is frameworks_perf.django_orm
    assert packages == frameworks_perf.FRAMEWORKS["django"][1] == ("django",)


def test_django_orm_serves_without_middleware(monkeypatch: pytest.MonkeyPatch) -> None:
    """The ORM case configures Django like the plain ``django`` case: own urlconf, no middleware."""
    seen: dict[str, Any] = {}

    def setup(*apps: str, **extra: Any) -> None:
        seen.update(extra)
        raise _SetupCalled

    monkeypatch.setattr(frameworks_perf, "_django_setup", setup)
    with pytest.raises(_SetupCalled):
        frameworks_perf.django_orm(Report("test", repeat=2, large=10, packages=()))
    assert seen["ROOT_URLCONF"] == "perfapp.urls"
    assert seen["MIDDLEWARE"] == []
