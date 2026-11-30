"""Where FastExecutor's cost on fallback-only work comes from (introspection case).

Introspection fields all have explicit resolvers, so FastExecutor never completes a value
natively there and everything falls back. This compares four executors in interleaved rounds:

- ``plain``: graphql-core's ``IncrementalExecutor``.
- ``pass-through``: a subclass whose ``complete_value`` only calls ``super()``, i.e. the
  reference price of the pre-v0.1 override (one Python call per value).
- ``fast``: ``FastExecutor``, which swaps itself for graphql-core's own methods here.
- ``fast, hook forced``: a trivial ``FastExecutor`` subclass that undoes the swap in
  ``__init__``, so it shows the residual cost of the object/list hook.

It also counts ``complete_value`` and ``complete_object_value`` + ``complete_list_value``
calls per execution to express the gaps per call.
"""

from __future__ import annotations

import argparse
from functools import partial
from pathlib import Path
from typing import Any

from graphql.execution.incremental.incremental_executor import IncrementalExecutor
from graphql_core_speedups import FastExecutor

from bench import introspection
from bench._harness import measure_interleaved


class PassThroughExecutor(IncrementalExecutor):
    """An executor whose ``complete_value`` override does nothing but call ``super()``."""

    def complete_value(self, *args: Any) -> Any:
        """Delegate to graphql-core unchanged.

        Args:
            *args: The arguments of ``IncrementalExecutor.complete_value``.

        Returns:
            Whatever graphql-core returns.
        """
        return super().complete_value(*args)


class HookedFastExecutor(FastExecutor):
    """A trivial subclass that undoes the swap, so the object/list hook stays in place."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """Build the executor, then restore this class and with it the hook.

        Args:
            *args: Passed to ``FastExecutor``.
            **kwargs: Passed to ``FastExecutor``.
        """
        super().__init__(*args, **kwargs)
        self.__class__ = HookedFastExecutor


class CountingExecutor(IncrementalExecutor):
    """An executor that counts its value-completion calls."""

    calls = 0
    hooked_calls = 0

    def complete_value(self, *args: Any) -> Any:
        """Count the call and delegate to graphql-core.

        Args:
            *args: The arguments of ``IncrementalExecutor.complete_value``.

        Returns:
            Whatever graphql-core returns.
        """
        CountingExecutor.calls += 1
        return super().complete_value(*args)

    def complete_object_value(self, *args: Any) -> Any:
        """Count the call and delegate to graphql-core.

        Args:
            *args: The arguments of ``IncrementalExecutor.complete_object_value``.

        Returns:
            Whatever graphql-core returns.
        """
        CountingExecutor.hooked_calls += 1
        return super().complete_object_value(*args)

    def complete_list_value(self, *args: Any) -> Any:
        """Count the call and delegate to graphql-core.

        Args:
            *args: The arguments of ``IncrementalExecutor.complete_list_value``.

        Returns:
            Whatever graphql-core returns.
        """
        CountingExecutor.hooked_calls += 1
        return super().complete_list_value(*args)


def main() -> None:
    """Count calls, time the three executors and write the report."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeat", type=int, default=11)
    parser.add_argument(
        "--out", type=Path, default=Path("bench/results/v0.1/overhead-introspection.txt")
    )
    args = parser.parse_args()

    case = introspection.build()
    plain = case.execute()
    case.check(plain)
    for cls in (PassThroughExecutor, FastExecutor, HookedFastExecutor):
        assert case.execute(cls).formatted == plain.formatted, cls.__name__
    CountingExecutor.calls = CountingExecutor.hooked_calls = 0
    case.execute(CountingExecutor)
    calls, hooked = CountingExecutor.calls, CountingExecutor.hooked_calls

    m = measure_interleaved(
        {
            "plain": case.execute,
            "pass-through": partial(case.execute, PassThroughExecutor),
            "fast": partial(case.execute, FastExecutor),
            "fast, hook forced": partial(case.execute, HookedFastExecutor),
        },
        repeat=args.repeat,
        min_sample_s=case.min_sample_s,
    )
    base = m["plain"].median_s
    rows = [
        f"complete_value calls per execution: {calls:,}",
        f"complete_object_value + complete_list_value calls per execution: {hooked:,}",
        "",
        "| executor | median | IQR % | vs plain | extra per complete_value call "
        "| extra per hooked call |",
        "|---|---|---|---|---|---|",
    ]
    for name, meas in m.items():
        extra_ns = (meas.median_s - base) / calls * 1e9
        hook_ns = (meas.median_s - base) / hooked * 1e9
        rows.append(
            f"| {name} | {meas.median_s * 1e3:.3f} ms | {meas.iqr_pct:.1f} "
            f"| {meas.median_s / base:.2f}x | {extra_ns:.0f} ns | {hook_ns:.0f} ns |"
        )
    text = "\n".join([*rows, ""])
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
