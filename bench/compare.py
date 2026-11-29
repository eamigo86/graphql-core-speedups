"""Compare plain graphql-core against ``FastExecutor`` on the RFC 0001 section 5 criteria."""

from __future__ import annotations

import argparse
import json
from functools import partial
from pathlib import Path

import graphql_core_speedups._native as native
from graphql_core_speedups import FastExecutor

from bench._harness import Case, environment, measure_interleaved
from bench.run import BUILDERS, _fmt

_X = "\N{MULTIPLICATION SIGN}"

# RFC 0001 section 5 criteria, as speed-ups (plain median / fast median).
# target: minimum speed-up to PASS. kill_if: a speed-up below this KILLs (None: no kill line).
# small: "no regression" is fast <= plain * 1.05; kill is fast > plain * 1.10.
CRITERIA: dict[str, tuple[float, float | None]] = {
    "large": (3.0, 2.0),
    "small": (1 / 1.05, 1 / 1.10),
    "introspection": (5.0, None),
}


def verdict(case_name: str, speedup: float) -> str:
    """Classify a speed-up against the RFC 0001 section 5 criteria.

    Args:
        case_name: One of the keys of ``CRITERIA``.
        speedup: Plain median divided by fast median.

    Returns:
        "PASS" if the target is met, "KILL" if below the kill line, otherwise "MISS".
    """
    target, kill_if = CRITERIA[case_name]
    if speedup >= target:
        return "PASS"
    if kill_if is not None and speedup < kill_if:
        return "KILL"
    return "MISS"


def _check_equal(case: Case) -> None:
    """Assert both executors pass the case check and format identical results."""
    plain = case.execute()
    fast = case.execute(FastExecutor)
    case.check(plain)
    case.check(fast)
    assert plain.formatted == fast.formatted, f"{case.name}: FastExecutor result differs"


def main() -> None:
    """Parse arguments, run the selected cases, write JSON and print the table."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", action="append", choices=list(BUILDERS))
    parser.add_argument("--repeat", type=int, default=11)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    env = environment()
    out = args.out or Path("bench/results") / f"compare-{env['graphql_core_version']}.json"
    names = [n for n in BUILDERS if n in (args.only or BUILDERS)]

    rows = [
        "| case | plain median | fast median | speed-up | plain IQR % | fast IQR % "
        "| target | kill if | verdict |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    cases: dict[str, object] = {}
    for name in names:
        case = BUILDERS[name]()
        _check_equal(case)
        m = measure_interleaved(
            {"plain": case.execute, "fast": partial(case.execute, FastExecutor)},
            repeat=args.repeat,
            min_sample_s=case.min_sample_s,
        )
        plain, fast = m["plain"], m["fast"]
        speedup = plain.median_s / fast.median_s
        target, kill_if = CRITERIA[name]
        result = verdict(name, speedup)
        cases[name] = {
            "plain": plain.to_dict(),
            "fast": fast.to_dict(),
            "speedup": speedup,
            "target": target,
            "kill_if": kill_if,
            "verdict": result,
        }
        kill = "-" if kill_if is None else f"< {kill_if:.2f}{_X}"
        rows.append(
            f"| {name} | {_fmt(plain.median_s)} | {_fmt(fast.median_s)} | {speedup:.2f}{_X} "
            f"| {plain.iqr_pct:.1f} | {fast.iqr_pct:.1f} | ≥ {target:.2f}{_X} | {kill} | {result} |"
        )

    out.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "environment": env,
        "fast_executor_version": native.__version__,
        "cases": cases,
    }
    out.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print("\n".join(rows))


if __name__ == "__main__":
    main()
