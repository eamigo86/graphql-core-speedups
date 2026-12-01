r"""Time the same workloads in every framework, with and without ``FastExecutor``.

Each framework runs in its own uv environment (their dependencies differ), writes
``NAME.txt`` and ``NAME.json`` under ``--out-dir`` (default ``bench/results/v0.3/frameworks-perf``)
and exits non-zero if the with and without results differ. Per workload, the harness first
checks that both results are identical (formatted data and errors, or the decoded HTTP bodies),
then times the two interleaved in one process (``measure_interleaved``, case data frozen with
``gc.freeze()``), with a control arm (the ``FastExecutor`` call again) as the noise floor of the
pairing. Workloads: ``large`` (5,000 persons, graphql-core issue 189), ``small`` (one person, 17
fields) and ``mixed`` (a custom resolver on ``Person.name`` and ``Pet.name``), where the framework
has a place for them.

From the repo root, with ``.`` building the accelerator (Rust, about a minute).
``--no-cache`` matters: uv does not rebuild a cached local directory when only its sources
change. ``--repeat`` defaults to 21; ``--large`` is the number of persons of ``large`` and
``mixed``. The recipe, one command per framework::

    RUN="uv run --no-cache --no-project -q --python 3.12 --with $PWD"
    $RUN python -I bench/frameworks_perf.py --only graphql-core
    $RUN --with ariadne python -I bench/frameworks_perf.py --only ariadne
    $RUN --with strawberry-graphql python -I bench/frameworks_perf.py --only strawberry
    $RUN --with django-graphex python -I bench/frameworks_perf.py --only django-graphex
    GX="django-graphex @ git+file:///Users/eamigo/Documents/Work/django-graphex@feat/speedups-markers"
    $RUN --with "$GX" \
        python -I bench/frameworks_perf.py --only django-graphex-markers
    $RUN python -I bench/frameworks_perf.py --only graphene
    $RUN --with fastapi --with httpx python -I bench/frameworks_perf.py --only fastapi
    $RUN --with litestar --with httpx python -I bench/frameworks_perf.py --only litestar
    $RUN --with django python -I bench/frameworks_perf.py --only django
    $RUN --with django python -I bench/frameworks_perf.py --only django-orm

``graphene`` only writes the incompatibility note (it pins ``graphql-core<3.3``): it is not timed.

django-graphex's own playground benchmark runs from a throwaway worktree of its markers branch
(its ``blog`` migrations are git-ignored, so generate them first)::

    git -C /Users/eamigo/Documents/Work/django-graphex worktree add --detach \
        /Users/eamigo/Documents/Work/django-graphex-worktrees/perf feat/speedups-markers
    cd /Users/eamigo/Documents/Work/django-graphex-worktrees/perf
    SPEEDUPS=/Users/eamigo/Documents/Work/graphql-core-speedups
    uv run --frozen --with $SPEEDUPS python examples/playground/manage.py makemigrations blog
    BENCH_SPEEDUPS_SOURCE="feat/native-resolvers <sha> (working tree)" \
    BENCH_SPEEDUPS_LABEL=native-resolvers uv run --frozen --with $SPEEDUPS \
        python benchmarks/fastexecutor_playground.py \
        | tee $SPEEDUPS/bench/results/v0.3/frameworks-perf/django-graphex-playground.txt
    git -C /Users/eamigo/Documents/Work/django-graphex worktree remove --force \
        /Users/eamigo/Documents/Work/django-graphex-worktrees/perf

Notes on what is measured:

- Async variants run on one event loop kept for the whole process (``asyncio.new_event_loop``), as a
  server does, instead of paying ``asyncio.run``'s loop creation in every call.
- Strawberry (a) is the framework as it ships. Strawberry (b), "potential, not Strawberry's
  behaviour", has the harness set ``__graphql_speedups__`` on the basic-field closures
  (``("attr", python_name, "getattr_strict")``, by wrapping
  ``GraphQLCoreConverter.from_resolver``) and
  on ``optimized_is_awaitable`` (``("is_awaitable", "builtins_not_awaitable")``).
- django-graphex runs through the real ``GraphQLView`` with ``RequestFactory``, ``middleware=[]``,
  default settings except ``DEFAULT_PAGE_SIZE`` and models in in-memory SQLite: the whole request,
  ORM included. ``DEFAULT_PAGE_SIZE`` is raised from 100 to the ``large`` count, so the list returns
  every person, as in the other frameworks; a deployment with the default returns 100 per page.
- django-orm is the control of django-graphex: the ``django`` views (sync view + ``graphql_sync``,
  async view + ``graphql``, ``JsonResponse``, the shared schema and queries) over the same models
  and rows as django-graphex, with the root value loaded from the database on every request
  (``select_related`` plus ``Prefetch("pet_set", to_attr="pets")``, in ``sync_to_async`` for the
  async view). Pet's reverse accessor is ``pet_set`` in both cases (django-graphex exposes it as
  ``petSet``), so the ORM case can prefetch into a plain ``pets`` list. It differs from ``django``
  only in where the data comes from, and has no ``mixed`` workload, like ``django``.
- The web frameworks are timed through their test clients: the whole request, JSON included, with
  plain graphql-core inside the route.

No ``from __future__ import annotations``: Strawberry, FastAPI and Litestar must evaluate the
annotations of function-local classes eagerly.
"""

