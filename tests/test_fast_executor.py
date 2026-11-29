"""FastExecutor must produce exactly the same result as graphql-core's own executor."""

from __future__ import annotations

import asyncio
import inspect
import subprocess
import sys
from collections.abc import Callable, Iterator, Mapping
from decimal import Decimal
from enum import Enum
from typing import Any

import graphql
import pytest
from graphql import (
    DocumentNode,
    ExecutionResult,
    GraphQLResolveInfo,
    GraphQLSchema,
    build_schema,
    parse,
)
from graphql.execution.incremental.incremental_executor import IncrementalExecutor
from graphql_core_speedups import FastExecutor

from bench import large_response, small_query

SDL = """
enum Color { RED GREEN }
type Node {
  id: ID f: Float i: Int s: String b: Boolean color: Color nn: String!
  node: Node nodes: [Node] nnnodes: [Node!]! ints: [Int!]
}
schema { query: Node }
"""


class Shade(Enum):
    """Python enum whose members back the GraphQL ``Color`` values."""

    RED = 1
    GREEN = 2


class Obj:
    """Attribute-style source; keyword arguments become attributes."""

    def __init__(self, **kwargs: object) -> None:
        """Set every keyword argument as an attribute.

        Args:
            **kwargs: The attribute names and values.
        """
        self.__dict__.update(kwargs)


class Boom(Obj):
    """Source whose ``s`` property raises and whose ``i`` is a method."""

    @property
    def s(self) -> str:
        """Raise like a broken property.

        Raises:
            ValueError: Always.
        """
        raise ValueError("bad property")

    def i(self, info: GraphQLResolveInfo[Any]) -> int:
        """Return a value computed from the resolve info.

        Args:
            info: The resolve info.

        Returns:
            The length of the field name.
        """
        return len(info.field_name)


class Gen(Obj):
    """Source whose ``nodes`` is a fresh generator on every access."""

    @property
    def nodes(self) -> Iterator[dict[str, object]]:
        """Return a new generator of two items."""
        return ({"s": f"g{n}"} for n in range(2))


class Frozen(Mapping[str, Any]):
    """A read-only mapping that is not a dict."""

    def __init__(self, **data: object) -> None:
        """Store the data.

        Args:
            **data: The mapping content.
        """
        self._data = data

    def __getitem__(self, key: str) -> Any:
        """Return the item for ``key``."""
        return self._data[key]

    def __iter__(self) -> Iterator[str]:
        """Iterate over the keys."""
        return iter(self._data)

    def __len__(self) -> int:
        """Return the number of items."""
        return len(self._data)


def make_schema(sdl: str = SDL, *, shades: bool = False) -> GraphQLSchema:
    """Build a fresh schema so tests can mutate it.

    Args:
        sdl: The schema definition.
        shades: Whether the ``Color`` enum values are ``Shade`` members.

    Returns:
        The schema.
    """
    schema = build_schema(sdl)
    if shades:
        color = schema.get_type("Color")
        for member in Shade:
            color.values[member.name].value = member  # type: ignore[union-attr]
    return schema


def run(
    schema: GraphQLSchema,
    query: str | DocumentNode,
    root: object,
    variables: dict[str, Any] | None = None,
    **kwargs: Any,
) -> ExecutionResult:
    """Execute with graphql-core and with FastExecutor and require identical results.

    Args:
        schema: The schema.
        query: The query text or parsed document.
        root: The root value.
        variables: Variable values.
        **kwargs: Extra arguments for ``execute_sync``.

    Returns:
        The FastExecutor result.
    """
    document = parse(query) if isinstance(query, str) else query
    args = (schema, document, root)
    plain = graphql.execute_sync(*args, variable_values=variables, **kwargs)
    fast = graphql.execute_sync(
        *args, variable_values=variables, executor_class=FastExecutor, **kwargs
    )
    assert fast.formatted == plain.formatted
    return fast


