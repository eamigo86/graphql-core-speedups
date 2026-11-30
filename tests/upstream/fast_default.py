"""Pytest plugin: make ``FastExecutor`` graphql-core's default executor and count native usage."""

from __future__ import annotations

import importlib
import json
import sys
from collections.abc import Generator
from pathlib import Path
from typing import Any

import pytest
from graphql_core_speedups import FastExecutor

from tests.upstream import native_probe

# ``graphql.execution.execute`` the attribute is the function; we need the module.
execute_module: Any = importlib.import_module("graphql.execution.execute")
RESULTS = Path(__file__).resolve().parents[2] / ".upstream/results/native.json"
_state: dict[str, Any] = {"tests": 0, "native_tests": 0}


@pytest.hookimpl(tryfirst=True)
def pytest_load_initial_conftests() -> None:
    """Free the ``tests`` package name for graphql-core's checkout, which has its own.

    The plugin and ``native_probe`` stay alive through their references.
    """
    for name in [n for n in sys.modules if n == "tests" or n.startswith("tests.")]:
        if name != __name__:
            del sys.modules[name]


def pytest_configure(config: pytest.Config) -> None:
    """Install the counting proxy and patch the default executor."""
    native_probe.install()
    _state["original"] = execute_module.IncrementalExecutor
    execute_module.IncrementalExecutor = FastExecutor


def pytest_unconfigure(config: pytest.Config) -> None:
    """Restore the default executor and the native module."""
    execute_module.IncrementalExecutor = _state["original"]
    native_probe.uninstall()


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item: pytest.Item) -> Generator[None, Any, Any]:
    """Record whether the test made at least one native completion."""
    before = native_probe.COUNTERS.native_completions
    try:
        return (yield)
    finally:
        _state["tests"] += 1
        _state["native_tests"] += native_probe.COUNTERS.native_completions > before


def pytest_sessionfinish(session: pytest.Session) -> None:
    """Write the counters to ``native.json``."""
    RESULTS.parent.mkdir(parents=True, exist_ok=True)
    data = native_probe.snapshot() | {
        "tests": _state["tests"],
        "tests_with_native_completion": _state["native_tests"],
    }
    RESULTS.write_text(json.dumps(data, indent=2) + "\n")