# mypy: ignore-errors
# (the frameworks are not dependencies of this repo, so their imports cannot be typed)

import argparse
import asyncio
import enum
import gc
import importlib.metadata as md
import json
import sys
import types
from collections.abc import Callable
from functools import partial
from inspect import isawaitable
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # python -I drops the cwd

import graphql
from graphql import graphql_sync
from graphql_core_speedups import FastExecutor
from graphql_core_speedups import executor as fast_module

from bench import large_response, mixed, small_query
from bench._harness import _run, environment, measure_interleaved
from bench.run import _fmt
from bench.schema import PET_TYPES, SCHEMA, SDL, make_people, make_root

REPO = Path(__file__).resolve().parents[1]
DEFAULT_OUT = Path("bench/results/v0.3/frameworks-perf")
_X = "\N{MULTIPLICATION SIGN}"
RUNNER = asyncio.new_event_loop()
"""One event loop for every async variant of the process."""
asyncio.set_event_loop(RUNNER)


class ResultMismatch(AssertionError):
    """The with and without ``FastExecutor`` results are not identical."""


def _same(result: Any) -> Any:
    """Return the result unchanged (the default view)."""
    return result


def native_probe(plain: Callable[[], Any], fast: Callable[[], Any]) -> dict[str, Any]:
    """Count ``execute_field`` calls and inspect the ``FastExecutor`` built, for one call each.

    Args:
        plain: Runs the workload without ``FastExecutor``.
        fast: Runs the workload with it.

    Returns:
        ``execute_field`` calls without and with, the executors built and whether the first one
        took the native path (``_fast``), or None when none was built.
    """
    from graphql.execution.incremental.incremental_executor import IncrementalExecutor

    calls = {"n": 0}
    built: list[Any] = []
    execute_field, init = IncrementalExecutor.execute_field, fast_module.FastExecutor.__init__

    def spy(self: Any, *args: Any, **kwargs: Any) -> Any:
        """Count one ``execute_field`` call."""
        calls["n"] += 1
        return execute_field(self, *args, **kwargs)

    def capture(self: Any, *args: Any, **kwargs: Any) -> None:
        """Record each executor built, after its ``__init__`` chose a path."""
        init(self, *args, **kwargs)
        built.append(self)

    IncrementalExecutor.execute_field = spy
    fast_module.FastExecutor.__init__ = capture
    try:
        plain()
        n_plain, calls["n"] = calls["n"], 0
        fast()
        n_fast = calls["n"]
    finally:
        IncrementalExecutor.execute_field, fast_module.FastExecutor.__init__ = execute_field, init
    return {
        "execute_field_without": n_plain,
        "execute_field_with": n_fast,
        "executors_built": len(built),
        "native": getattr(built[0], "_fast", None) if built else None,
        "executor_class": type(built[0]).__name__ if built else None,
    }


def dist_source(name: str) -> str:
    """Describe where an installed distribution came from.

    Args:
        name: The distribution name.

    Returns:
        ``index``, or the VCS url and commit, or the local directory url.
    """
    text = md.distribution(name).read_text("direct_url.json")
    if not text:
        return "index"
    info = json.loads(text)
    commit = info.get("vcs_info", {}).get("commit_id")
    return f"{info.get('url')}@{commit}" if commit else str(info.get("url"))


def machine_line(env: dict[str, Any]) -> str:
    """Format the header line that names the interpreter and the machine.

    Args:
        env: The mapping returned by ``bench._harness.environment``.

    Returns:
        One line; the power source is only there where the platform reports one (macOS).
    """
    line = (
        f"python {env['python_version']}, {env['cpu_brand'] or 'unknown CPU'} "
        f"({env['cpu_count']} cpus), {env['os']} {env['os_release']}"
    )
    return f"{line}, power: {env['power_source']}" if env["power_source"] else line


