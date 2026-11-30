"""``graphql_core_speedups`` must degrade to plain graphql-core on untested graphql-core."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap

import pytest

OVERRIDE = "GRAPHQL_CORE_SPEEDUPS_ALLOW_UNTESTED"
PLAIN_CALLS = 5  # items, then name and n for each of the two items

PROBE = """
import json, sys, warnings
import graphql
# SETUP
from graphql.execution.incremental.incremental_executor import IncrementalExecutor

calls = [0]
original = IncrementalExecutor.execute_field

def spy(self, *args):
    calls[0] += 1
    return original(self, *args)

with warnings.catch_warnings(record=True) as caught:
    warnings.simplefilter("always")
    import graphql_core_speedups as g
    import graphql_core_speedups.executor as executor
messages = [str(w.message) for w in caught if issubclass(w.category, RuntimeWarning)]

schema = graphql.build_schema(
    "type Query { items: [Item!]! } type Item { name: String! n: Int! }"
)
root = {"items": [{"name": "a", "n": 1}, {"name": "b", "n": 2}]}
document = graphql.parse("{ items { name n } }")
plain = graphql.execute_sync(schema, document, root)
IncrementalExecutor.execute_field = spy
fast = graphql.execute_sync(schema, document, root, executor_class=g.FastExecutor)
assert fast.formatted == plain.formatted, (fast, plain)
native = executor._native is not None
print(json.dumps({"warnings": messages, "native": native, "calls": calls[0]}))
"""


def probe(setup: str = "", env: dict[str, str] | None = None) -> dict[str, object]:
    """Import the package in a fresh interpreter and report what happened.

    Args:
        setup: Python run after ``import graphql`` and before the package import.
        env: Environment variables to set on top of a clean copy of the current one.

    Returns:
        The warnings raised on import, whether the native module is in use, and how many fields
        graphql-core's own ``execute_field`` resolved in a ``FastExecutor`` run.
    """
    environ = {k: v for k, v in os.environ.items() if k != OVERRIDE} | (env or {})
    code = PROBE.replace("# SETUP", textwrap.dedent(setup))
    out = subprocess.run(
        [sys.executable, "-c", code], check=True, capture_output=True, text=True, env=environ
    )
    result: dict[str, object] = json.loads(out.stdout.splitlines()[-1])
    return result


# A release neither tested nor present, so the check can only come from the version string.
UNTESTED = "graphql.__version__ = '3.3.99'"


def test_tested_version_is_native_and_silent() -> None:
    """The installed, tested release warns about nothing and completes natively."""
    result = probe()
    assert result["warnings"] == []
    assert result["native"] is True
    assert isinstance(result["calls"], int)
    assert result["calls"] < PLAIN_CALLS  # plain graphql-core resolves 1 + 2 * 2 fields


def test_untested_version_warns_once_and_falls_back() -> None:
    """An untested release warns once, names the way out, and runs as plain IncrementalExecutor."""
    result = probe(UNTESTED)
    warnings = result["warnings"]
    assert isinstance(warnings, list)
    assert len(warnings) == 1
    assert "3.3.99" in warnings[0]
    assert "3.3.1" in warnings[0]
    assert "3.3.2" in warnings[0]
    assert OVERRIDE in warnings[0]
    assert result["native"] is False
    assert result["calls"] == PLAIN_CALLS


def test_override_forces_the_native_path_on_an_untested_version() -> None:
    """The environment override keeps the native path and the warning silent."""
    result = probe(UNTESTED, {OVERRIDE: "1"})
    assert result["warnings"] == []
    assert result["native"] is True
    assert isinstance(result["calls"], int)
    assert result["calls"] < PLAIN_CALLS


@pytest.mark.parametrize("value", ["0", "", "yes"])
def test_only_one_enables_the_override(value: str) -> None:
    """Any value other than ``1`` leaves the guard in place."""
    result = probe(UNTESTED, {OVERRIDE: value})
    assert result["native"] is False
    assert len(result["warnings"]) == 1  # type: ignore[arg-type]


def test_moved_internal_degrades_instead_of_failing_the_import() -> None:
    """A tested version whose internal module moved warns and falls back."""
    result = probe("sys.modules['graphql.execution.collect_fields'] = None")
    warnings = result["warnings"]
    assert isinstance(warnings, list)
    assert len(warnings) == 1
    assert "collect_fields" in warnings[0]
    assert result["native"] is False
    assert result["calls"] == PLAIN_CALLS


def test_moved_internal_is_not_rescued_by_the_override() -> None:
    """The override trusts the version, not a broken import: the fallback stays."""
    result = probe("sys.modules['graphql.execution.collect_fields'] = None", {OVERRIDE: "1"})
    assert result["native"] is False
    assert len(result["warnings"]) == 1  # type: ignore[arg-type]
