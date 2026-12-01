r"""Split the wall time of one django-graphex request into exclusive phases.

Builds exactly the django-graphex case of ``bench/frameworks_perf.py`` (same models, rows, schema,
query and ``GraphQLView``; the harness code is imported, not copied) and times one
``view(request)`` call of the ``large`` workload (5,000 persons), with and without
``FastExecutor``, by phase. A phase's time excludes the instrumented phases nested in it, so the
phases add up to the total (``other`` is the remainder: Django request handling, the view's own
code, the response):

- ``orm``: ``QuerySet._fetch_all`` (SQL, model instantiation, prefetch), ``count`` and ``exists``,
  at the queryset level.
- ``parse``, ``validate``: graphql-core's, patched where the view looks them up.
- ``execute``: the operation execution (graphql-core's or the accelerator's).
- ``graphex_resolvers``: every ``field.resolve`` of the schema except graphql-core's own
  ``default_field_resolver`` (wrapping that one would make the field leave the native path; its
  time stays in ``execute``). The wrapper keeps the
  ``__graphql_speedups__`` marker (``functools.wraps`` copies it), so marked resolvers are read
  natively and never called; the run checks the ``execute_field`` counts did not change.
- ``json``: ``json.dumps``, which the view calls (the standard library one).

Each round times the view uninstrumented and instrumented, interleaved in one process, so the
report gives the timer's inflation next to the phases. The resolver wrappers cannot be undone
between calls (a FastExecutor plan snapshots ``field.resolve``), so the uninstrumented calls still
go through inert wrappers: the inflation is a lower bound, short by one pass-through call per
resolver call. From the repo root::

    uv run --no-project -q --python 3.12 --with $PWD --with django-graphex \
        python -I bench/graphex_profile.py --out-dir DIR [--large N] [--repeat N]

Writes ``graphex-profile.json`` and ``graphex-profile.txt`` under ``--out-dir``.
"""

# mypy: ignore-errors
# (django and django-graphex are not dependencies of this repo, so their imports cannot be typed)

import argparse
import functools
import gc
import json
import statistics
import sys
import time
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # python -I drops the cwd

from graphql import default_field_resolver
from graphql_core_speedups import FastExecutor

from bench.frameworks_perf import (
    Report,
    _graphex_request,
    _graphex_workloads,
    machine_line,
    native_probe,
)

PHASES = ("orm", "parse", "validate", "execute", "graphex_resolvers", "json", "other")
"""Reported phases, in the order of the table; ``other`` is derived."""


class PhaseTimer:
    """Exclusive stack timers: a phase's time leaves out the phases called inside it."""

    def __init__(self, clock: Callable[[], int] = time.perf_counter_ns) -> None:
        """Create a timer.

        Args:
            clock: Returns the current time in nanoseconds.
        """
        self._clock = clock
        self.enabled = True
        """When False, wrapped functions are called through without a clock read."""
        self._stack: list[list[int]] = []  # [start, time spent in nested phases]
        self.ns: dict[str, int] = {}
        self.calls: dict[str, int] = {}

    def wrap(self, name: str, fn: Callable[..., Any]) -> Callable[..., Any]:
        """Return ``fn`` timed under the phase ``name``.

        Args:
            name: The phase.
            fn: The function; the wrapper keeps its attributes (``functools.wraps``).

        Returns:
            A function with the same signature that charges its exclusive time to the phase.
        """

        @functools.wraps(fn)
        def timed(*args: Any, **kwargs: Any) -> Any:
            """Call ``fn`` between two clock reads."""
            if not self.enabled:
                return fn(*args, **kwargs)
            frame = [self._clock(), 0]
            self._stack.append(frame)
            try:
                return fn(*args, **kwargs)
            finally:
                self._stack.pop()
                spent = self._clock() - frame[0]
                self.ns[name] = self.ns.get(name, 0) + spent - frame[1]
                self.calls[name] = self.calls.get(name, 0) + 1
                if self._stack:
                    self._stack[-1][1] += spent

        return timed

    def reset(self) -> None:
        """Forget the recorded times and counts."""
        self.ns, self.calls = {}, {}


