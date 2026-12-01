"""Timing harness and environment capture shared by the benchmark scripts."""

from __future__ import annotations

import datetime
import importlib.metadata
import json
import os
import platform
import statistics
import subprocess
import sys
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

import graphql
from graphql import DocumentNode, ExecutionResult, GraphQLSchema
from graphql.execution import Executor


@dataclass(frozen=True)
class Case:
    """A benchmark case: a schema, a validated document, data and a correctness check."""

    name: str
    schema: GraphQLSchema
    document: DocumentNode
    root_value: object
    check: Callable[[ExecutionResult], None]
    # Longer samples average out cases whose calls alternate with full GC passes.
    min_sample_s: float = 0.2
    # When set, every ``execute`` parses this text again, as a web framework does per request,
    # instead of reusing ``document``.
    source: str | None = None

    def execute(self, executor_class: type[Executor[Any]] | None = None) -> ExecutionResult:
        """Execute the document synchronously against the root value.

        A case with a ``source`` parses it on every call, so the timing includes the parse.

        Args:
            executor_class: Executor to use, or None for graphql-core's default.

        Returns:
            The execution result.
        """
        document = self.document if self.source is None else graphql.parse(self.source)
        return graphql.execute_sync(
            self.schema, document, self.root_value, executor_class=executor_class
        )


def make_document(schema: GraphQLSchema, source: str) -> DocumentNode:
    """Parse and validate a query.

    Args:
        schema: The schema to validate against.
        source: The GraphQL query text.

    Returns:
        The parsed document.

    Raises:
        ValueError: If validation reports errors.
    """
    document = graphql.parse(source)
    errors = graphql.validate(schema, document)
    if errors:
        raise ValueError(f"invalid document: {errors}")
    return document


