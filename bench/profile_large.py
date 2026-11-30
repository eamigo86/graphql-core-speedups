"""cProfile report of the large response case."""

from __future__ import annotations

import argparse
import cProfile
import importlib.metadata
import pstats
import sys
from pathlib import Path

from bench import large_response

_Row = tuple[str, int, int, float, float]  # label, ncalls, primitive, tottime, cumtime


def _short(path: str) -> str:
    """Shorten a path to start at ``graphql/`` when it contains it."""
    i = path.rfind("/graphql/")
    return path[i + 1 :] if i >= 0 else path


def _table(rows: list[_Row], total_tt: float, key: int) -> list[str]:
    """Render the top 30 rows sorted by ``key`` (3 = tottime, 4 = cumtime)."""
    lines = [f"{'ncalls':>16} {'tottime':>9} {'tot%':>6} {'cumtime':>9}  function"]
    for label, nc, pc, tt, ct in sorted(rows, key=lambda r: r[key], reverse=True)[:30]:
        calls = f"{nc}/{pc}" if nc != pc else str(nc)
        lines.append(f"{calls:>16} {tt:9.4f} {tt / total_tt * 100:6.2f} {ct:9.4f}  {label}")
    return lines


def main() -> None:
    """Profile ``--runs`` executions and write the report to ``--out`` and stdout."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--out", type=Path, default=Path("docs/spike/profile/cprofile-large.txt"))
    args = parser.parse_args()

    case = large_response.build()
    case.execute()
    profile = cProfile.Profile()
    for _ in range(args.runs):
        profile.enable()
        case.execute()
        profile.disable()

    stats = pstats.Stats(profile)
    raw = stats.stats  # type: ignore[attr-defined]
    rows: list[_Row] = []
    for (filename, line, func), (cc, nc, tt, ct, _callers) in raw.items():
        rows.append((f"{_short(filename)}:{line}({func})", nc, cc, tt, ct))
    total_tt = sum(r[3] for r in rows)

    report = [
        f"graphql-core {importlib.metadata.version('graphql-core')}",
        f"Python {sys.version.split()[0]}",
        f"runs profiled: {args.runs}",
        f"total profiled seconds: {total_tt:.4f}",
        "",
        "Top 30 by tottime",
        *_table(rows, total_tt, 3),
        "",
        "Top 30 by cumtime",
        *_table(rows, total_tt, 4),
        "",
    ]
    text = "\n".join(report)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