def summarize(samples: list[dict[str, Any]], phases: tuple[str, ...] = PHASES) -> dict[str, Any]:
    """Aggregate the timed calls of one arm.

    Args:
        samples: One mapping per call: ``total_ns``, ``ns`` (nanoseconds per phase) and ``calls``
            (calls per phase). ``other`` is computed here as the total minus the phases.
        phases: The phases to report, ``other`` included.

    Returns:
        The median total in ms and, per phase, the median ms, its share of the median total (%)
        and the median call count. The medians of the parts do not add up exactly to the median
        of the whole.
    """

    def med(values: list[float]) -> float:
        """Median of the values."""
        return statistics.median(values)

    total = med([s["total_ns"] for s in samples])
    out: dict[str, Any] = {"total_ms": total / 1e6, "phases": {}}
    for phase in phases:
        if phase == "other":
            ns = [s["total_ns"] - sum(s["ns"].values()) for s in samples]
        else:
            ns = [s["ns"].get(phase, 0) for s in samples]
        out["phases"][phase] = {
            "ms": med(ns) / 1e6,
            "pct": med(ns) / total * 100,
            "calls": med([s["calls"].get(phase, 0) for s in samples]),
        }
    return out


def wrap_resolvers(timer: PhaseTimer, schema: Any) -> None:
    """Wrap the django-graphex resolvers of a schema in ``graphex_resolvers`` timers, for good.

    FastExecutor plans snapshot ``field.resolve`` the first time a document runs, and a field
    whose resolver is no longer the snapshot leaves the native path. So the wrappers go in before
    anything executes and stay; ``timer.enabled`` makes them inert for the uninstrumented calls.

    Args:
        timer: The timer that records the phases.
        schema: The django-graphex schema whose resolvers are wrapped.
    """
    for gtype in schema.graphql_schema.type_map.values():
        for field in getattr(gtype, "fields", {}).values():
            # graphql-core's own default resolver is not django-graphex's, and wrapping it would
            # make the field "not stock" for FastExecutor (it would leave the native path).
            if field.resolve is not None and field.resolve is not default_field_resolver:
                field.resolve = timer.wrap("graphex_resolvers", field.resolve)


@contextmanager
def instrumented(timer: PhaseTimer):
    """Time the phases of the django-graphex request, and undo it on exit.

    Patches the ORM, parse, validate, execute and ``json.dumps`` where the view finds them and
    enables the timer (the resolvers are wrapped by ``wrap_resolvers``).

    Args:
        timer: The timer that records the phases.

    Yields:
        None, while the patches are in place.
    """
    from django.db.models.query import QuerySet
    from django_graphex import views

    patches: list[tuple[Any, str, Any]] = [
        (QuerySet, "_fetch_all", "orm"),
        (QuerySet, "count", "orm"),
        (QuerySet, "exists", "orm"),
        (views, "parse", "parse"),
        (views, "validate", "validate"),
        (views, "execute", "execute"),
        (json, "dumps", "json"),
    ]
    saved = [(obj, attr, getattr(obj, attr)) for obj, attr, _ in patches]
    try:
        for obj, attr, phase in patches:
            setattr(obj, attr, timer.wrap(phase, getattr(obj, attr)))
        timer.enabled = True
        yield
    finally:
        timer.enabled = False
        for obj, attr, original in reversed(saved):
            setattr(obj, attr, original)


def render(env: dict[str, Any], repeat: int, large: int, arms: dict[str, Any]) -> list[str]:
    """Format the text report.

    Args:
        env: The environment mapping of ``Report.environment``.
        repeat: Calls per arm and mode.
        large: Number of persons.
        arms: ``without`` and ``with`` to ``summarize`` output plus ``plain_ms`` (the same view,
            uninstrumented) and ``inflation`` (instrumented over uninstrumented median).

    Returns:
        The lines of the report.
    """
    lines = [
        f"graphex-profile: one django-graphex view call, large = {large} persons, repeat {repeat} "
        "(after one warm-up), phases exclusive of each other",
        machine_line(env),
        f"speedups git {env['speedups_git_sha']}"
        f"{' (dirty)' if env['speedups_git_dirty'] else ''}, "
        f"native extension: {env['native_extension']}",
        f"graphql-core {env['graphql_core_version']} ({env['graphql_core_source']})",
        *(f"{pkg}: {ver}" for pkg, ver in env["packages"].items()),
        "ms and % are medians over the calls; calls is the median count of calls of the phase",
        "(per view call). Medians of the parts do not add up exactly to the median total.",
        "parse and validate read 0 calls where django-graphex's document cache serves them.",
        "",
        "| phase | without ms | without % | without calls | with ms | with % | with calls |",
        "|---|---|---|---|---|---|---|",
    ]
    without, with_ = arms["without"], arms["with"]
    for phase in PHASES:
        a, b = without["phases"][phase], with_["phases"][phase]
        lines.append(
            f"| {phase} | {a['ms']:.3f} | {a['pct']:.1f} | {a['calls']:g} "
            f"| {b['ms']:.3f} | {b['pct']:.1f} | {b['calls']:g} |"
        )
    lines += [
        f"| **total (instrumented)** | {without['total_ms']:.3f} | 100.0 | | "
        f"{with_['total_ms']:.3f} | 100.0 | |",
        "| total, timers off (resolver wrappers inert) "
        f"| {without['plain_ms']:.3f} | | | {with_['plain_ms']:.3f} | | |",
        f"| instrumentation inflation | {without['inflation']:.3f}x | | | "
        f"{with_['inflation']:.3f}x | | |",
        "",
        "execute_field calls, timers off -> on: "
        f"without {without['execute_field']['plain']} -> {without['execute_field']['instrumented']}"
        f", with {with_['execute_field']['plain']} -> {with_['execute_field']['instrumented']}",
    ]
    return lines