@dataclass(frozen=True)
class Measurement:
    """Per-call timing samples for one benchmarked callable."""

    samples_s: list[float]
    number: int

    @property
    def median_s(self) -> float:
        """Median per-call time in seconds."""
        return statistics.median(self.samples_s)

    @property
    def min_s(self) -> float:
        """Minimum per-call time in seconds."""
        return min(self.samples_s)

    def _quartiles(self) -> list[float]:
        """Return the three inclusive quartile cut points."""
        return statistics.quantiles(self.samples_s, n=4, method="inclusive")

    @property
    def q1_s(self) -> float:
        """First quartile in seconds."""
        return self._quartiles()[0]

    @property
    def q3_s(self) -> float:
        """Third quartile in seconds."""
        return self._quartiles()[2]

    @property
    def iqr_pct(self) -> float:
        """Interquartile range as a percentage of the median."""
        return (self.q3_s - self.q1_s) / self.median_s * 100

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable summary.

        Returns:
            Samples, calls per sample and the derived statistics.
        """
        return {
            "samples_s": self.samples_s,
            "number": self.number,
            "median_s": self.median_s,
            "min_s": self.min_s,
            "q1_s": self.q1_s,
            "q3_s": self.q3_s,
            "iqr_pct": self.iqr_pct,
        }


def _sample(fn: Callable[[], object], number: int) -> float:
    """Time ``number`` calls of ``fn`` and return the total seconds."""
    start = time.perf_counter()
    for _ in range(number):
        fn()
    return time.perf_counter() - start


def _calibrate(fn: Callable[[], object], min_sample_s: float) -> int:
    """Double the calls per sample until one sample lasts at least ``min_sample_s``."""
    number = 1
    while _sample(fn, number) < min_sample_s:
        number *= 2
    return number


def measure(
    fn: Callable[[], object],
    *,
    repeat: int = 11,
    warmup: int = 1,
    min_sample_s: float = 0.2,
) -> Measurement:
    """Measure ``fn`` with GC enabled.

    Calibrates the calls per sample by doubling until one sample lasts at least
    ``min_sample_s``, discards ``warmup`` samples, then records ``repeat`` samples.

    Args:
        fn: The callable to time.
        repeat: Number of recorded samples.
        warmup: Number of discarded samples.
        min_sample_s: Minimum duration of one sample in seconds.

    Returns:
        The per-call measurement.
    """
    number = _calibrate(fn, min_sample_s)
    for _ in range(warmup):
        _sample(fn, number)
    samples = [_sample(fn, number) / number for _ in range(repeat)]
    return Measurement(samples_s=samples, number=number)


def measure_interleaved(
    fns: Mapping[str, Callable[[], object]],
    *,
    repeat: int = 11,
    warmup: int = 1,
    min_sample_s: float = 0.2,
) -> dict[str, Measurement]:
    """Measure several callables in alternating rounds, with GC enabled.

    Calibrates the calls per sample of each callable independently. Every round takes
    one sample of each callable, in insertion order on even rounds and reversed on odd
    rounds, so drift and order effects cancel out of the comparison.

    Args:
        fns: The callables to time, by name.
        repeat: Number of recorded rounds.
        warmup: Number of discarded rounds.
        min_sample_s: Minimum duration of one sample in seconds.

    Returns:
        One measurement per name.
    """
    numbers = {name: _calibrate(fn, min_sample_s) for name, fn in fns.items()}
    samples: dict[str, list[float]] = {name: [] for name in fns}
    for i in range(warmup + repeat):
        names = list(fns) if i % 2 == 0 else list(fns)[::-1]
        for name in names:
            elapsed = _sample(fns[name], numbers[name]) / numbers[name]
            if i >= warmup:
                samples[name].append(elapsed)
    return {name: Measurement(samples_s=samples[name], number=numbers[name]) for name in fns}


def _run(*cmd: str) -> str | None:
    """Run a command and return its stripped stdout, or None on any failure."""
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip()


def _read_cpuinfo() -> str:
    """Return the text of ``/proc/cpuinfo``, or an empty string when unreadable."""
    try:
        with open("/proc/cpuinfo", encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def _cpu_brand() -> str | None:
    """Return the CPU brand string for the current platform.

    On Linux the x86 ``model name`` of ``/proc/cpuinfo`` is used; other architectures
    (aarch64) do not have it, so ``lscpu`` is asked next.
    """
    if sys.platform == "darwin":
        return _run("sysctl", "-n", "machdep.cpu.brand_string")
    if sys.platform.startswith("linux"):
        for line in _read_cpuinfo().splitlines():
            if line.startswith("model name"):
                return line.partition(":")[2].strip()
        for line in (_run("lscpu") or "").splitlines():
            if line.startswith("Model name"):
                return line.partition(":")[2].strip() or None
    return platform.processor() or None


def _memory_bytes() -> int | None:
    """Return the physical memory size in bytes."""
    if sys.platform == "darwin":
        out = _run("sysctl", "-n", "hw.memsize")
        return int(out) if out and out.isdigit() else None
    try:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (ValueError, OSError, AttributeError):
        return None


def _power_source() -> str | None:
    """Return the first line of ``pmset -g ps`` after the header (darwin only)."""
    if sys.platform != "darwin":
        return None
    out = _run("pmset", "-g", "ps")
    lines = out.splitlines() if out else []
    return lines[1].strip() if len(lines) > 1 else None


def _graphql_core_source() -> str:
    """Return the VCS commit id of the installed graphql-core, or "index"."""
    try:
        text = importlib.metadata.distribution("graphql-core").read_text("direct_url.json")
    except importlib.metadata.PackageNotFoundError:
        return "index"
    if not text:
        return "index"
    commit = json.loads(text).get("vcs_info", {}).get("commit_id")
    return str(commit) if commit else "index"


def environment() -> dict[str, object]:
    """Describe the machine and interpreter for a benchmark run.

    Returns:
        A JSON-serializable mapping; values that cannot be determined are None.
    """
    return {
        "python_version": platform.python_version(),
        "python_implementation": platform.python_implementation(),
        "python_compiler": platform.python_compiler(),
        "python_sys_version": sys.version,
        "os": platform.system(),
        "os_release": platform.release(),
        "macos_version": platform.mac_ver()[0] or None,
        "machine": platform.machine(),
        "cpu_brand": _cpu_brand(),
        "cpu_count": os.cpu_count(),
        "memory_bytes": _memory_bytes(),
        "power_source": _power_source(),
        "graphql_core_version": importlib.metadata.version("graphql-core"),
        "graphql_core_source": _graphql_core_source(),
        "graphql_file": graphql.__file__,
        "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    }
