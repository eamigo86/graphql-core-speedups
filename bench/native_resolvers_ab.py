"""A/B of native resolver calls against 0.2.0's delegation, interleaved in one process."""

from __future__ import annotations

import argparse
import gc
from functools import partial
from pathlib import Path

from graphql_core_speedups import FastExecutor

from bench._harness import environment, measure_interleaved
from bench.run import BUILDERS, _fmt

_X = "\N{MULTIPLICATION SIGN}"
DEFAULT_OUT = Path("bench/results/v0.3/native-resolvers-ab.txt")


class Delegating(FastExecutor):
    """``FastExecutor`` with 0.2.0's delegation of custom resolvers to ``execute_field``."""

    _native_resolvers = False


def main() -> None:
    """Run each case with both executors interleaved, print and record the report."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeat", type=int, default=21)
    parser.add_argument("--only", action="append", choices=list(BUILDERS))
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()
    env = environment()
    lines = [
        f"graphql-core {env['graphql_core_version']}, python {env.get('python_version')}, "
        f"repeat {args.repeat}, interleaved in one process",
        "speed-up = delegating median / native-call median; control = the native-call executor",
        "against itself (the noise floor of the pairing: it should read 1.000x)",
        "",
        "| case | delegating median | native-call median | speed-up | delegating IQR % "
        "| native-call IQR % | control |",
        "|---|---|---|---|---|---|---|",
    ]
    for name in args.only or BUILDERS:
        case = BUILDERS[name]()
        results = {c: case.execute(c) for c in (FastExecutor, Delegating)}
        for result in results.values():
            case.check(result)
        assert results[FastExecutor].formatted == results[Delegating].formatted, name
        # The case's data stays alive for the whole run: freezing it keeps full GC passes from
        # landing in some samples and not in others.
        gc.collect()
        gc.freeze()
        m = measure_interleaved(
            {
                "delegating": partial(case.execute, Delegating),
                "native": partial(case.execute, FastExecutor),
                "control": partial(case.execute, FastExecutor),
            },
            repeat=args.repeat,
            min_sample_s=case.min_sample_s,
        )
        gc.unfreeze()
        d, n, c = m["delegating"], m["native"], m["control"]
        lines.append(
            f"| {name} | {_fmt(d.median_s)} | {_fmt(n.median_s)} "
            f"| {d.median_s / n.median_s:.3f}{_X} "
            f"| {d.iqr_pct:.1f} | {n.iqr_pct:.1f} | {n.median_s / c.median_s:.3f}{_X} |"
        )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
