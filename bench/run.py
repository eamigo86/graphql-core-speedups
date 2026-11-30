"""Run the benchmark cases and write JSON results plus a markdown table."""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable
from pathlib import Path

from bench import introspection, large_response, mixed, small_query
from bench._harness import Case, environment, measure

BUILDERS: dict[str, Callable[[], Case]] = {
    "large": large_response.build,
    "small": small_query.build,
    "small-fresh": small_query.build_fresh,
    "large-fresh": large_response.build_fresh,
    "introspection": introspection.build,
    "mixed": mixed.build,
    "mixed-marked": mixed.build_marked,
}


def _fmt(seconds: float) -> str:
    """Format seconds as ms (or µs when under 1 ms) with 3 decimals."""
    if seconds < 1e-3:
        return f"{seconds * 1e6:.3f} µs"
    return f"{seconds * 1e3:.3f} ms"


def main() -> None:
    """Parse arguments, run the selected cases, write JSON and print the table."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--label", required=True)
    parser.add_argument("--only", action="append", choices=list(BUILDERS))
    parser.add_argument("--repeat", type=int, default=11)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    out = args.out or Path("bench/results") / f"{args.label}.json"
    names = [n for n in BUILDERS if n in (args.only or BUILDERS)]

    rows = ["| case | calls/sample | median | min | IQR % | samples |", "|---|---|---|---|---|---|"]
    cases: dict[str, object] = {}
    for name in names:
        case = BUILDERS[name]()
        case.check(case.execute())
        m = measure(case.execute, repeat=args.repeat, min_sample_s=case.min_sample_s)
        cases[name] = m.to_dict()
        rows.append(
            f"| {name} | {m.number} | {_fmt(m.median_s)} | {_fmt(m.min_s)} "
            f"| {m.iqr_pct:.1f} | {len(m.samples_s)} |"
        )

    out.parent.mkdir(parents=True, exist_ok=True)
    payload = {"label": args.label, "environment": environment(), "cases": cases}
    out.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print("\n".join(rows))


if __name__ == "__main__":
    main()
