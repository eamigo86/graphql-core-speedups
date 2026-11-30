"""Correctness of the benchmark cases that are not fully native."""

from __future__ import annotations

from typing import Any

import pytest
from graphql.execution.incremental.incremental_executor import IncrementalExecutor
from graphql_core_speedups import FastExecutor

from bench import mixed
from bench.native_resolvers_ab import Delegating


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
