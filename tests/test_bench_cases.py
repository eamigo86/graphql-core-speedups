"""Correctness of the benchmark cases that are not fully native."""

from __future__ import annotations

from typing import Any

import pytest
from graphql.execution.incremental.incremental_executor import IncrementalExecutor
from graphql_core_speedups import FastExecutor

from bench import large_response, mixed, small_query
from bench.compare import CRITERIA
from bench.native_resolvers_ab import Delegating
from bench.run import BUILDERS


def test_mixed_case_matches_and_its_plain_subtrees_run_natively(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The mixed case is identical to plain, and only its custom-resolver fields reach graphql-core.

    Args:
        monkeypatch: The pytest monkeypatch fixture.
    """
    n = 10
    case = mixed.build(n)
    plain = case.execute()
    case.check(plain)

    calls = [0]
    original = IncrementalExecutor.execute_field

    def spy(self: IncrementalExecutor, *args: Any) -> Any:
        """Count and delegate."""
        calls[0] += 1
        return original(self, *args)

    monkeypatch.setattr(IncrementalExecutor, "execute_field", spy)
    fast = case.execute(FastExecutor)
    assert fast.formatted == plain.formatted
    # The custom ``name`` of each person and pet is called by the native walk: only the root
    # field reaches graphql-core.
    assert calls == [1]
    calls[0] = 0
    assert case.execute(Delegating).formatted == plain.formatted
    # With delegation: the root field and the custom ``name`` of each person and each pet.
    assert calls == [1 + n * 2]


def test_marked_mixed_case_is_fully_native_below_the_root(monkeypatch: pytest.MonkeyPatch) -> None:
    """With ``name`` marked, only the root field reaches graphql-core.

    Args:
        monkeypatch: The pytest monkeypatch fixture.
    """
    case = mixed.build_marked(10)
    plain = case.execute()
    case.check(plain)

    calls = [0]
    original = IncrementalExecutor.execute_field

    def spy(self: IncrementalExecutor, *args: Any) -> Any:
        """Count and delegate."""
        calls[0] += 1
        return original(self, *args)

    monkeypatch.setattr(IncrementalExecutor, "execute_field", spy)
    fast = case.execute(FastExecutor)
    assert case.name == "mixed-marked"
    assert fast.formatted == plain.formatted
    assert calls == [1]


@pytest.mark.parametrize(
    "build",
    [small_query.build_fresh, lambda: large_response.build_fresh(20)],
    ids=["small", "large"],
)
def test_fresh_cases_parse_on_every_call_and_match_plain(build: Any) -> None:
    """A ``-fresh`` case parses its text again each time and FastExecutor gives plain's result.

    Args:
        build: Builds the fresh case.
    """
    case = build()
    assert case.name.endswith("-fresh")
    assert case.source is not None
    plain = case.execute()
    case.check(plain)
    fast = case.execute(FastExecutor)
    case.check(fast)
    assert fast.formatted == plain.formatted
    assert case.execute(FastExecutor).formatted == plain.formatted


def test_fresh_cases_are_registered_with_criteria() -> None:
    """Both fresh cases are run by ``bench.run`` and judged by ``bench.compare``."""
    for name in ("small-fresh", "large-fresh"):
        assert name in BUILDERS
        assert CRITERIA[name].case == name
    assert CRITERIA["small-fresh"].target == 1.0