class Report:
    """The rows, lines and environment of one framework's run."""

    def __init__(self, name: str, *, repeat: int, large: int, packages: tuple[str, ...]) -> None:
        """Create a report.

        Args:
            name: The report name (the ``--only`` value).
            repeat: Recorded rounds per case.
            large: Number of persons of the ``large`` and ``mixed`` workloads.
            packages: Distributions whose versions go in the environment block.
        """
        self.name, self.repeat, self.large = name, repeat, large
        self.rows: list[dict[str, Any]] = []
        self.extra: list[str] = []
        self.packages = packages

    def compare(
        self,
        workload: str,
        variant: str,
        plain: Callable[[], Any],
        fast: Callable[[], Any],
        *,
        view: Callable[[Any], Any] = _same,
        min_sample_s: float = 0.2,
    ) -> dict[str, Any]:
        """Check the two calls are identical, then time them interleaved.

        Args:
            workload: ``large``, ``small`` or ``mixed``.
            variant: The framework entry point or variant.
            plain: Runs the workload without ``FastExecutor``.
            fast: Runs it with ``FastExecutor``.
            view: Turns a call's raw result into the comparable value (formatted data and
                errors, or the decoded body). It runs outside the timed calls.
            min_sample_s: Minimum duration of one sample.

        Returns:
            The recorded row.

        Raises:
            ResultMismatch: If the results differ or carry errors.
        """
        a, b = view(plain()), view(fast())
        if a != b:
            raise ResultMismatch(f"{self.name} {variant} {workload}: results differ")
        if not a or (isinstance(a, dict) and (a.get("errors") or not a.get("data"))):
            raise ResultMismatch(f"{self.name} {variant} {workload}: errors or no data: {a!r:.200}")
        probe = native_probe(plain, fast)
        # The data stays alive for the whole run: freezing it keeps full GC passes from landing
        # in some samples and not in others.
        gc.collect()
        gc.freeze()
        try:
            m = measure_interleaved(
                {"plain": plain, "fast": fast, "control": fast},
                repeat=self.repeat,
                min_sample_s=min_sample_s,
            )
        finally:
            gc.unfreeze()
        p, f, c = m["plain"], m["fast"], m["control"]
        row = {
            "workload": workload,
            "variant": variant,
            "identical": True,
            "speedup": p.median_s / f.median_s,
            "control": f.median_s / c.median_s,
            "without": p.to_dict(),
            "with": f.to_dict(),
            "control_arm": c.to_dict(),
            **probe,
        }
        self.rows.append(row)
        print(
            f"{variant} / {workload}: without {_fmt(p.median_s)} (IQR {p.iqr_pct:.1f} %), "
            f"with {_fmt(f.median_s)} (IQR {f.iqr_pct:.1f} %), {row['speedup']:.3f}{_X}, "
            f"control {row['control']:.3f}{_X}; execute_field {probe['execute_field_without']} -> "
            f"{probe['execute_field_with']}, native {probe['native']}",
            flush=True,
        )
        return row

    def environment(self) -> dict[str, Any]:
        """Describe the machine, the packages and the speedups checkout.

        Returns:
            A JSON-serializable mapping.
        """
        env = environment()
        env["packages"] = {}
        for pkg in ("graphql-core-speedups", *self.packages):
            try:
                env["packages"][pkg] = f"{md.version(pkg)} ({dist_source(pkg)})"
            except md.PackageNotFoundError:
                env["packages"][pkg] = None
        env["speedups_git_sha"] = _run("git", "-C", str(REPO), "rev-parse", "HEAD")
        env["speedups_git_dirty"] = bool(
            _run("git", "-C", str(REPO), "status", "--porcelain", "--untracked-files=no")
        )
        env["native_extension"] = fast_module._native is not None
        return env

    def write(self, out_dir: Path) -> None:
        """Print and write the table, the environment and the JSON.

        Args:
            out_dir: The results directory.
        """
        env = self.environment()
        lines = [
            f"{self.name}: with and without FastExecutor, interleaved in one process, "
            f"repeat {self.repeat}, large = {self.large} persons",
            machine_line(env),
            f"speedups git {env['speedups_git_sha']}"
            f"{' (dirty)' if env['speedups_git_dirty'] else ''}, "
            f"native extension: {env['native_extension']}",
            f"graphql-core {env['graphql_core_version']} ({env['graphql_core_source']})",
            *(f"{pkg}: {ver}" for pkg, ver in env["packages"].items()),
            "speed-up = without median / with median; control = the with arm against itself",
            "(the noise floor of the pairing: it should read 1.000x)",
            "",
            "| variant | workload | without median | with median | speed-up | without IQR % "
            "| with IQR % | control | execute_field without -> with | native |",
            "|---|---|---|---|---|---|---|---|---|---|",
        ]
        for r in self.rows:
            lines.append(
                f"| {r['variant']} | {r['workload']} | {_fmt(r['without']['median_s'])} "
                f"| {_fmt(r['with']['median_s'])} | {r['speedup']:.3f}{_X} "
                f"| {r['without']['iqr_pct']:.1f} | {r['with']['iqr_pct']:.1f} "
                f"| {r['control']:.3f}{_X} | {r['execute_field_without']} -> "
                f"{r['execute_field_with']} | {r['native']} |"
            )
        lines += ["", *self.extra]
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / f"{self.name}.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
        payload = {
            "framework": self.name,
            "repeat": self.repeat,
            "large": self.large,
            "environment": env,
            "rows": self.rows,
            "remarks": self.extra,
        }
        (out_dir / f"{self.name}.json").write_text(
            json.dumps(payload, indent=2, default=str) + "\n", encoding="utf-8"
        )
        print("\n".join(lines))

    def remark(self, line: str) -> None:
        """Record a free-form line for the report footer.

        Args:
            line: The line.
        """
        self.extra.append(line)
        print(line, flush=True)


def _workloads() -> dict[str, tuple[str, str]]:
    """Return the query and the schema kind of each workload.

    Returns:
        Workload name to ``(query, kind)``.
    """
    return {
        "large": (large_response.QUERY, "plain"),
        "small": (small_query.QUERY, "plain"),
        "mixed": (large_response.QUERY, "mixed"),
    }


# --- graphql-core ----------------------------------------------------------------------------


