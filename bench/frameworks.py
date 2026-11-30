"""Report whether each framework's users get FastExecutor's native path, and why not.

One invocation per framework, each in its own uv environment (their graphql-core ranges
differ), prints a short report and writes ``bench/results/v0.2/frameworks/NAME.txt``. From the
repo root, with ``.`` building the accelerator (Rust, about a minute). ``--no-cache`` matters:
uv does not rebuild a cached local directory when only its sources change, so without it the
report can silently measure an older build.

    RUN="uv run --no-cache --no-project -q --python 3.12"
    $RUN --with strawberry-graphql --with . python -I bench/frameworks.py strawberry
    $RUN --with ariadne --with . python -I bench/frameworks.py ariadne
    $RUN --with graphene python -I bench/frameworks.py graphene
    $RUN --with django-graphex --with . python -I bench/frameworks.py django-graphex

The probe knows the 0.2.0 eligibility: a field is native-eligible when its resolver is None, the
default resolver or carries a valid ``__graphql_speedups__`` marker, and the ``is_awaitable`` of the
executor may be the sync sentinel, graphql-core's own or a marked hook. Reports of earlier
versions stay under ``bench/results/v0.1``.

graphene pins ``graphql-core<3.3``, so the accelerator cannot be installed with it: its report
only shows the installed versions, the requirement and the resolver. No ``from __future__ import
annotations``: Strawberry must evaluate the annotations of the function-local classes eagerly.
"""

# mypy: ignore-errors
# (the frameworks are not dependencies of this repo, so their imports cannot be typed)

import importlib.metadata as md
import json
import sys
from functools import partial
from pathlib import Path
from typing import Any

import graphql
from graphql import default_field_resolver, get_named_type, is_object_type
from graphql.pyutils import camel_to_snake

OUT: list[str] = []
FAILED: list[str] = []


def say(line: str) -> None:
    """Print a report line and keep it for the report file.

    Args:
        line: The line to print.
    """
    print(line)
    OUT.append(line)


def qualname(resolve: Any) -> str:
    """Name a resolver.

    Args:
        resolve: A field's ``resolve`` attribute.

    Returns:
        ``None``, ``default_field_resolver`` or the callable's qualified name.
    """
    if resolve is None:
        return "None"
    if resolve is default_field_resolver:
        return "default_field_resolver"
    func = getattr(resolve, "func", resolve)  # functools.partial
    return f"partial({func.__qualname__})" if func is not resolve else func.__qualname__


def versions(package: str) -> None:
    """Report the framework and graphql-core versions of this environment.

    Args:
        package: The framework's distribution name.
    """
    say(f"{package} {md.version(package)} on graphql-core {graphql.__version__}")


def native_readable(resolve: Any) -> str:
    """Tell how the native path would read a field with this ``resolve``.

    Args:
        resolve: A field's ``resolve`` attribute.

    Returns:
        ``plain`` for None or the default resolver, ``marked <mode>`` for a valid marker,
        ``no`` for any other resolver or when the accelerator is not installed.
    """
    if resolve is None or resolve is default_field_resolver:
        return "plain"
    try:
        from graphql_core_speedups import executor as ex
    except ImportError:  # graphene cannot install the accelerator
        return "no"
    marker = ex._read_marker(resolve)
    return "no" if marker is None else f"marked {marker[0]}"


def resolve_line(label: str, schema: Any, type_name: str, field: str) -> None:
    """Report the ``resolve`` of one plain attribute field.

    Args:
        label: Text naming the field kind.
        schema: A ``GraphQLSchema``.
        type_name: The object type.
        field: The field name.
    """
    resolve = schema.type_map[type_name].fields[field].resolve
    how = native_readable(resolve)
    say(
        f"{label}: {type_name}.{field}.resolve = {qualname(resolve)} "
        f"(native-eligible: {how != 'no'}; read: {how})"
    )