def main(argv: list[str] | None = None) -> int:
    """Profile the django-graphex ``large`` request and write the report.

    Args:
        argv: The command line, or None for ``sys.argv``.

    Returns:
        The exit code: 0 on success.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--repeat", type=int, default=11)
    parser.add_argument("--large", type=int, default=5000, help="number of persons")
    args = parser.parse_args(argv)

    schema, query = _graphex_workloads(args.large)["large"]
    from django_graphex.views import GraphQLView

    views = {
        "without": GraphQLView.as_view(schema=schema, graphiql=False, middleware=[]),
        "with": GraphQLView.as_view(
            schema=schema, graphiql=False, middleware=[], executor_class=FastExecutor
        ),
    }
    timer = PhaseTimer()
    wrap_resolvers(timer, schema)
    timer.enabled = False

    def call(view: Any, request: Any) -> int:
        """Time one ``view(request)`` call in nanoseconds."""
        start = time.perf_counter_ns()
        response = view(request)
        spent = time.perf_counter_ns() - start
        assert response.status_code == 200, response.content[:300]
        return spent

    def timed(view: Any, with_timers: bool) -> dict[str, Any]:
        """One call, instrumented or not, as a sample; the request is built outside the timers."""
        request = _graphex_request(query)
        timer.reset()
        if not with_timers:
            return {"total_ns": call(view, request)}
        with instrumented(timer):
            total = call(view, request)
        return {"total_ns": total, "ns": dict(timer.ns), "calls": dict(timer.calls)}

    for view in views.values():  # warm-up: caches, SQLite pages, first-call imports
        timed(view, False)
        timed(view, True)
    plain_runs: dict[str, list[dict[str, Any]]] = {name: [] for name in views}
    samples: dict[str, list[dict[str, Any]]] = {name: [] for name in views}
    gc.collect()
    gc.freeze()
    try:
        for i in range(args.repeat):
            for name, view in views.items():
                # Alternate which mode goes first, so neither always follows the other.
                for with_timers in (False, True) if i % 2 == 0 else (True, False):
                    (samples if with_timers else plain_runs)[name].append(timed(view, with_timers))
    finally:
        gc.unfreeze()

    def probe(with_timers: bool) -> dict[str, Any]:
        """Count ``execute_field`` calls of the two views, with the timers patched in or not."""

        def run(name: str) -> Callable[[], Any]:
            """Return a call of one view."""
            return lambda: timed(views[name], False)

        if not with_timers:
            return native_probe(run("without"), run("with"))
        with instrumented(timer):
            return native_probe(run("without"), run("with"))

    plain_probe, timer_probe = probe(False), probe(True)
    arms: dict[str, Any] = {}
    for name in views:
        out = summarize(samples[name])
        out["plain_ms"] = statistics.median(s["total_ns"] for s in plain_runs[name]) / 1e6
        out["inflation"] = out["total_ms"] / out["plain_ms"]
        key = "execute_field_" + name
        out["execute_field"] = {"plain": plain_probe[key], "instrumented": timer_probe[key]}
        arms[name] = out
    env = Report(
        "graphex-profile",
        repeat=args.repeat,
        large=args.large,
        packages=("django-graphex", "django"),
    ).environment()
    lines = render(env, args.repeat, args.large, arms)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / "graphex-profile.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    payload = {"repeat": args.repeat, "large": args.large, "environment": env, "arms": arms}
    (args.out_dir / "graphex-profile.json").write_text(
        json.dumps(payload, indent=2, default=str) + "\n", encoding="utf-8"
    )
    print("\n".join(lines))
    if any(
        a["execute_field"]["plain"] != a["execute_field"]["instrumented"] for a in arms.values()
    ):
        print("the timers changed the execute_field counts", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