def graphql_core(rep: Report) -> None:
    """Time ``execute_sync`` and ``execute`` on the benchmark cases.

    Args:
        rep: The report to fill.
    """
    cases = {
        "large": large_response.build(rep.large),
        "small": small_query.build(),
        "mixed": mixed.build(rep.large),
    }

    def run_sync(case: Any, cls: Any) -> Any:
        """Execute synchronously."""
        return case.execute(cls)

    def run_async(case: Any, cls: Any) -> Any:
        """Execute with ``execute`` on the shared loop, awaiting only if it returned a coroutine."""

        async def go() -> Any:
            result = graphql.execute(
                case.schema, case.document, case.root_value, executor_class=cls
            )
            return await result if isawaitable(result) else result

        return RUNNER.run_until_complete(go())

    for workload, case in cases.items():
        for variant, run in (("execute_sync", run_sync), ("execute (async)", run_async)):
            rep.compare(
                workload,
                variant,
                partial(run, case, None),
                partial(run, case, FastExecutor),
                view=lambda r: r.formatted,
                min_sample_s=case.min_sample_s,
            )


# --- Ariadne ---------------------------------------------------------------------------------


def ariadne(rep: Report) -> None:
    """Time ``graphql_sync`` and the async ``graphql`` through Ariadne.

    Args:
        rep: The report to fill.
    """
    import ariadne as ar

    root = make_root(rep.large)
    schemas = {}
    for kind in ("plain", "mixed"):
        binds = []
        if kind == "mixed":
            for type_name in ("Person", "Pet"):
                bind = ar.ObjectType(type_name)
                bind.set_field("name", mixed.resolve_name)
                binds.append(bind)
        schemas[kind] = ar.make_executable_schema(SDL, *binds)

    def run_sync(schema: Any, query: str, cls: Any) -> Any:
        """Call ``graphql_sync``."""
        return ar.graphql_sync(
            schema, {"query": query}, root_value=root, execution_context_class=cls
        )

    def run_async(schema: Any, query: str, cls: Any) -> Any:
        """Await ``graphql`` on the shared loop."""

        async def go() -> Any:
            return await ar.graphql(
                schema, {"query": query}, root_value=root, execution_context_class=cls
            )

        return RUNNER.run_until_complete(go())

    for workload, (query, kind) in _workloads().items():
        for variant, run in (("graphql_sync", run_sync), ("graphql (async)", run_async)):
            rep.compare(
                workload,
                variant,
                partial(run, schemas[kind], query, None),
                partial(run, schemas[kind], query, FastExecutor),
                view=lambda r: r[1],
            )


# --- Strawberry ------------------------------------------------------------------------------


def _strawberry_query(n: int, is_mixed: bool) -> Any:
    """Build Strawberry's version of the benchmark schema and its data.

    Args:
        n: Number of persons.
        is_mixed: Whether ``Person.name`` and ``Pet.name`` are custom resolvers.

    Returns:
        The ``Query`` type; its resolvers return the data built here.
    """
    import strawberry

    def resolve_name(root: Any) -> str:
        """Return the stored name, as a custom resolver."""
        return root.raw_name

    @strawberry.enum
    class PetType(enum.Enum):
        """The kind of pet."""

        DOG = "DOG"
        CAT = "CAT"
        BIRD = "BIRD"

    @strawberry.type
    class Address:
        """Street address."""

        street: str
        number: int

    @strawberry.type
    class Job:
        """Employment."""

        id: strawberry.ID
        org_name: str

    @strawberry.type
    class Partner:
        """Partner of a person."""

        id: strawberry.ID
        name: str

    @strawberry.type
    class School:
        """School attended."""

        id: strawberry.ID
        name: str

    @strawberry.type
    class Pet:
        """A pet."""

        type: PetType
        if is_mixed:
            raw_name: strawberry.Private[str]
            name: str = strawberry.field(resolver=resolve_name)
        else:
            name: str

    @strawberry.type
    class Person:
        """A person with nested objects."""

        id: strawberry.ID
        lastname: str
        age: int
        address: Address
        job: Job
        partner: Partner
        pets: list[Pet]
        school: School
        if is_mixed:
            raw_name: strawberry.Private[str]
            name: str = strawberry.field(resolver=resolve_name)
        else:
            name: str

    def name_kw(value: str) -> dict[str, str]:
        """Return the constructor argument that stores a name."""
        return {"raw_name": value} if is_mixed else {"name": value}

    people = [
        Person(
            id=strawberry.ID(str(p.id)),
            lastname=p.lastname,
            age=p.age,
            address=Address(street=p.address.street, number=p.address.number),
            job=Job(id=strawberry.ID(str(p.job.id)), org_name=p.job.org_name),
            partner=Partner(id=strawberry.ID(str(p.partner.id)), name=p.partner.name),
            pets=[Pet(type=PetType(x.type), **name_kw(x.name)) for x in p.pets],
            school=School(id=strawberry.ID(str(p.school.id)), name=p.school.name),
            **name_kw(p.name),
        )
        for p in make_people(n)
    ]

    @strawberry.type
    class Query:
        """The query root."""

        @strawberry.field
        def people(self) -> list[Person]:
            """Return every person.

            Returns:
                The people.
            """
            return people

        @strawberry.field
        def person(self) -> Person:
            """Return the first person.

            Returns:
                The person.
            """
            return people[0]

    return Query


def _strawberry_view(result: Any) -> dict[str, Any]:
    """Return a result's data and formatted errors, as one comparable dict."""
    out: dict[str, Any] = {"data": result.data}
    if result.errors:
        out["errors"] = [e.formatted for e in result.errors]
    return out


