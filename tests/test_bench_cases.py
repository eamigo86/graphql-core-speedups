"""Correctness of the benchmark cases that are not fully native."""

from __future__ import annotations

from typing import Any

import pytest
from graphql.execution.incremental.incremental_executor import IncrementalExecutor
from graphql_core_speedups import FastExecutor

from bench import mixed


def test_mixed_case_matches_and_its_plain_subtrees_run_natively(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The mixed case is identical to plain, and only fallback objects reach execute_field.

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
    # The root field, the 9 fields of each person and the 2 of each pet; address, job,
    # partner and school are completed natively.
    assert calls == [1 + n * (9 + 2)]
