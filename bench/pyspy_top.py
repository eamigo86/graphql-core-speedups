"""Summarize py-spy ``--format raw`` (collapsed stacks) output."""

from __future__ import annotations

import argparse
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

_FRAME = re.compile(r"^(?P<func>.*?) \((?P<path>[^()]*?)(?::\d+)?\)$")


@dataclass
class Summary:
    """Aggregated sample counts per ``function (file)`` frame."""

    total: int = 0
    self_samples: Counter[str] = field(default_factory=Counter)
    inclusive: Counter[str] = field(default_factory=Counter)


def _short(path: str) -> str:
    """Shorten a path to ``graphql/...``, the ``site-packages/`` remainder, or the basename."""
    for marker in ("/site-packages/", "/graphql/"):
        i = path.rfind(marker)
        if i >= 0:
            return path[i + 1 :] if marker == "/graphql/" else path[i + len(marker) :]
    return path.rsplit("/", 1)[-1]


def _key(frame: str) -> str:
    """Normalize a frame to ``function (short path)`` without the line number."""
    m = _FRAME.match(frame.strip())
    if not m:
        return frame.strip()
    return f"{m['func']} ({_short(m['path'])})"


def summarize(lines: Iterable[str]) -> Summary:
    """Aggregate collapsed-stack lines.

    Args:
        lines: Lines of the form ``frame;frame;...;frame COUNT``.

    Returns:
        Self (leaf) and inclusive (each distinct frame once per stack) counts.
    """
    s = Summary()
    for line in lines:
        stack, _, count = line.strip().rpartition(" ")
        if not stack or not count.isdigit():
            continue
        n = int(count)
        keys = [_key(f) for f in stack.split(";")]
        s.total += n
        s.self_samples[keys[-1]] += n
        for k in set(keys):
            s.inclusive[k] += n
    return s


def _section(title: str, counts: Counter[str], total: int, top: int) -> list[str]:
    """Render one top-N table."""
    out = [title, f"{'samples':>9} {'%':>6}  frame"]
    out.extend(f"{n:9d} {n / total * 100:6.2f}  {k}" for k, n in counts.most_common(top))
    return [*out, ""]


def main() -> None:
    """Read INPUT, write the report to ``--out`` (if given) and stdout."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--top", type=int, default=30)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    with args.input.open(encoding="utf-8") as f:
        s = summarize(f)
    total = s.total or 1
    text = "\n".join(
        [
            f"total samples: {s.total}",
            "",
            *_section(f"Top {args.top} by self %", s.self_samples, total, args.top),
            *_section(f"Top {args.top} by inclusive %", s.inclusive, total, args.top),
        ]
    )
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