MARKED = {"closures": 0}
"""How many basic-field closures ``apply_strawberry_markers`` marked."""


def apply_strawberry_markers() -> None:
    """Mark Strawberry's basic-field closures and ``optimized_is_awaitable`` (the "potential").

    Wraps ``GraphQLCoreConverter.from_resolver`` so every ``_get_basic_result`` closure it
    builds from now on carries ``("attr", python_name, "getattr_strict")`` (a basic field is exactly
    ``getattr(source, python_name)``), and marks ``optimized_is_awaitable``, which is false for
    exact builtins. Applies to schemas built after the call; it is not Strawberry's behaviour.
    """
    from strawberry.execution import optimized_is_awaitable
    from strawberry.schema.schema_converter import GraphQLCoreConverter

    optimized_is_awaitable.__graphql_speedups__ = ("is_awaitable", "builtins_not_awaitable")
    original = GraphQLCoreConverter.from_resolver

    def from_resolver(self: Any, field: Any) -> Any:
        """Build Strawberry's resolver, then mark it when it is the basic-field closure."""
        resolver = original(self, field)
        if resolver.__name__ == "_get_basic_result":
            resolver.__graphql_speedups__ = ("attr", field.python_name, "getattr_strict")
            MARKED["closures"] += 1
        return resolver

    GraphQLCoreConverter.from_resolver = from_resolver


def strawberry_(rep: Report) -> None:
    """Time Strawberry's ``execute_sync`` and ``execute``: as shipped, then with markers applied.

    Args:
        rep: The report to fill.
    """
    import strawberry
    from strawberry.schema.schema import StrawberryGraphQLCoreExecutionContext

    class Fast(FastExecutor, StrawberryGraphQLCoreExecutionContext):
        """Strawberry's execution context on top of FastExecutor."""

    def schemas() -> dict[str, tuple[Any, Any]]:
        """Build the plain and the Fast schema of each kind of workload."""
        out = {}
        for kind in ("plain", "mixed"):
            query = _strawberry_query(rep.large, kind == "mixed")
            out[kind] = (
                strawberry.Schema(query=query),
                strawberry.Schema(query=query, execution_context_class=Fast),
            )
        return out

    def run_sync(schema: Any, query: str) -> Any:
        """Call ``Schema.execute_sync``."""
        return schema.execute_sync(query)

    def run_async(schema: Any, query: str) -> Any:
        """Await ``Schema.execute`` on the shared loop."""
        return RUNNER.run_until_complete(schema.execute(query))

    def run_all(label: str, built: dict[str, tuple[Any, Any]]) -> None:
        """Compare every workload and entry point of one build."""
        for workload, (query, kind) in _workloads().items():
            query = query.replace("org_name", "orgName")
            plain, fast = built[kind]
            for variant, run in (("execute_sync", run_sync), ("execute (async)", run_async)):
                rep.compare(
                    workload,
                    f"{label} {variant}",
                    partial(run, plain, query),
                    partial(run, fast, query),
                    view=_strawberry_view,
                )

    # (a) first: the marker on ``optimized_is_awaitable`` is global once applied.
    run_all("(a) as shipped:", schemas())
    apply_strawberry_markers()
    run_all(
        "(b) POTENTIAL, NOT STRAWBERRY'S BEHAVIOUR (markers applied by the harness):", schemas()
    )
    rep.remark(
        f"(b): the harness marked {MARKED['closures']} basic-field closures "
        "(getattr_strict) and optimized_is_awaitable (builtins_not_awaitable); Strawberry does "
        "not set these markers."
    )


# --- django-graphex --------------------------------------------------------------------------


def _django_setup(*apps: str, **extra: Any) -> None:
    """Configure in-memory Django (default settings) and set it up.

    Args:
        *apps: Installed apps besides ``contenttypes`` (a ``perfapp.Config`` entry is added).
        **extra: More settings (they replace the defaults of the same name).
    """
    import django
    from django.apps import AppConfig
    from django.conf import settings

    # An installed app without files: related names only resolve for installed apps.
    module = types.ModuleType("perfapp")
    module.Config = type("Config", (AppConfig,), {"name": "perfapp", "path": "."})
    sys.modules["perfapp"] = module
    settings.configure(
        **{
            "SECRET_KEY": "x",
            "USE_TZ": True,
            "ALLOWED_HOSTS": ["*"],
            "INSTALLED_APPS": ["django.contrib.contenttypes", *apps, "perfapp.Config"],
            # A shared-cache in-memory database, the same in every Django case: the thread that
            # ``sync_to_async`` uses (``django-orm``) sees the tables the main thread created,
            # which a plain ``:memory:`` database (one per connection) would not.
            "DATABASES": {
                "default": {
                    "ENGINE": "django.db.backends.sqlite3",
                    "NAME": "file:perfapp?mode=memory&cache=shared",
                    "OPTIONS": {"uri": True},
                }
            },
            "DEFAULT_AUTO_FIELD": "django.db.models.AutoField",
            **extra,
        }
    )
    django.setup()


