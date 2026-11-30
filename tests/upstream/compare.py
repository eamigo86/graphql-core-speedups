"""Compare the baseline and fast JUnit runs and write ``docs/v0.1/upstream/summary.txt``.

The checkout and the summary path come from ``UPSTREAM_CHECKOUT`` and ``UPSTREAM_SUMMARY``
(set by ``run.sh``); the defaults are the checkout of the installed release and the summary
file above.

Exits with status 1 when the fast run has a failure or an error, or when any test's outcome
differs from the baseline, so CI fails on a semantic regression.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

import graphql

UPSTREAM = Path(".upstream")
CHECKOUT = Path(
    os.environ.get("UPSTREAM_CHECKOUT", UPSTREAM / f"graphql-core-{graphql.__version__}")
)
OUT = Path(os.environ.get("UPSTREAM_SUMMARY", "docs/v0.1/upstream/summary.txt"))
MAX_LINES = 15


def load(path: Path) -> dict[str, tuple[str, str]]:
    """Parse a JUnit file.

    Args:
        path: The XML file.

    Returns:
        Test id mapped to ``(outcome, message)``.
    """
    results: dict[str, tuple[str, str]] = {}
    for case in ET.parse(path).getroot().iter("testcase"):
        outcome, message = "passed", ""
        for child in case:
            if child.tag in ("failure", "error", "skipped"):
                outcome = {"failure": "failed", "error": "errored", "skipped": "skipped"}[child.tag]
                message = (child.text or child.get("message") or "").strip()
                break
        results[f"{case.get('classname')}::{case.get('name')}"] = (outcome, message)
    return results


def build_summary() -> tuple[str, bool]:
    """Build the summary text.

    Returns:
        The report, and whether the fast run fully passed with no outcome differences.
    """
    base = load(UPSTREAM / "results/baseline.xml")
    fast = load(UPSTREAM / "results/fast.xml")
    native = json.loads((UPSTREAM / "results/native.json").read_text())
    commit = subprocess.run(
        ["git", "-C", str(CHECKOUT), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    lines = [
        f"graphql-core: {graphql.__version__} (checkout commit {commit})",
        f"python: {sys.version.split()[0]}",
        "",
    ]
    for name, run in (("baseline", base), ("fast", fast)):
        counts = Counter(outcome for outcome, _ in run.values())
        lines.append(
            f"{name}: {len(run)} tests, passed={counts['passed']} failed={counts['failed']} "
            f"errored={counts['errored']} skipped={counts['skipped']}"
        )
    diffs = sorted(
        t
        for t in base.keys() | fast.keys()
        if base.get(t, ("missing",))[0] != fast.get(t, ("missing",))[0]
    )
    lines += ["", f"outcome differences (baseline -> fast): {len(diffs)}"]
    for test in diffs:
        before = base.get(test, ("missing", ""))[0]
        outcome, message = fast.get(test, ("missing", ""))
        lines.append(f"- {test}: {before} -> {outcome}")
        lines += [f"    {line}" for line in message.splitlines()[:MAX_LINES]]
    lines += [
        "",
        f"native executors: {native['executors']}",
        f"native eligible executors: {native['eligible_executors']}",
        f"native completions: {native['native_completions']}",
        f"native aborts: {native['aborts']}",
        f"tests with at least one native completion: "
        f"{native['tests_with_native_completion']} of {native['tests']}",
    ]
    fast_counts = Counter(outcome for outcome, _ in fast.values())
    ok = bool(fast) and not diffs and not (fast_counts["failed"] or fast_counts["errored"])
    return "\n".join(lines) + "\n", ok


def main() -> None:
    """Write the summary file, print it and exit with status 1 on any regression."""
    text, ok = build_summary()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(text)
    print(text, end="")
    if not ok:
        sys.exit(1)


if __name__ == "__main__":
    main()