def probe(run: Any, executor_class: Any) -> None:
    """Run one query without and with FastExecutor and report eligibility, spy counts, parity.

    Args:
        run: Callable taking an executor class (or None) and returning a comparable result.
        executor_class: The class to plug in through the framework's supported hook.
    """
    from graphql.execution.incremental.incremental_executor import IncrementalExecutor
    from graphql_core_speedups import executor as ex

    calls = {"n": 0}
    built: list[tuple[Any, type]] = []
    execute_field, init = IncrementalExecutor.execute_field, ex.FastExecutor.__init__

    def spy(self: Any, *args: Any, **kwargs: Any) -> Any:
        """Count one ``execute_field`` call.

        Args:
            self: The executor.
            *args: Passed through.
            **kwargs: Passed through.

        Returns:
            graphql-core's result.
        """
        calls["n"] += 1
        return execute_field(self, *args, **kwargs)

    def capture(self: Any, *args: Any, **kwargs: Any) -> None:
        """Record each executor built, with the class it was asked for.

        Args:
            self: The executor.
            *args: Passed through.
            **kwargs: Passed through.
        """
        cls = type(self)
        init(self, *args, **kwargs)
        built.append((self, cls))

    IncrementalExecutor.execute_field, ex.FastExecutor.__init__ = spy, capture
    try:
        plain = run(None)
        n_plain, calls["n"] = calls["n"], 0
        fast = run(executor_class)
        n_fast = calls["n"]
    finally:
        IncrementalExecutor.execute_field, ex.FastExecutor.__init__ = execute_field, init
    say(f"executors built with {executor_class.__name__}: {len(built)}")
    if built:
        e, cls = built[0]
        mm = e.middleware_manager
        mw = "None" if mm is None else f"{len(mm.middlewares)} middleware(s)"
        aw = ex._awaitable_mode(e.is_awaitable)
        if aw is None:
            aw_kind = "the sync sentinel"
        elif aw is True:
            aw_kind = "graphql-core's is_awaitable"
        elif aw is ex._UNSUPPORTED:
            aw_kind = f"an unmarked hook ({getattr(e.is_awaitable, '__qualname__', '?')})"
        else:
            aw_kind = "a marked hook"
        checks = {
            "is_awaitable is supported": aw is not ex._UNSUPPORTED,
            "no middleware": mm is None or not mm.middlewares,
            "field_resolver is default": e.field_resolver is default_field_resolver,
            "abort_signal is None": e.abort_signal is None,
            "document static": ex._document_is_static(e.operation, e.fragment_definitions),
            "class keeps skipped methods": not ex._overrides_skipped(cls),
        }
        say(f"  is_awaitable is {aw_kind}; supported: {checks['is_awaitable is supported']}")
        say(f"  middleware manager: {mw}")
        for key in list(checks)[2:]:
            say(f"  {key}: {checks[key]}")
        say(f"  _fast: {e._fast}; class after init: {type(e).__name__}")
    say(
        f"execute_field calls: {n_plain} without, {n_fast} with FastExecutor; "
        f"identical results: {plain == fast}"
    )
    if not built:
        verdict = "no - FastExecutor was never built"
    elif not built[0][0]._fast:
        verdict = "no - failed check: " + ", ".join(k for k, ok in checks.items() if not ok)
    elif n_fast >= n_plain:
        verdict = (
            "no - eligible, but no field took the native path "
            "(no object has a field with resolve None or a marked resolver)"
        )
    else:
        verdict = "yes"
    say(f"native path: {verdict}")


def graphene_report() -> None:
    """Report graphene's versions, requirement and plain-field resolver (it cannot run 3.3)."""
    import graphene

    class Person(graphene.ObjectType):
        """A plain object type."""

        name = graphene.String()

    class Query(graphene.ObjectType):
        """The query root."""

        person = graphene.Field(Person)

    versions("graphene")
    say(f"graphene requires: {[r for r in md.requires('graphene') if 'graphql-core' in r]}")
    resolve_line("plain field", graphene.Schema(query=Query).graphql_schema, "Person", "name")
    say("native path: no - graphene pins graphql-core<3.3, which has no FastExecutor hook")


def strawberry_report() -> None:
    """Report Strawberry's plain-field resolver and run a query through ``execute_sync``."""
    import strawberry
    from graphql_core_speedups import FastExecutor
    from strawberry.schema.schema import StrawberryGraphQLCoreExecutionContext

    @strawberry.type
    class Person:
        """A plain object type."""

        name: str
        age: int

    @strawberry.type
    class Query:
        """The query root, with one custom resolver."""

        @strawberry.field
        def people(self) -> list[Person]:
            """Return three people.

            Returns:
                The people.
            """
            return [Person(name=f"p{i}", age=i) for i in range(3)]

    class Fast(FastExecutor, StrawberryGraphQLCoreExecutionContext):
        """Strawberry's execution context on top of FastExecutor."""

    versions("strawberry-graphql")
    resolve_line("plain field", strawberry.Schema(query=Query)._schema, "Person", "name")

    def run(cls: Any) -> Any:
        """Execute the query through ``Schema.execute_sync``.

        Args:
            cls: The execution context class, or None for Strawberry's default.

        Returns:
            The data and the error messages.
        """
        kwargs = {} if cls is None else {"execution_context_class": cls}
        result = strawberry.Schema(query=Query, **kwargs).execute_sync("{ people { name age } }")
        return result.data, [str(e) for e in result.errors or []]

    say(
        "entry point: Schema.execute_sync(execution_context_class=...), "
        "query { people { name age } }"
    )
    probe(run, Fast)
    strawberry_overhead(Fast, StrawberryGraphQLCoreExecutionContext)