def _django_models(n: int) -> tuple[Any, ...]:
    """Define the Address/Job/Partner/School/Person/Pet models, create their tables and fill them.

    Both Django cases that read from a database use it, so they serve the same rows. The reverse
    accessor of ``Pet.person`` is ``pet_set`` (the default, spelled out): the ORM case prefetches
    into a plain ``pets`` list, and Django refuses a ``to_attr`` equal to a reverse accessor.

    Args:
        n: Number of persons (and of each related row; one pet per person).

    Returns:
        The model classes: Address, Job, Partner, School, Person, Pet. Call it once per process,
        after ``_django_setup``.
    """
    from django.db import connection, models

    class Address(models.Model):
        """Street address."""

        street = models.CharField(max_length=50)
        number = models.IntegerField()

        class Meta:
            """Bind to the in-script app."""

            app_label = "perfapp"

    class Job(models.Model):
        """Employment."""

        org_name = models.CharField(max_length=50)

        class Meta:
            """Bind to the in-script app."""

            app_label = "perfapp"

    class Partner(models.Model):
        """Partner of a person."""

        name = models.CharField(max_length=50)

        class Meta:
            """Bind to the in-script app."""

            app_label = "perfapp"

    class School(models.Model):
        """School attended."""

        name = models.CharField(max_length=50)

        class Meta:
            """Bind to the in-script app."""

            app_label = "perfapp"

    class Person(models.Model):
        """A person with related objects."""

        name = models.CharField(max_length=50)
        lastname = models.CharField(max_length=50)
        age = models.IntegerField()
        address = models.ForeignKey(Address, on_delete=models.CASCADE)
        job = models.ForeignKey(Job, on_delete=models.CASCADE)
        partner = models.ForeignKey(Partner, on_delete=models.CASCADE)
        school = models.ForeignKey(School, on_delete=models.CASCADE)

        class Meta:
            """Bind to the in-script app."""

            app_label = "perfapp"

    class Pet(models.Model):
        """A pet."""

        person = models.ForeignKey(Person, on_delete=models.CASCADE, related_name="pet_set")
        name = models.CharField(max_length=50)
        type = models.CharField(max_length=4, choices=[(t, t) for t in PET_TYPES])

        class Meta:
            """Bind to the in-script app."""

            app_label = "perfapp"

    with connection.schema_editor() as editor:
        for model in (Address, Job, Partner, School, Person, Pet):
            editor.create_model(model)
    people = make_people(n)
    Address.objects.bulk_create(
        [Address(street=p.address.street, number=p.address.number) for p in people]
    )
    Job.objects.bulk_create([Job(org_name=p.job.org_name) for p in people])
    Partner.objects.bulk_create([Partner(name=p.partner.name) for p in people])
    School.objects.bulk_create([School(name=p.school.name) for p in people])
    Person.objects.bulk_create(
        [
            Person(
                name=p.name,
                lastname=p.lastname,
                age=p.age,
                address_id=i,
                job_id=i,
                partner_id=i,
                school_id=i,
            )
            for i, p in enumerate(people, 1)
        ]
    )
    Pet.objects.bulk_create(
        [
            Pet(person_id=i, name=pet.name, type=pet.type)
            for i, p in enumerate(people, 1)
            for pet in p.pets
        ]
    )
    return Address, Job, Partner, School, Person, Pet


def _graphex_workloads(n: int) -> dict[str, tuple[Any, str]]:
    """Set up django-graphex over the shared models and return each workload's schema and query.

    Args:
        n: Number of persons; it is also the default page size, so the list returns every one.

    Returns:
        ``large``, ``small`` and ``mixed`` to the schema and the query text.
    """
    # django-graphex pages lists by 100 by default; the other frameworks return every person.
    _django_setup("django_graphex", DJANGO_GRAPHEX={"DEFAULT_PAGE_SIZE": n})
    from django_graphex.core import ObjectType
    from django_graphex.fields import DjangoListObjectField, DjangoObjectField
    from django_graphex.registry import Registry
    from django_graphex.schema import DjangoGraphQLSchema
    from django_graphex.types import DjangoListObjectType, DjangoObjectType

    Address, Job, Partner, School, Person, Pet = _django_models(n)

    def build_schema(is_mixed: bool) -> Any:
        """Build a schema over the models, with a registry of its own (one per kind)."""
        reg = Registry()

        def object_type(target: Any, suffix: str) -> Any:
            """Return a model's object type, with a custom ``name`` resolver on Person and Pet."""

            class Type(DjangoObjectType):
                """The object type of one model."""

                class Meta:
                    """Model binding."""

                    model = target
                    name = target.__name__ + suffix
                    registry = reg

                if is_mixed and target in (Person, Pet):
                    resolve_name = staticmethod(mixed.resolve_name)

            return Type

        suffix = "M" if is_mixed else ""
        for model in (Address, Job, Partner, School, Pet):
            object_type(model, suffix)
        person_type = object_type(Person, suffix)

        class PersonList(DjangoListObjectType):
            """The person list type."""

            class Meta:
                """Model binding."""

                model = Person
                name = "PersonList" + suffix
                registry = reg

        class Query(ObjectType):
            """The query root."""

            people = DjangoListObjectField(PersonList)
            person = DjangoObjectField(person_type)

        return DjangoGraphQLSchema(query=Query)

    schemas = {"plain": build_schema(False), "mixed": build_schema(True)}
    fields = (
        "id name lastname age address { street number } job { id orgName } "
        "partner { id name } petSet { results { name type } } school { id name }"
    )
    queries = {
        "large": f"{{ people {{ results {{ {fields} }} }} }}",
        "small": f"{{ person(id: 1) {{ {fields} }} }}",
    }
    queries["mixed"] = queries["large"]
    return {
        "large": (schemas["plain"], queries["large"]),
        "small": (schemas["plain"], queries["small"]),
        "mixed": (schemas["mixed"], queries["mixed"]),
    }