def count_fallbacks(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Count the calls that reach graphql-core's own ``complete_value``.

    Args:
        monkeypatch: The pytest monkeypatch fixture.

    Returns:
        A one-element list holding the running count.
    """
    calls = [0]
    original = IncrementalExecutor.complete_value

    def spy(self: IncrementalExecutor, *args: Any) -> Any:
        """Count and delegate."""
        calls[0] += 1
        return original(self, *args)

    monkeypatch.setattr(IncrementalExecutor, "complete_value", spy)
    return calls


@pytest.mark.parametrize(
    "case", [large_response.build(n=50), small_query.build()], ids=lambda c: c.name
)
def test_benchmark_cases_match_and_run_natively(case: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """The benchmark queries are identical and never reach graphql-core's complete_value."""
    plain = graphql.execute_sync(case.schema, case.document, case.root_value)
    calls = count_fallbacks(monkeypatch)
    fast = graphql.execute_sync(
        case.schema, case.document, case.root_value, executor_class=FastExecutor
    )
    case.check(fast)
    assert fast.formatted == plain.formatted
    assert calls == [0]


def test_ineligible_document_does_reach_graphql_core(monkeypatch: pytest.MonkeyPatch) -> None:
    """The spy is meaningful: a directive disables plans and fallbacks are counted."""
    calls = count_fallbacks(monkeypatch)
    run(make_schema(), "{ node @include(if: true) { s } }", {"node": {"s": "x"}})
    assert calls[0] > 0


def test_nullable_none_is_null_without_error() -> None:
    """A nullable field holding None completes to null."""
    result = run(make_schema(), "{ s node { s i } }", {"s": None, "node": None})
    assert result.errors is None
    assert result.data == {"s": None, "node": None}


def test_none_in_non_null_leaf_propagates_like_graphql_core() -> None:
    """A null in a non-null leaf deep in a list item nulls the nearest nullable parent."""
    root = {"nnnodes": [{"nn": "a"}, {"nn": None}], "nodes": [{"nn": "a"}, {"nn": None}]}
    run(make_schema(), "{ nnnodes { nn } }", root)
    result = run(make_schema(), "{ nodes { nn } }", root)
    assert result.data == {"nodes": [{"nn": "a"}, None]}


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("i", "abc"),
        ("i", 1.5),
        ("i", 2**40),
        ("f", float("nan")),
        ("s", []),
        ("b", "x"),
    ],
)
def test_wrong_leaf_values_give_identical_errors(field: str, value: object) -> None:
    """Invalid leaf values produce the same errors, locations and paths."""
    result = run(make_schema(), f"{{ node {{ {field} }} }}", {"node": {field: value}})
    assert result.errors


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("i", True),
        ("i", 1.0),
        ("i", "3"),
        ("i", Decimal(2)),
        ("id", 7),
        ("id", 7.0),
        ("f", 3),
        ("f", True),
        ("s", 12),
        ("b", 1),
    ],
)
def test_leaf_coercions_match(field: str, value: object) -> None:
    """Values that graphql-core coerces give identical data."""
    result = run(make_schema(), f"{{ {field} }}", {field: value})
    assert result.errors is None


@pytest.mark.parametrize("shades", [False, True])
@pytest.mark.parametrize("value", ["RED", Shade.RED, Shade.GREEN, 2, "NOPE"])
def test_enum_values_match(shades: bool, value: object) -> None:
    """Enums valued by names or by Python Enum members match, including bad values."""
    run(make_schema(shades=shades), "{ color }", {"color": value})


def test_dict_source() -> None:
    """Dict sources, including missing keys, match."""
    run(make_schema(), "{ s node { s i } }", {"s": "a", "node": {"s": "b"}})


def test_custom_mapping_source() -> None:
    """A Mapping that is not a dict is read through the Mapping protocol."""
    run(make_schema(), "{ node { s i } }", {"node": Frozen(s="m", i=4)})


def test_callable_attribute_is_called_with_info() -> None:
    """A method attribute is called with the resolve info."""
    result = run(make_schema(), "{ node { i } }", {"node": Boom()})
    assert result.data == {"node": {"i": 1}}


def test_property_raising_value_error() -> None:
    """An exception raised while reading an attribute becomes the same field error."""
    result = run(make_schema(), "{ node { s i } }", {"node": Boom()})
    assert result.errors


def test_missing_attribute_is_none() -> None:
    """An attribute that does not exist reads as None."""
    result = run(make_schema(), "{ node { s } }", {"node": Obj()})
    assert result.data == {"node": {"s": None}}


def test_exception_instance_as_value() -> None:
    """An Exception returned as a value is raised as a located error."""
    result = run(make_schema(), "{ node { s i } }", {"node": {"s": ValueError("boom"), "i": 1}})
    assert result.errors


def test_tuple_generator_and_str_lists() -> None:
    """Tuples and generators are lists; a str is whatever graphql-core says it is."""
    run(make_schema(), "{ nodes { s } }", {"nodes": ({"s": "a"}, {"s": "b"})})
    run(make_schema(), "{ nodes { s } }", Gen())
    run(make_schema(), "{ nodes { s } }", {"nodes": "abc"})
    run(make_schema(), "{ ints }", {"ints": [1, None]})


QUERIES = [
    "{ a: node { id s } b: node { i } }",
    "{ __typename node { __typename s } nodes { __typename } }",
    "{ node { ... on Node { s } i } }",
    "{ ...F node { s } } fragment F on Node { node { i } nodes { s } }",
    "{ node { s } ...F } fragment F on Node { node { i } }",
    "{ node { s } node { i s } node { node { s } } }",
]
TREE = {
    "node": {"s": "s", "i": 1, "node": {"s": "inner", "i": 2}, "nodes": [{"s": "x"}]},
    "nodes": [{"s": "n1"}, None, {"s": "n2"}],
}


@pytest.mark.parametrize("query", QUERIES)
def test_selection_shapes(query: str) -> None:
    """Aliases, __typename, inline and named fragments and merged fields match."""
    result = run(make_schema(), query, TREE)
    assert result.errors is None


