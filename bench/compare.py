"""Compare plain graphql-core against ``FastExecutor`` on the RFC 0001 section 5 criteria."""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from functools import partial
from pathlib import Path

import graphql_core_speedups._native as native
from graphql_core_speedups import FastExecutor

from bench._harness import Case, environment, measure_interleaved
from bench.run import BUILDERS, _fmt

_X = "\N{MULTIPLICATION SIGN}"


@dataclass(frozen=True)
class Criterion:
    """One pass/fail rule over a benchmark case, as a speed-up (plain median / fast median)."""

    case: str
    target: float  # minimum speed-up to PASS
    kill_if: float | None = None  # a speed-up below this KILLs (None: no kill line)
    blocking: bool = False  # below target is FAIL rather than MISS


# RFC 0001 section 5 criteria plus the v0.1 fallback gate.
# small: "no regression" is fast <= plain * 1.05; kill is fast > plain * 1.10.
# fallback: the introspection case only falls back; fast must be <= plain * 1.05.
# mixed: custom resolvers on some fields; no RFC target, so "no regression" like small.
# small-fresh, large-fresh: the small and large queries parsed again on every call, as a web
# framework does; small-fresh must not regress (>= 1.0x), large-fresh keeps large's targets.
# mixed-marked: the same resolvers marked as attribute reads; "no regression" as well.
CRITERIA: dict[str, Criterion] = {
    "large": Criterion("large", 3.0, 2.0),
    "small": Criterion("small", 1 / 1.05, 1 / 1.10),
    "small-fresh": Criterion("small-fresh", 1.0, 1 / 1.10),
    "large-fresh": Criterion("large-fresh", 3.0, 2.0),
    "introspection": Criterion("introspection", 5.0),
    "fallback": Criterion("introspection", 1 / 1.05, blocking=True),
    "mixed": Criterion("mixed", 1 / 1.05, 1 / 1.10),
    "mixed-marked": Criterion("mixed-marked", 1 / 1.05, 1 / 1.10),
}


def verdict(criterion_name: str, speedup: float) -> str:
    """Classify a speed-up against a criterion.

    Args:
        criterion_name: One of the keys of ``CRITERIA``.
        speedup: Plain median divided by fast median.

    Returns:
        "PASS" if the target is met, "FAIL" if a blocking criterion is below target, "KILL"
        if below the kill line, otherwise "MISS".
    """
    c = CRITERIA[criterion_name]
    if speedup >= c.target:
        return "PASS"
    if c.blocking:
        return "FAIL"
    if c.kill_if is not None and speedup < c.kill_if:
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
    out = args.out or Path("bench/results/v0.1") / f"compare-{env['graphql_core_version']}.json"
    names = [n for n in BUILDERS if n in (args.only or BUILDERS)]

    rows = [
        "| criterion | case | plain median | fast median | speed-up | plain IQR % | fast IQR % "
        "| target | kill if | verdict |",
        "|---|---|---|---|---|---|---|---|---|---|",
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
        for crit_name, c in CRITERIA.items():
            if c.case != name:
                continue
            result = verdict(crit_name, speedup)
            cases[crit_name] = {
                "case": name,
                "plain": plain.to_dict(),
                "fast": fast.to_dict(),
                "speedup": speedup,
                "target": c.target,
                "kill_if": c.kill_if,
                "blocking": c.blocking,
                "verdict": result,
            }
            kill = "-" if c.kill_if is None else f"< {c.kill_if:.2f}{_X}"
            rows.append(
                f"| {crit_name} | {name} | {_fmt(plain.median_s)} | {_fmt(fast.median_s)} "
                f"| {speedup:.2f}{_X} | {plain.iqr_pct:.1f} | {fast.iqr_pct:.1f} "
                f"| ≥ {c.target:.2f}{_X} | {kill} | {result} |"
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