def strawberry_overhead(fast_class: Any, plain_class: Any) -> None:
    """Gate the cost of ``Fast`` over Strawberry's own execution context on a larger response.

    Both schemas are built once, outside the timed calls. The target is the one of
    ``bench/compare.py``'s fallback criterion: at most 5 % slower, speed-up at least 0.95x.

    Args:
        fast_class: The ``FastExecutor`` subclass under test.
        plain_class: Strawberry's own execution context class.
    """
    import strawberry

    sys.path.append(str(Path(__file__).resolve().parents[1]))
    from bench._harness import measure_interleaved

    @strawberry.type
    class Friend:
        """A person without friends of their own (local classes cannot self-reference)."""

        name: str
        age: int

    @strawberry.type
    class Human:
        """A person with three friends."""

        name: str
        age: int
        friends: list[Friend]

    @strawberry.type
    class GateQuery:
        """The query root, returning 1,000 people."""

        @strawberry.field
        def people(self) -> list[Human]:
            """Return 1,000 people with three friends each.

            Returns:
                The people.
            """
            return [
                Human(
                    name=f"p{i}",
                    age=i,
                    friends=[Friend(name=f"f{j}", age=j) for j in range(3)],
                )
                for i in range(1000)
            ]

    query = "{ people { name age friends { name age } } }"
    schemas = {
        "plain": strawberry.Schema(query=GateQuery, execution_context_class=plain_class),
        "fast": strawberry.Schema(query=GateQuery, execution_context_class=fast_class),
    }
    results = {name: schema.execute_sync(query) for name, schema in schemas.items()}
    assert results["fast"].data == results["plain"].data
    assert results["fast"].errors == results["plain"].errors
    m = measure_interleaved({name: partial(s.execute_sync, query) for name, s in schemas.items()})
    for name, meas in m.items():
        say(f"gate {name}: median {meas.median_s * 1e3:.3f} ms, IQR {meas.iqr_pct:.1f} %")
    speedup = m["plain"].median_s / m["fast"].median_s
    ok = speedup >= 0.95
    say(
        f"gate: 1,000 people x 3 friends, own executor / Fast = {speedup:.2f}x "
        f"(target >= 0.95x): {'PASS' if ok else 'FAIL'}"
    )
    if not ok:
        FAILED.append("strawberry")


def ariadne_report() -> None:
    """Report Ariadne's plain-field resolver and run a query through ``graphql_sync``."""
    from ariadne import QueryType, graphql_sync, make_executable_schema
    from graphql_core_speedups import FastExecutor

    query = QueryType()

    @query.field("people")
    def people(*_: Any) -> list[dict[str, Any]]:
        """Return three people.

        Args:
            *_: The root value and info.

        Returns:
            The people.
        """
        return [{"name": f"p{i}", "age": i} for i in range(3)]

    schema = make_executable_schema(
        "type Query { people: [Person!]! } type Person { name: String! age: Int! }", query
    )
    versions("ariadne")
    resolve_line("plain field", schema, "Person", "name")

    def run(cls: Any) -> Any:
        """Execute the query through ``graphql_sync``.

        Args:
            cls: The execution context class, or None for graphql-core's default.

        Returns:
            Ariadne's ``(ok, payload)`` tuple.
        """
        return graphql_sync(
            schema, {"query": "{ people { name age } }"}, execution_context_class=cls
        )

    say("entry point: graphql_sync(execution_context_class=...), query { people { name age } }")
    probe(run, FastExecutor)