@pytest.mark.parametrize("flag", [True, False])
def test_include_directive_falls_back(flag: bool) -> None:
    """A document with @include is not planned and matches for both values."""
    query = "query($v: Boolean!) { node { s @include(if: $v) i } }"
    run(make_schema(), query, TREE, {"v": flag})


def test_custom_resolver_in_subtree() -> None:
    """A field with its own resolver falls back and still matches."""
    schema = make_schema()
    schema.get_type("Node").fields["s"].resolve = lambda src, info: "custom"  # type: ignore[union-attr]
    result = run(schema, "{ node { s i } }", TREE)
    assert result.data == {"node": {"s": "custom", "i": 1}}


def test_field_resolver_argument() -> None:
    """A custom default field resolver disables the native path."""

    def resolver(source: Any, info: GraphQLResolveInfo[Any], **args: Any) -> Any:
        """Upper-case every field name."""
        return info.field_name.upper()

    run(make_schema(), "{ node { s } }", TREE, field_resolver=resolver)


def test_middleware() -> None:
    """Middleware wraps resolvers and disables the native path."""
    seen: list[str] = []

    def middleware(
        next_: Callable[..., Any], source: Any, info: GraphQLResolveInfo[Any], **a: Any
    ) -> Any:
        """Record the field and continue."""
        seen.append(info.field_name)
        return next_(source, info, **a)

    run(make_schema(), "{ node { s } }", TREE, middleware=[middleware])
    assert seen


def test_async_execution_matches() -> None:
    """execute() with an async resolver matches the stock executor."""
    schema = make_schema()

    async def resolve_node(source: Any, info: GraphQLResolveInfo[Any]) -> dict[str, object]:
        """Resolve the node asynchronously."""
        return {"s": "async", "i": 5}

    schema.get_type("Node").fields["node"].resolve = resolve_node  # type: ignore[union-attr]
    document = parse("{ node { s i } s }")

    async def go(**kwargs: Any) -> ExecutionResult:
        """Run graphql.execute and await the result if needed."""
        result = graphql.execute(schema, document, {"s": "root"}, **kwargs)
        return await result if inspect.isawaitable(result) else result

    plain = asyncio.run(go())
    fast = asyncio.run(go(executor_class=FastExecutor))
    assert fast.formatted == plain.formatted
    assert fast.data == {"node": {"s": "async", "i": 5}, "s": "root"}


def test_plan_cache_across_runs_and_documents() -> None:
    """The same document three times, and two equal-shaped documents, all match."""
    schema = make_schema()
    document = parse("{ node { s i } nodes { s } }")
    for _ in range(3):
        run(schema, document, TREE)
    run(schema, "{ node { s i } nodes { s } }", TREE)
    run(schema, "{ node { s i } nodes { s } }", TREE)


def test_document_against_two_schemas_does_not_reuse_plan() -> None:
    """One parsed document executed against schemas that type ``s`` differently."""
    document = parse("{ node { s } }")
    root = {"node": {"s": "abc"}}
    as_string = run(make_schema(), document, root)
    as_int = run(make_schema(SDL.replace("s: String", "s: Int")), document, root)
    assert as_string.data == {"node": {"s": "abc"}}
    assert as_int.errors


def test_missing_extension_falls_back_with_warning() -> None:
    """Without the compiled module a RuntimeWarning is raised and execution still works."""
    code = (
        "import sys, warnings\n"
        "sys.modules['graphql_core_speedups._native'] = None\n"
        "with warnings.catch_warnings(record=True) as w:\n"
        "    warnings.simplefilter('always')\n"
        "    import graphql_core_speedups as g\n"
        "assert any(issubclass(x.category, RuntimeWarning) for x in w), w\n"
        "from graphql import build_schema, execute_sync, parse\n"
        "r = execute_sync(build_schema('type Query { a: String }'), parse('{ a }'),"
        " {'a': 'x'}, executor_class=g.FastExecutor)\n"
        "assert r.data == {'a': 'x'}, r\n"
    )
    subprocess.run([sys.executable, "-c", code], check=True)


def test_explicit_default_field_resolver_runs_natively(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fields whose ``resolve`` is graphql-core's own default resolver stay native.

    django-graphex compiles plain fields with ``resolve=default_field_resolver`` (its
    ``_resolver_for``), which graphql-core treats exactly like ``resolve=None``.
    """
    from graphql.execution.executor import default_field_resolver

    case = small_query.build()
    schema = build_schema(graphql.print_schema(case.schema))
    for type_ in schema.type_map.values():
        if graphql.is_object_type(type_) and not type_.name.startswith("__"):
            for field in type_.fields.values():
                field.resolve = default_field_resolver
    plain = graphql.execute_sync(schema, case.document, case.root_value)
    calls = count_fallbacks(monkeypatch)
    fast = graphql.execute_sync(schema, case.document, case.root_value, executor_class=FastExecutor)
    case.check(fast)
    assert fast.formatted == plain.formatted
    assert calls == [0]
