"""Compare the baseline and fast JUnit runs and write ``docs/spike/upstream/summary.txt``."""

from __future__ import annotations

import json
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

import graphql

UPSTREAM = Path(".upstream")
CHECKOUT = UPSTREAM / "graphql-core-3.3.2"
OUT = Path("docs/spike/upstream/summary.txt")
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


def build_summary() -> str:
    """Build the summary text.

    Returns:
        The report.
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
    return "\n".join(lines) + "\n"


def main() -> None:
    """Write the summary file and print it."""
    text = build_summary()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(text)
    print(text, end="")


if __name__ == "__main__":
    main()
