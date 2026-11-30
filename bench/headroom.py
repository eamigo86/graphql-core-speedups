"""Headroom estimates for the large response: GC share and a hand-written Python floor.

The floor builds the identical ``data`` dict with plain comprehensions (no executor). Any
completer that returns Python dicts, native or not, still pays for building those objects,
so this bounds what removing executor overhead alone can save.
"""

from __future__ import annotations

import argparse
import gc
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from graphql_core_speedups import FastExecutor

from bench._harness import measure
from bench.large_response import _expected, build
from bench.schema import make_people


def gc_share(fn: Callable[[], object], runs: int = 20) -> tuple[float, int]:
    """Measure the share of wall time spent inside GC passes while calling ``fn``.

    Args:
        fn: The callable to run.
        runs: Number of calls.

    Returns:
        The fraction of wall time spent in GC, and the number of full (gen 2) passes.
    """
    spent = 0.0
    full = 0
    started = 0.0

    def on_gc(phase: str, info: dict[str, Any]) -> None:
        """Accumulate the duration of each GC pass."""
        nonlocal spent, full, started
        if phase == "start":
            started = time.perf_counter()
            return
        spent += time.perf_counter() - started
        full += info["generation"] == 2

    gc.callbacks.append(on_gc)
    try:
        t0 = time.perf_counter()
        for _ in range(runs):
            fn()
        total = time.perf_counter() - t0
    finally:
        gc.callbacks.remove(on_gc)
    return spent / total, full


def main() -> None:
    """Time execute_sync, FastExecutor and the hand-written floor, then report GC shares."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("bench/results/headroom-large.txt"))
    args = parser.parse_args()

    case = build()
    people = make_people(5000)

    def handwritten() -> dict[str, object]:
        """Build the expected response with comprehensions only."""
        return {"people": [_expected(p) for p in people]}

    def fast() -> object:
        """Execute with FastExecutor."""
        return case.execute(FastExecutor)

    floor_data = handwritten()
    assert case.execute().data == floor_data, "floor must build the identical data"
    assert case.execute(FastExecutor).data == floor_data, "FastExecutor must match the floor"
    rows = ["| variant | median | min | IQR % | GC share | full GC passes / 20 calls |"]
    rows.append("|---|---|---|---|---|---|")
    medians = {}
    variants: tuple[tuple[str, Callable[[], object]], ...] = (
        ("execute_sync", case.execute),
        ("FastExecutor", fast),
        ("hand-written floor", handwritten),
    )
    for name, fn in variants:
        m = measure(fn)
        share, full = gc_share(fn)
        medians[name] = m.median_s
        rows.append(
            f"| {name} | {m.median_s * 1e3:.3f} ms | {m.min_s * 1e3:.3f} ms "
            f"| {m.iqr_pct:.1f} | {share * 100:.1f} % | {full} |"
        )
    ratio = medians["execute_sync"] / medians["hand-written floor"]
    fast_ratio = medians["FastExecutor"] / medians["hand-written floor"]
    text = "\n".join(
        [
            *rows,
            "",
            f"execute_sync / floor (medians): {ratio:.2f}x",
            f"FastExecutor / floor (medians): {fast_ratio:.2f}x",
            "",
        ]
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