def django_graphex_report() -> None:
    """Report django-graphex's resolvers per model field kind and run a query through its view."""
    import datetime
    import types

    import django
    from django.apps import AppConfig
    from django.conf import settings

    # An installed app without files: related names only resolve for installed apps.
    app = types.ModuleType("probeapp")
    app.ProbeConfig = type("ProbeConfig", (AppConfig,), {"name": "probeapp", "path": "."})
    sys.modules["probeapp"] = app

    settings.configure(
        SECRET_KEY="x",
        USE_TZ=True,
        INSTALLED_APPS=["django.contrib.contenttypes", "django_graphex", "probeapp.ProbeConfig"],
        DATABASES={"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}},
        DEFAULT_AUTO_FIELD="django.db.models.AutoField",
    )
    django.setup()
    from django.db import connection, models
    from django.test import RequestFactory
    from django_graphex.core import ObjectType
    from django_graphex.fields import DjangoListObjectField
    from django_graphex.schema import DjangoGraphQLSchema
    from django_graphex.types import DjangoListObjectType, DjangoObjectType
    from django_graphex.views import GraphQLView
    from graphql_core_speedups import FastExecutor

    class Author(models.Model):
        """A book's author."""

        name = models.CharField(max_length=50)

        class Meta:
            """Bind to the in-script app."""

            app_label = "probeapp"

    class Tag(models.Model):
        """A book's tag."""

        label = models.CharField(max_length=20)

        class Meta:
            """Bind to the in-script app."""

            app_label = "probeapp"

    class Book(models.Model):
        """A book with one field of each common kind."""

        title = models.CharField(max_length=50)
        body = models.TextField()
        pages = models.IntegerField()
        in_print = models.BooleanField(default=True)
        rating = models.FloatField()
        price = models.DecimalField(max_digits=6, decimal_places=2)
        pub_date = models.DateField()
        created = models.DateTimeField()
        kind = models.CharField(max_length=1, choices=[("a", "A"), ("b", "B")])
        meta = models.JSONField(default=dict)
        author = models.ForeignKey(Author, on_delete=models.CASCADE, related_name="books")
        tags = models.ManyToManyField(Tag, related_name="books")

        class Meta:
            """Bind to the in-script app."""

            app_label = "probeapp"

    with connection.schema_editor() as editor:
        for model in (Author, Tag, Book):
            editor.create_model(model)
    author = Author.objects.create(name="a")
    book = Book.objects.create(
        title="T", body="B", pages=3, rating=1.5, price="2.50", pub_date=datetime.date(2020, 1, 1),
        created=datetime.datetime(2020, 1, 1, tzinfo=datetime.UTC),
        kind="a", meta={"x": 1},
        author=author,
    )  # fmt: skip
    book.tags.add(Tag.objects.create(label="t"))

    class AuthorType(DjangoObjectType):
        """The author type."""

        class Meta:
            """Model binding."""

            model = Author

    class TagType(DjangoObjectType):
        """The tag type."""

        class Meta:
            """Model binding."""

            model = Tag

    class BookType(DjangoObjectType):
        """The book type."""

        class Meta:
            """Model binding."""

            model = Book

    class BookList(DjangoListObjectType):
        """The book list type."""

        class Meta:
            """Model binding."""

            model = Book

    class Query(ObjectType):
        """The query root."""

        books = DjangoListObjectField(BookList)

    schema = DjangoGraphQLSchema(query=Query)
    gschema = schema.graphql_schema
    versions("django-graphex")
    book_type = get_named_type(
        gschema.type_map[get_named_type(gschema.query_type.fields["books"].type).name]
        .fields["results"]
        .type
    )
    assert is_object_type(book_type)
    for name, field in book_type.fields.items():
        model_field = Book._meta.get_field(camel_to_snake(name))
        say(
            f"{model_field.get_internal_type()}: {book_type.name}.{name}: {field.type}, "
            f"resolve = {qualname(field.resolve)} (native-eligible: {field.resolve is None})"
        )

    query = (
        "{ books { totalCount results { id title body pages inPrint rating price pubDate "
        "created kind "
        "meta author { id name } tags { results { id label } } } } }"
    )

    def run(cls: Any) -> Any:
        """POST the query to the real ``GraphQLView``.

        Args:
            cls: The executor class, or None for the view's default.

        Returns:
            The decoded JSON response.
        """
        view = GraphQLView.as_view(
            schema=schema, graphiql=False, **({} if cls is None else {"executor_class": cls})
        )
        request = RequestFactory().post(
            "/graphql", json.dumps({"query": query}), content_type="application/json"
        )
        return json.loads(view(request).content)

    say(
        "entry point: GraphQLView.as_view(executor_class=...), POST via RequestFactory, "
        "books query over all kinds"
    )
    probe(run, FastExecutor)


REPORTS = {
    "graphene": graphene_report,
    "strawberry": strawberry_report,
    "ariadne": ariadne_report,
    "django-graphex": django_graphex_report,
}


def main() -> None:
    """Run the report named on the command line and write it to the results directory."""
    name = sys.argv[1]
    REPORTS[name]()
    out = Path(__file__).parent / "results" / "v0.2" / "frameworks"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{name}.txt").write_text("\n".join(OUT) + "\n")
    if FAILED:
        sys.exit(1)


if __name__ == "__main__":
    main()