def _graphex_request(query: str) -> Any:
    """Build the ``POST /graphql`` request of a query through ``RequestFactory``."""
    from django.test import RequestFactory

    return RequestFactory().post(
        "/graphql", json.dumps({"query": query}), content_type="application/json"
    )


def _graphex_serve(view: Any, query: str) -> Any:
    """POST the query to the view."""
    return view(_graphex_request(query))


def django_graphex(rep: Report) -> None:
    """Time django-graphex's real ``GraphQLView`` (whole request) on Person/Pet models.

    Args:
        rep: The report to fill.
    """
    workloads = _graphex_workloads(rep.large)
    from django_graphex.views import GraphQLView

    def body(response: Any) -> Any:
        """Decode a successful response."""
        assert response.status_code == 200, response.content[:300]
        return json.loads(response.content)

    for workload, (schema, query) in workloads.items():
        plain = GraphQLView.as_view(schema=schema, graphiql=False, middleware=[])
        fast = GraphQLView.as_view(
            schema=schema, graphiql=False, middleware=[], executor_class=FastExecutor
        )
        rep.compare(
            workload,
            "GraphQLView (RequestFactory)",
            partial(_graphex_serve, plain, query),
            partial(_graphex_serve, fast, query),
            view=body,
        )


# --- Graphene --------------------------------------------------------------------------------


def graphene(rep: Report) -> None:
    """Record that Graphene cannot be measured: it pins ``graphql-core<3.3``.

    Args:
        rep: The report to fill.
    """
    rep.remark("graphene: not compatible (requires graphql-core < 3.3); not timed.")


# --- Web frameworks --------------------------------------------------------------------------


def _web_queries() -> dict[str, str]:
    """Return the workloads of the web frameworks (plain graphql-core inside the route)."""
    return {"large": large_response.QUERY, "small": small_query.QUERY}


def fastapi(rep: Report) -> None:
    """Time FastAPI end to end: a ``def`` route (``graphql_sync``) and an ``async def`` one.

    Args:
        rep: The report to fill.
    """
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from pydantic import BaseModel

    root = make_root(rep.large)
    app = FastAPI()

    class GraphQLRequest(BaseModel):
        """The request body."""

        query: str

    def routes(label: str, cls: Any) -> None:
        """Register the sync and async routes of one executor."""

        def sync_endpoint(request: GraphQLRequest) -> Any:
            """Run the query in the thread pool."""
            return graphql_sync(SCHEMA, request.query, root, executor_class=cls).formatted

        async def async_endpoint(request: GraphQLRequest) -> Any:
            """Await the query on the event loop."""
            return (
                await graphql.graphql(SCHEMA, request.query, root, executor_class=cls)
            ).formatted

        app.post(f"/sync-{label}")(sync_endpoint)
        app.post(f"/async-{label}")(async_endpoint)

    routes("plain", None)
    routes("fast", FastExecutor)
    with TestClient(app) as client:
        _web_compare(
            rep, client.post, {"sync": "def + graphql_sync", "async": "async def + graphql"}
        )


def _web_compare(rep: Report, post: Callable[..., Any], variants: dict[str, str]) -> None:
    """Compare ``/<kind>-plain`` with ``/<kind>-fast`` for every variant and workload.

    Args:
        rep: The report to fill.
        post: The client's ``post``; it may return a coroutine already run on the shared loop.
        variants: Route prefix to the variant label.
    """

    def body(response: Any) -> Any:
        """Decode a successful response."""
        assert response.status_code == 200, response.content[:300]
        return response.json()

    for workload, query in _web_queries().items():
        for prefix, label in variants.items():
            rep.compare(
                workload,
                label,
                partial(post, f"/{prefix}-plain", json={"query": query}),
                partial(post, f"/{prefix}-fast", json={"query": query}),
                view=body,
            )


def litestar(rep: Report) -> None:
    """Time Litestar end to end: a sync handler (``sync_to_thread=True``) and an async handler.

    Args:
        rep: The report to fill.
    """
    from litestar import Litestar, post
    from litestar.params import JSONBody
    from litestar.testing import TestClient

    root = make_root(rep.large)
    handlers = []

    def make(label: str, cls: Any) -> None:
        """Build the sync and async handlers of one executor."""

        @post(f"/sync-{label}", name=f"sync_{label}", sync_to_thread=True, status_code=200)
        def sync_handler(data: JSONBody[dict]) -> dict:
            """Run the query in a worker thread."""
            return graphql_sync(SCHEMA, data["query"], root, executor_class=cls).formatted

        @post(f"/async-{label}", name=f"async_{label}", status_code=200)
        async def async_handler(data: JSONBody[dict]) -> dict:
            """Await the query on the event loop."""
            return (
                await graphql.graphql(SCHEMA, data["query"], root, executor_class=cls)
            ).formatted

        handlers.extend([sync_handler, async_handler])

    make("plain", None)
    make("fast", FastExecutor)
    with TestClient(app=Litestar(handlers)) as client:
        _web_compare(
            rep, client.post, {"sync": "sync + sync_to_thread", "async": "async + graphql"}
        )


def _django_web(rep: Report, load: Callable[[str], Any], aload: Callable[[str], Any]) -> None:
    """Time Django end to end: a sync view with ``graphql_sync``, an async view with ``graphql``.

    Args:
        rep: The report to fill.
        load: Returns the root value of a query (called in the sync view).
        aload: Awaitable twin of ``load`` for the async view.
    """
    from django.http import JsonResponse
    from django.test import AsyncClient, Client
    from django.urls import path
    from django.views.decorators.csrf import csrf_exempt

    patterns = []

    def make(label: str, cls: Any) -> None:
        """Build the sync and async views of one executor."""

        @csrf_exempt
        def sync_view(request: Any) -> Any:
            """Run the query in the (WSGI) thread."""
            query = json.loads(request.body)["query"]
            return JsonResponse(
                graphql_sync(SCHEMA, query, load(query), executor_class=cls).formatted
            )

        @csrf_exempt
        async def async_view(request: Any) -> Any:
            """Await the query on the event loop."""
            query = json.loads(request.body)["query"]
            result = await graphql.graphql(SCHEMA, query, await aload(query), executor_class=cls)
            return JsonResponse(result.formatted)

        patterns.extend([path(f"sync-{label}", sync_view), path(f"async-{label}", async_view)])

    make("plain", None)
    make("fast", FastExecutor)
    urls = types.ModuleType("perfapp.urls")
    urls.urlpatterns = patterns
    sys.modules["perfapp.urls"] = urls
    client, aclient = Client(), AsyncClient()
    dumps = json.dumps

    def post(url: str, json: Any) -> Any:
        """POST through the sync client for sync routes, the async client for async routes."""
        data = {"data": dumps(json), "content_type": "application/json"}
        if url.startswith("/async"):
            return RUNNER.run_until_complete(aclient.post(url, **data))
        return client.post(url, **data)

    _web_compare(rep, post, {"sync": "sync view + graphql_sync", "async": "async view + graphql"})


def django(rep: Report) -> None:
    """Time Django end to end over in-memory dataclasses (the root value is built once).

    Args:
        rep: The report to fill.
    """
    _django_setup(ROOT_URLCONF="perfapp.urls", MIDDLEWARE=[])
    root = make_root(rep.large)

    async def aload(query: str) -> Any:
        """Return the prebuilt root."""
        return root

    _django_web(rep, lambda query: root, aload)


def django_orm(rep: Report) -> None:
    """Time the ``django`` views with the root loaded from the database on every request.

    The control of the django-graphex case: the same models and rows, the same views and schema as
    ``django``, with the ORM as the only change to where the data comes from. A request loads the
    people with one query plus one prefetch, into the attributes graphql-core's default resolver
    reads (``pets`` is a list from ``Prefetch(..., to_attr="pets")``).

    Args:
        rep: The report to fill.
    """
    _django_setup(ROOT_URLCONF="perfapp.urls", MIDDLEWARE=[])
    from asgiref.sync import sync_to_async
    from django.db.models import Prefetch

    Person = _django_models(rep.large)[4]
    people = Person.objects.select_related("address", "job", "partner", "school").prefetch_related(
        Prefetch("pet_set", to_attr="pets")
    )
    first = Person.objects.earliest("pk").pk

    def load(query: str) -> Any:
        """Load the root value: the people, or the first one, as the query asks."""
        if query == small_query.QUERY:
            return {"person": people.get(pk=first)}
        # ``.all()`` clones the queryset: evaluating ``people`` itself would fill its result cache
        # once and serve every later request from memory.
        return {"people": list(people.all())}

    # Django's ORM refuses to run on the event loop (SynchronousOnlyOperation).
    _django_web(rep, load, sync_to_async(load))


# --- Command line ----------------------------------------------------------------------------

FRAMEWORKS: dict[str, tuple[Callable[[Report], None], tuple[str, ...]]] = {
    "graphql-core": (graphql_core, ()),
    "ariadne": (ariadne, ("ariadne",)),
    "strawberry": (strawberry_, ("strawberry-graphql",)),
    "django-graphex": (django_graphex, ("django-graphex", "django")),
    "django-graphex-markers": (django_graphex, ("django-graphex", "django")),
    "graphene": (graphene, ()),
    "fastapi": (fastapi, ("fastapi", "starlette", "httpx", "pydantic")),
    "litestar": (litestar, ("litestar", "httpx")),
    "django": (django, ("django",)),
    "django-orm": (django_orm, ("django",)),
}


def main(argv: list[str] | None = None) -> int:
    """Run one framework's workloads and write its report.

    Args:
        argv: The command line, or None for ``sys.argv``.

    Returns:
        The exit code: 0 on success.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--only", required=True, choices=list(FRAMEWORKS))
    parser.add_argument("--repeat", type=int, default=21)
    parser.add_argument("--large", type=int, default=5000, help="persons in large and mixed")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)
    run, packages = FRAMEWORKS[args.only]
    rep = Report(args.only, repeat=args.repeat, large=args.large, packages=packages)
    run(rep)
    rep.write(args.out_dir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
