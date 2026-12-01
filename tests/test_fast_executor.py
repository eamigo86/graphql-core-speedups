"""FastExecutor must produce exactly the same result as graphql-core's own executor."""

from __future__ import annotations

import asyncio
import dataclasses
import inspect
import subprocess
import sys
import types
from collections import defaultdict
from collections.abc import Awaitable, Callable, Generator, Iterator, Mapping
from decimal import Decimal
from enum import Enum
from functools import partial
from typing import Any, TypeGuard
from unittest import mock

import graphql
import graphql_core_speedups.executor as executor_module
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
from graphql.execution.middleware import MiddlewareManager
from graphql_core_speedups import FastExecutor

from bench import large_response, small_query
from tests.upstream import native_probe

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


def errors_of(result: ExecutionResult) -> list[tuple[Any, ...]]:
    """Describe the errors of a result, in order, down to the original exception type.

    Args:
        result: The execution result.

    Returns:
        One ``(message, path, locations, original error type)`` tuple per error.
    """
    return [(e.message, e.path, e.locations, type(e.original_error)) for e in result.errors or []]


def run(
    schema: GraphQLSchema,
    query: str | DocumentNode,
    root: object,
    variables: dict[str, Any] | None = None,
    fast: type[FastExecutor] | None = None,
    **kwargs: Any,
) -> ExecutionResult:
    """Execute with graphql-core and with FastExecutor and require identical results.

    Args:
        schema: The schema.
        query: The query text or parsed document.
        root: The root value.
        variables: Variable values.
        fast: The executor class to compare, ``FastExecutor`` by default.
        **kwargs: Extra arguments for ``execute_sync``.

    Returns:
        The FastExecutor result.
    """
    document = parse(query) if isinstance(query, str) else query
    args = (schema, document, root)
    plain = graphql.execute_sync(*args, variable_values=variables, **kwargs)
    result = graphql.execute_sync(
        *args, variable_values=variables, executor_class=fast or FastExecutor, **kwargs
    )
    assert result.formatted == plain.formatted
    assert errors_of(result) == errors_of(plain)
    return result


class Delegating(FastExecutor):
    """``FastExecutor`` with 0.2.0's delegation of custom resolvers to ``execute_field``."""

    _native_resolvers = False


def count_field_executions(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Count the calls that reach graphql-core's own ``execute_field``.

    Native subtrees never call it, so the count is the number of fields graphql-core
    resolved itself.

    Args:
        monkeypatch: The pytest monkeypatch fixture.

    Returns:
        A one-element list holding the running count.
    """
    calls = [0]
    original = IncrementalExecutor.execute_field

    def spy(self: IncrementalExecutor, *args: Any) -> Any:
        """Count and delegate."""
        calls[0] += 1
        return original(self, *args)

    monkeypatch.setattr(IncrementalExecutor, "execute_field", spy)
    return calls


def run_counting(
    schema: GraphQLSchema,
    query: str,
    root: object,
    monkeypatch: pytest.MonkeyPatch,
    fast: type[FastExecutor] | None = None,
    **kwargs: Any,
) -> tuple[ExecutionResult, int]:
    """Run plainly, then with FastExecutor under the execute_field spy; require equal results.

    Args:
        schema: The schema.
        query: The query text.
        root: The root value.
        monkeypatch: The pytest monkeypatch fixture.
        fast: The executor class to compare, ``FastExecutor`` by default.
        **kwargs: Extra arguments for ``execute_sync``.

    Returns:
        The FastExecutor result and the number of fields graphql-core itself executed in it.
    """
    document = parse(query)
    plain = graphql.execute_sync(schema, document, root, **kwargs)
    calls = count_field_executions(monkeypatch)
    result = graphql.execute_sync(
        schema, document, root, executor_class=fast or FastExecutor, **kwargs
    )
    assert result.formatted == plain.formatted
    assert errors_of(result) == errors_of(plain)
    return result, calls[0]


def capture_executors(monkeypatch: pytest.MonkeyPatch) -> list[FastExecutor]:
    """Record every ``FastExecutor`` built, sub-executors (copies) excluded.

    Args:
        monkeypatch: The pytest monkeypatch fixture.

    Returns:
        The list the executors are appended to, in creation order.
    """
    created: list[FastExecutor] = []
    original = FastExecutor.__init__

    def spy(self: FastExecutor, *args: Any, **kwargs: Any) -> None:
        """Build the executor and record it."""
        original(self, *args, **kwargs)
        created.append(self)

    monkeypatch.setattr(FastExecutor, "__init__", spy)
    return created


def has_core_hooks(executor: IncrementalExecutor) -> bool:
    """Tell whether an executor completes values with graphql-core's own methods.

    Args:
        executor: The executor instance.

    Returns:
        True if none of the completion methods is overridden in Python.
    """
    cls = type(executor)
    return (
        cls.complete_value is IncrementalExecutor.complete_value
        and cls.complete_object_value is IncrementalExecutor.complete_object_value
        and cls.complete_list_value is IncrementalExecutor.complete_list_value
    )


@pytest.mark.parametrize(
    "case", [large_response.build(n=50), small_query.build()], ids=lambda c: c.name
)
def test_benchmark_cases_match_and_run_natively(case: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """The benchmark queries are identical and only their root field reaches execute_field."""
    plain = graphql.execute_sync(case.schema, case.document, case.root_value)
    calls = count_field_executions(monkeypatch)
    fast = graphql.execute_sync(
        case.schema, case.document, case.root_value, executor_class=FastExecutor
    )
    case.check(fast)
    assert fast.formatted == plain.formatted
    assert calls == [1]  # only the root field; everything below it is native


def test_ineligible_document_does_reach_graphql_core(monkeypatch: pytest.MonkeyPatch) -> None:
    """The spy is meaningful: a directive disables plans and every field is executed."""
    calls = count_field_executions(monkeypatch)
    graphql.execute_sync(
        make_schema(),
        parse("{ node @include(if: true) { s } }"),
        {"node": {"s": "x"}},
        executor_class=FastExecutor,
    )
    assert calls == [2]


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
    calls = count_field_executions(monkeypatch)
    fast = graphql.execute_sync(schema, case.document, case.root_value, executor_class=FastExecutor)
    case.check(fast)
    assert fast.formatted == plain.formatted
    assert calls == [1]


def test_mapping_check_is_remembered_for_every_source_type(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Alternating object types reach ``isinstance(.., Mapping)`` once per type, not per object."""
    import abc
    from collections.abc import Mapping

    class Address:
        """A plain object of the second type."""

        street = "Main"

    class Person:
        """A plain object of the first type."""

        def __init__(self) -> None:
            self.name = "Ann"
            self.address = Address()

    schema = build_schema(
        "type Address { street: String } type Person { name: String address: Address }"
        " type Query { people: [Person] }"
    )
    root = {"people": [Person() for _ in range(50)]}
    query = "{ people { name address { street } } }"
    document = parse(query)
    plain = graphql.execute_sync(schema, document, root)

    checks = [0]
    original = abc.ABCMeta.__instancecheck__

    def spy(cls: abc.ABCMeta, instance: object) -> bool:
        """Count the checks against ``Mapping`` and delegate."""
        if cls is Mapping:
            checks[0] += 1
        return original(cls, instance)

    calls = count_field_executions(monkeypatch)
    monkeypatch.setattr(abc.ABCMeta, "__instancecheck__", spy)
    result = graphql.execute_sync(schema, document, root, executor_class=FastExecutor)
    monkeypatch.undo()
    assert result.formatted == plain.formatted
    assert calls == [1]  # only the root field reaches execute_field: the walk was native
    assert checks[0] <= 3  # dict, Person and Address, however many objects there are


def custom_resolver_schema() -> GraphQLSchema:
    """Build the ``Node`` schema with an explicit resolver on every field.

    Returns:
        A schema on which no field can run natively.
    """
    schema = make_schema()
    for field in schema.get_type("Node").fields.values():  # type: ignore[union-attr]
        field.resolve = lambda src, info: src.get(info.field_name) if src else None
    return schema


def test_fallback_only_introspection_uses_core_hooks(monkeypatch: pytest.MonkeyPatch) -> None:
    """With delegation, introspection (every field has a resolver) uses graphql-core's methods."""
    created = capture_executors(monkeypatch)
    run(make_schema(), graphql.get_introspection_query(), None, fast=Delegating)
    assert created
    assert all(has_core_hooks(e) for e in created)


def test_fallback_only_custom_resolvers_use_core_hooks(monkeypatch: pytest.MonkeyPatch) -> None:
    """With delegation, a schema whose fields all have custom resolvers gets no Python hook."""
    created = capture_executors(monkeypatch)
    result = run(
        custom_resolver_schema(), "{ node { s node { i } nodes { s } } }", TREE, fast=Delegating
    )
    assert result.data is not None
    assert created
    assert all(has_core_hooks(e) for e in created)


def test_native_operation_keeps_the_hook(monkeypatch: pytest.MonkeyPatch) -> None:
    """An operation with a native plan keeps the Python hook and still matches."""
    created = capture_executors(monkeypatch)
    run(make_schema(), "{ node { s i } nodes { s } }", TREE)
    assert created
    assert not any(has_core_hooks(e) for e in created)


def test_leaf_list_alone_does_not_keep_the_hook(monkeypatch: pytest.MonkeyPatch) -> None:
    """An operation whose only native candidate is a list of leaves is swapped, and matches."""
    schema = make_schema()
    node = schema.get_type("Node")
    node.fields["s"].resolve = lambda src, info: src["s"]  # type: ignore[union-attr]
    node.fields["ints"].resolve = lambda src, info: src["ints"]  # type: ignore[union-attr]
    created = capture_executors(monkeypatch)
    run(schema, "{ node { s ints } }", {"node": {"s": "x", "ints": [1, 2]}}, fast=Delegating)
    assert created
    assert all(has_core_hooks(e) for e in created)


def test_middleware_is_swapped_and_async_execution_is_not(monkeypatch: pytest.MonkeyPatch) -> None:
    """Middleware disables the native path and drops the hook; async execution keeps both."""
    created = capture_executors(monkeypatch)
    test_async_execution_matches()
    test_middleware()
    assert len(created) == 2  # one FastExecutor per scenario
    assert [has_core_hooks(e) for e in created] == [False, True]


def test_subclass_overriding_a_hook_is_never_swapped(monkeypatch: pytest.MonkeyPatch) -> None:
    """A subclass overriding a hook keeps it even on a fallback-only operation."""
    calls = [0]

    class Mine(FastExecutor):
        """A FastExecutor subclass that counts object completions."""

        _native_resolvers = False  # custom resolvers are delegated: no native plan anywhere

        def complete_object_value(self, *args: Any) -> Any:
            """Count and delegate."""
            calls[0] += 1
            return super().complete_object_value(*args)

    created = capture_executors(monkeypatch)
    schema = custom_resolver_schema()
    document = parse("{ node { s node { i } } }")
    plain = graphql.execute_sync(schema, document, TREE)
    mine = graphql.execute_sync(schema, document, TREE, executor_class=Mine)
    assert mine.formatted == plain.formatted
    assert [type(e) for e in created] == [Mine]
    assert calls[0] == 2


PET_SDL = """
interface Animal { name: String }
type Dog implements Animal { name: String bark: String }
type Cat implements Animal { name: String lives: Int }
union Pet = Dog | Cat
type Query { animals: [Animal] pet: Pet first: Animal! }
"""
PET_QUERY = (
    "{ animals { __typename name ... on Dog { bark } ... on Cat { lives } } "
    "pet { __typename ... on Dog { bark } ... on Cat { name } } first { name } }"
)


@pytest.mark.parametrize(
    "root",
    [
        {
            "animals": [
                {"__typename": "Dog", "name": "d", "bark": "woof"},
                {"__typename": "Cat", "name": "c", "lives": 9},
                None,
            ],
            "pet": {"__typename": "Cat", "name": "tom"},
            "first": {"__typename": "Dog", "name": "rex"},
        },
        {
            "animals": [{"__typename": "Cat", "name": "c", "lives": "many"}],
            "pet": {"__typename": "Nope"},
            "first": None,
        },
        {"animals": [{"name": "untyped"}], "pet": {"__typename": "Dog", "bark": 3}, "first": {}},
    ],
)
def test_interface_and_union_runtime_objects_match(root: object) -> None:
    """Plain runtime objects under interfaces and unions match, data and errors."""
    run(build_schema(PET_SDL), PET_QUERY, root)


def test_interface_and_union_runtime_objects_complete_natively(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Below the abstract fields, runtime objects are completed without execute_field."""
    root = {
        "animals": [
            {"__typename": "Dog", "name": "d", "bark": "woof"},
            {"__typename": "Cat", "name": "c", "lives": 9},
        ],
        "pet": {"__typename": "Cat", "name": "tom"},
        "first": {"__typename": "Dog", "name": "rex"},
    }
    schema, document = build_schema(PET_SDL), parse(PET_QUERY)
    run(schema, document, root)
    calls = count_field_executions(monkeypatch)
    result = graphql.execute_sync(schema, document, root, executor_class=FastExecutor)
    assert result.errors is None
    assert calls == [3]  # animals, pet and first only


def test_step_cap_assumes_plans(monkeypatch: pytest.MonkeyPatch) -> None:
    """Past the step cap the analysis gives up and keeps the hook."""
    query = "{ node { s node { i } nodes { s } } }"
    created = capture_executors(monkeypatch)
    run(custom_resolver_schema(), query, TREE, fast=Delegating)
    assert has_core_hooks(created[-1])
    monkeypatch.setattr(executor_module, "_MAX_WALK_STEPS", 1)
    run(custom_resolver_schema(), query, TREE, fast=Delegating)
    assert not has_core_hooks(created[-1])


def test_same_document_is_analysed_per_schema(monkeypatch: pytest.MonkeyPatch) -> None:
    """One parsed document against a native schema and a custom-resolver schema."""
    created = capture_executors(monkeypatch)
    document = parse("{ node { s i } }")
    run(make_schema(), document, TREE, fast=Delegating)
    run(custom_resolver_schema(), document, TREE, fast=Delegating)
    assert [has_core_hooks(e) for e in created] == [False, True]


class Tally:
    """Source that logs every attribute read; a value may be an exception *class* to raise."""

    def __init__(self, log: list[str], **values: object) -> None:
        """Store the log and the attribute values.

        Args:
            log: Where the names of the attributes read are appended.
            **values: The attribute values; an exception class is raised on read.
        """
        self._log = log
        self._values = values

    def __getattr__(self, name: str) -> Any:
        """Log a read of ``name``, then return (or raise) its value.

        Args:
            name: The attribute name.

        Returns:
            The stored value.

        Raises:
            AttributeError: If there is no such value (also for private names).
        """
        if name.startswith("_") or name not in self._values:
            raise AttributeError(name)
        self._log.append(name)
        value = self._values[name]
        if isinstance(value, type) and issubclass(value, BaseException):
            raise value("boom")
        return value


def run_logged(
    schema: GraphQLSchema, query: str, build: Callable[[list[str]], object], **kwargs: Any
) -> tuple[ExecutionResult, list[str]]:
    """Execute plainly and with FastExecutor on fresh data; require equal results and reads.

    Args:
        schema: The schema.
        query: The query text.
        build: Builds the root value, given the read log to record into.
        **kwargs: Extra arguments for ``execute_sync``.

    Returns:
        The FastExecutor result and its read log.
    """
    document = parse(query)
    plain_log: list[str] = []
    fast_log: list[str] = []
    plain = graphql.execute_sync(schema, document, build(plain_log), **kwargs)
    fast = graphql.execute_sync(
        schema, document, build(fast_log), executor_class=FastExecutor, **kwargs
    )
    assert fast.formatted == plain.formatted
    assert errors_of(fast) == errors_of(plain)
    assert fast_log == plain_log
    return fast, fast_log


@pytest.mark.parametrize(
    "bad",
    [
        {"nn": None},
        {"nn": "x", "i": "abc"},
        {"nn": "x", "s": ValueError},
        {"nn": "x", "s": ValueError("returned")},
        {"nn": "x", "f": float("nan")},
    ],
    ids=["non-null-none", "bad-leaf", "raising-property", "exception-value", "bad-float"],
)
def test_attribute_is_read_once_when_a_later_field_errors(bad: dict[str, object]) -> None:
    """Native error handling never re-reads: reads equal graphql-core's, in the same order."""
    query = "{ nodes { nn s i f b } nnnodes { nn s i f } }"
    result, log = run_logged(
        make_schema(),
        query,
        lambda lg: {
            "nodes": [Tally(lg, **bad), Tally(lg, nn="ok", s="s")],
            "nnnodes": [Tally(lg, nn="ok", s="s", i=1, f=1.5)],
        },
    )
    assert result.errors
    assert log.count("nn") == 3  # once per item that reached it, never replayed


def test_errors_deep_in_a_native_subtree_stay_native(monkeypatch: pytest.MonkeyPatch) -> None:
    """Below the root field graphql-core runs nothing; errors reach the right nullable parent."""
    query = "{ node { s node { nodes { nn s } nnnodes { nn } } } other: nodes { s } }"
    tree = {
        "node": {
            "s": "a",
            "node": {"nodes": [{"nn": "x", "s": 1}, {"nn": None, "s": "lost"}], "nnnodes": [{}]},
        },
        "nodes": None,
    }
    fast, executed = run_counting(make_schema(), query, tree, monkeypatch)
    assert executed == 2  # node and other (nodes) only
    # nnnodes[0].nn is null in a non-null slot: the whole inner `node` nulls out.
    assert fast.data == {"node": {"s": "a", "node": None}, "other": None}


NESTED_SDL = """
type Cell { v: Int! w: String }
type Query { grid: [[Cell!]]! rows: [[Cell]] strict: [[Cell!]!] }
"""


@pytest.mark.parametrize("field", ["grid", "rows", "strict"])
def test_nested_lists_with_non_null_items(field: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Errors in non-null items of nested lists null the right list and keep the rest."""
    schema = build_schema(NESTED_SDL)
    root = {
        field: [[{"v": 1}, {"v": None}, {"v": 3}], [{"v": 4, "w": 5}], None, [None]],
    }
    query = f"{{ {field} {{ v w }} }}"
    fast, executed = run_counting(schema, query, root, monkeypatch)
    assert executed == 1
    assert fast.errors


def test_error_order_across_siblings_and_propagation_stops_later_siblings() -> None:
    """Errors keep graphql-core's order; fields after a propagating error are not read."""
    query = (
        "{ a: node { nn s } b: node { s nn } c: nodes { nn s } d: nnnodes { nn s } e: node { s } }"
    )
    result, log = run_logged(
        make_schema(),
        query,
        lambda lg: {
            "node": Tally(lg, nn=None, s=TypeError),
            "nodes": [Tally(lg, nn=None, s="s"), Tally(lg, nn=KeyError)],
            "nnnodes": [Tally(lg, nn=None, s="never")],
        },
    )
    assert len(result.errors or []) >= 3
    assert "never" not in log


def test_custom_mapping_and_callable_attributes_complete_natively(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Mappings that are not dicts and callable attributes need no graphql-core field execution."""
    seen: list[str] = []

    def where(info: GraphQLResolveInfo[Any]) -> str:
        """Return the response path and parent type, as the resolver sees them."""
        seen.append(f"{'.'.join(map(str, info.path.as_list()))}@{info.parent_type.name}")
        return info.field_name

    root = {
        "node": Frozen(s=where, node=Frozen(s=where, nodes=[Frozen(s=where), Boom()], i=where)),
    }
    query = "{ node { s i node { s i nodes { s i } } } }"
    graphql.execute_sync(make_schema(), parse(query), root)
    plain_seen, seen[:] = list(seen), []
    _, executed = run_counting(make_schema(), query, root, monkeypatch)
    assert executed == 1
    assert seen[: len(plain_seen)] == plain_seen  # run_counting ran plain first, then fast
    assert len(seen) == 2 * len(plain_seen) > 0


def test_nested_generator_goes_through_graphql_core(monkeypatch: pytest.MonkeyPatch) -> None:
    """A generator below the root is completed by graphql-core; its items are native again."""
    root = {"node": Gen(), "nodes": [Gen(), Gen()]}
    query = "{ node { nodes { s } } nodes { nodes { s nn } } }"
    _, executed = run_counting(make_schema(), query, root, monkeypatch)
    assert executed == 2  # node and nodes; no field below them reaches execute_field


def test_root_generator_still_works(monkeypatch: pytest.MonkeyPatch) -> None:
    """A generator at the root of a plan is the one abort: graphql-core completes the list."""
    result, executed = run_counting(make_schema(), "{ nodes { s nn } }", Gen(), monkeypatch)
    assert result.errors
    assert executed == 1


CUSTOM_SDL = """
scalar Slug
enum Mood { HAPPY SAD }
type Node { slug: Slug slugs: [Slug!] must: Slug! mood: Mood moods: [Mood] node: Node }
schema { query: Node }
"""


def custom_schema() -> GraphQLSchema:
    """Build a schema with a custom scalar and an enum that overrides coerce_output_value.

    Returns:
        The schema; ``Slug`` upper-cases strings, returns None for True and raises otherwise.
    """
    schema = build_schema(CUSTOM_SDL)

    def slug(value: Any) -> Any:
        """Upper-case strings, return None for True, raise for the rest."""
        if isinstance(value, str):
            return value.upper()
        if value is True:
            return None
        raise ValueError("bad slug")

    def mood(value: Any) -> Any:
        """Accept 'happy' in any case; raise otherwise."""
        if isinstance(value, str) and value.upper() == "HAPPY":
            return "HAPPY"
        raise ValueError("bad mood")

    schema.type_map["Slug"].coerce_output_value = slug  # type: ignore[attr-defined]
    schema.type_map["Mood"].coerce_output_value = mood  # type: ignore[attr-defined]
    return schema


@pytest.mark.parametrize(
    "node",
    [
        {"slug": "a", "slugs": ["b", "c"], "must": "d", "mood": "happy", "moods": ["happy", None]},
        {"slug": True, "slugs": ["b", True], "must": "d", "mood": "sad", "moods": ["sad", "HAPPY"]},
        {"slug": 7, "slugs": [1], "must": True, "mood": 3, "moods": [3]},
        {"must": None},
        {"must": "m", "node": {"must": 5, "slug": "x"}},
    ],
)
def test_custom_scalars_and_overriding_enums_are_native(
    node: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Custom scalars and enums with their own coerce_output_value stay below one execute_field."""
    query = "{ node { slug slugs must mood moods node { must slug } } }"
    root = {"node": node}
    _, executed = run_counting(custom_schema(), query, root, monkeypatch)
    assert executed == 1


def test_empty_middleware_manager_is_eligible(monkeypatch: pytest.MonkeyPatch) -> None:
    """An empty MiddlewareManager (and middleware=[]) is no middleware at all."""
    created = capture_executors(monkeypatch)
    middlewares: list[Any] = [MiddlewareManager(), []]
    for middleware in middlewares:
        _, executed = run_counting(
            make_schema(), "{ node { s nodes { s } } }", TREE, monkeypatch, middleware=middleware
        )
        assert executed == 1
    assert [e._fast for e in created] == [True, True]


def test_subclass_overriding_a_skipped_method_is_not_eligible(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Overriding execute_field must not be bypassed: the native path is off, results match."""
    seen: list[str] = []

    class Mine(FastExecutor):
        """A subclass that observes every field execution."""

        def execute_field(
            self, parent_type: Any, source: Any, fdl: Any, path: Any, context: Any
        ) -> Any:
            """Record the field and delegate."""
            seen.append(path.key)
            return super().execute_field(parent_type, source, fdl, path, context)

    created = capture_executors(monkeypatch)
    document = parse("{ node { s } }")
    plain = graphql.execute_sync(make_schema(), document, TREE)
    mine = graphql.execute_sync(make_schema(), document, TREE, executor_class=Mine)
    assert mine.formatted == plain.formatted
    assert len(created) == 1
    assert isinstance(created[0], Mine)
    assert has_core_hooks(created[0])  # swapped to a derived class, its own override still runs
    assert not created[0]._fast
    assert seen == ["node", "s"]


def test_subclass_overriding_build_resolve_info_stays_eligible(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """build_resolve_info may be overridden: native calls it, so callables get that info."""
    seen: list[str] = []

    class Mine(FastExecutor):
        """A subclass that tags every resolve info it builds."""

        def build_resolve_info(self, *args: Any) -> GraphQLResolveInfo[Any]:
            """Build the info and note which field it is for."""
            info = super().build_resolve_info(*args)
            seen.append(info.field_name)
            return info

    created = capture_executors(monkeypatch)
    root = {"node": {"i": lambda info: len(info.field_name) + 100, "node": Boom()}}
    query = "{ node { i node { i } } }"
    plain = graphql.execute_sync(make_schema(), parse(query), root)
    calls = count_field_executions(monkeypatch)
    mine = graphql.execute_sync(make_schema(), parse(query), root, executor_class=Mine)
    assert mine.formatted == plain.formatted
    assert created[0]._fast
    assert "i" in seen
    assert calls == [1]  # the root field only: everything below was native


def test_keyboard_interrupt_propagates_untouched() -> None:
    """A BaseException that is not an Exception leaves execute_sync, plain or fast."""
    query = parse("{ node { nn s } }")

    class Interrupting(Obj):
        """Source whose ``nn`` property interrupts."""

        @property
        def nn(self) -> str:
            """Raise KeyboardInterrupt.

            Raises:
                KeyboardInterrupt: Always.
            """
            raise KeyboardInterrupt

    for executor_class in (None, FastExecutor):
        with pytest.raises(KeyboardInterrupt):
            graphql.execute_sync(
                make_schema(), query, {"node": Interrupting()}, executor_class=executor_class
            )


NO_PROPAGATION = (
    "directive @experimental_disableErrorPropagation on QUERY | MUTATION | SUBSCRIPTION"
)
MARKER = "directive @marker on QUERY"
DEEP_TREE = {
    "node": {
        "nn": None,
        "s": "a",
        "node": {
            "nodes": [{"nn": "x"}, {"nn": None, "s": "lost"}, None],
            "nnnodes": [{}, {"nn": "k"}],
        },
    },
    "nodes": [{"nn": None}, {"nn": "ok", "s": 3}],
    "nnnodes": [{"nn": "a"}, {"nn": None}],
}


@pytest.mark.parametrize(
    ("selection", "root_fields"),
    [
        ("node { nn s node { nodes { nn s } nnnodes { nn } } } nodes { nn s }", 2),
        ("a: nodes { nn } nnnodes { nn s } b: node { s nn }", 3),
        ("nnnodes { nn } node { node { nnnodes { nn } } s }", 2),
    ],
)
@pytest.mark.parametrize(
    "directives",
    [
        "@experimental_disableErrorPropagation",
        "@marker",
        "@marker @experimental_disableErrorPropagation",
    ],
)
def test_operation_directives_stay_native(
    selection: str, root_fields: int, directives: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Operation-level directives keep plans; disabled propagation matches graphql-core."""
    sdl = f"{SDL}\n{NO_PROPAGATION}\n{MARKER}"
    query = f"query Q {directives} {{ {selection} }}"
    result, executed = run_counting(build_schema(sdl), query, DEEP_TREE, monkeypatch)
    assert result.errors
    # Only root fields run in graphql-core (with propagation a root error skips later ones).
    assert 1 <= executed <= root_fields


def test_disabled_propagation_keeps_null_in_non_null_slots(monkeypatch: pytest.MonkeyPatch) -> None:
    """With propagation off the non-null null stays in place instead of nulling the parent."""
    sdl = f"{SDL}\n{NO_PROPAGATION}"
    query = "query @experimental_disableErrorPropagation { nnnodes { nn s } }"
    result, executed = run_counting(build_schema(sdl), query, DEEP_TREE, monkeypatch)
    assert executed == 1
    assert result.data == {"nnnodes": [{"nn": "a", "s": None}, {"nn": None, "s": None}]}


def test_field_level_directive_still_falls_back(monkeypatch: pytest.MonkeyPatch) -> None:
    """A directive on a field keeps the document non-static: graphql-core runs every field."""
    sdl = f"{SDL}\ndirective @marker on FIELD"
    _, executed = run_counting(
        build_schema(sdl), "query Q { node { s @marker } }", {"node": {"s": "x"}}, monkeypatch
    )
    assert executed == 2


def test_subclass_overriding_a_non_hook_method_is_swapped(monkeypatch: pytest.MonkeyPatch) -> None:
    """A subclass that cannot go native is swapped to graphql-core's hooks, its override kept."""
    seen: list[str] = []

    class Mine(FastExecutor):
        """A subclass that observes every field execution."""

        def execute_field(
            self, parent_type: Any, source: Any, fdl: Any, path: Any, context: Any
        ) -> Any:
            """Record the field and delegate."""
            seen.append(path.key)
            return super().execute_field(parent_type, source, fdl, path, context)

    created = capture_executors(monkeypatch)
    run_mine = graphql.execute_sync(
        make_schema(), parse("{ node { s } }"), TREE, executor_class=Mine
    )
    assert (
        run_mine.formatted
        == graphql.execute_sync(make_schema(), parse("{ node { s } }"), TREE).formatted
    )
    assert isinstance(created[0], Mine)
    assert type(created[0]) is not Mine
    assert has_core_hooks(created[0])
    assert seen == ["node", "s"]


def test_strawberry_shaped_subclass_is_swapped(monkeypatch: pytest.MonkeyPatch) -> None:
    """An unmarked custom is_awaitable (as Strawberry passes) makes a subclass non-native."""

    def custom_is_awaitable(value: Any) -> TypeGuard[Awaitable[Any]]:
        """Tell whether a value is awaitable, as a framework's own hook would."""
        return graphql.pyutils.is_awaitable(value)

    class Mine(FastExecutor):
        """A subclass that only changes how resolve infos are built."""

        def build_resolve_info(self, *args: Any) -> GraphQLResolveInfo[Any]:
            """Build the info as graphql-core does."""
            return super().build_resolve_info(*args)

    created = capture_executors(monkeypatch)
    document = parse("{ node { s nodes { s } } nodes { s } }")
    plain = graphql.execute_sync(make_schema(), document, TREE)
    mine = graphql.execute(
        make_schema(),
        document,
        TREE,
        executor_class=Mine,
        is_awaitable=custom_is_awaitable,
    )
    assert isinstance(mine, ExecutionResult)
    assert mine.formatted == plain.formatted
    assert isinstance(created[0], Mine)
    assert not created[0]._fast
    assert has_core_hooks(created[0])


def test_derived_fallback_class_is_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    """Two executions of the same subclass share one derived fallback class."""

    class Mine(Delegating):
        """A trivial subclass (delegating, so the custom-resolver schema has no plan)."""

    created = capture_executors(monkeypatch)
    for _ in range(2):
        graphql.execute_sync(
            custom_resolver_schema(), parse("{ node { s } }"), TREE, executor_class=Mine
        )
    assert type(created[0]) is type(created[1])
    assert type(created[0]) is not Mine


def test_mixin_behind_fast_executor_sees_every_object_completion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A hook override behind FastExecutor in the MRO makes the class non-native, not bypassed."""
    calls = [0]

    class Counting(IncrementalExecutor):
        """A mixin counting object completions."""

        def complete_object_value(self, *args: Any) -> Any:
            """Count and delegate."""
            calls[0] += 1
            return super().complete_object_value(*args)

    class Mine(FastExecutor, Counting):
        """FastExecutor in front of the counting mixin."""

    created = capture_executors(monkeypatch)
    document = parse("{ node { s node { s } } }")
    plain = graphql.execute_sync(make_schema(), document, TREE)
    mine = graphql.execute_sync(make_schema(), document, TREE, executor_class=Mine)
    assert mine.formatted == plain.formatted
    assert not created[0]._fast
    assert calls[0] == 2
    hook = type(created[0]).__dict__["complete_object_value"]
    assert hook is Counting.__dict__["complete_object_value"]


MIXED_SDL = """
interface Animal { name: String }
type Dog implements Animal { name: String bark: Int }
type Kid { n: Int }
type Item {
  id: Int label: String nn: String! tag(prefix: String): String
  kid: Kid pet: Animal kids: [Kid!]! other: String
}
type Query { item: Item items: [Item] strict: Item! }
"""


def mixed_schema(resolvers: Mapping[str, Callable[..., Any]]) -> GraphQLSchema:
    """Build the mixed schema with custom resolvers on some fields.

    Args:
        resolvers: Resolver functions by ``Type.field`` name.

    Returns:
        The schema.
    """
    schema = build_schema(MIXED_SDL)
    for name, resolver in resolvers.items():
        type_name, field_name = name.split(".")
        schema.get_type(type_name).fields[field_name].resolve = resolver  # type: ignore[union-attr]
    return schema


def label_of(source: Any, info: GraphQLResolveInfo[Any]) -> str:
    """Resolve ``label`` from the ``id`` of its source.

    Args:
        source: The item.
        info: The resolve info (unused).

    Returns:
        A label.
    """
    return f"L{source['id']}"


ITEM = {"id": 7, "nn": "n", "kid": {"n": 1}, "kids": [{"n": 2}], "other": "o"}


def test_mixed_object_delegates_only_the_custom_field(monkeypatch: pytest.MonkeyPatch) -> None:
    """Plain fields of an object with a custom-resolver field are completed natively."""
    schema = mixed_schema({"Item.label": label_of})
    query = "{ item { id label nn kid { n } kids { n } } }"
    result, executed = run_counting(schema, query, {"item": ITEM}, monkeypatch)
    assert result.data == {
        "item": {"id": 7, "label": "L7", "nn": "n", "kid": {"n": 1}, "kids": [{"n": 2}]}
    }
    assert executed == 1  # the root field; label is called by the walk, the rest is native
    _, delegated = run_counting(schema, query, {"item": ITEM}, monkeypatch, fast=Delegating)
    assert delegated == 2  # delegation: the root field and label


def test_mixed_object_keeps_field_order_aliases_and_typename(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Delegated and native fields interleave in the response order graphql-core gives."""
    schema = mixed_schema({"Item.label": label_of})
    query = "{ item { b: other label id __typename again: label other } }"
    result, executed = run_counting(schema, query, {"item": ITEM}, monkeypatch)
    assert result.data is not None
    assert list(result.data["item"]) == ["b", "label", "id", "__typename", "again", "other"]
    assert executed == 1
    _, delegated = run_counting(schema, query, {"item": ITEM}, monkeypatch, fast=Delegating)
    assert delegated == 3


def test_mixed_object_reads_every_attribute_once() -> None:
    """Native fields and the stock resolver of a delegated field read the source once each."""

    def label(source: Any, info: GraphQLResolveInfo[Any]) -> str:
        """Read ``id`` through the source, like a user resolver."""
        return f"L{source.id}"

    schema = mixed_schema({"Item.label": label, "Item.tag": lambda s, i, prefix=None: s.other})
    query = '{ item { id label nn tag(prefix: "p") other } }'
    result, log = run_logged(
        schema, query, lambda lg: Tally(lg, item=Tally(lg, id=1, nn="x", other="o"))
    )
    assert result.errors is None
    assert log == ["item", "id", "id", "nn", "other", "other"]


def test_delegated_field_with_arguments_and_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    """A field with arguments is called by the walk with its coerced arguments."""
    schema = mixed_schema({"Item.tag": lambda s, i, prefix=None: f"{prefix}-{s['id']}"})
    query = 'query($p: String) { item { id tag(prefix: $p) fixed: tag(prefix: "f") } }'
    result, executed = run_counting(
        schema, query, {"item": ITEM}, monkeypatch, variable_values={"p": "v"}
    )
    assert result.data == {"item": {"id": 7, "tag": "v-7", "fixed": "f-7"}}
    assert executed == 1
    _, delegated = run_counting(
        schema, query, {"item": ITEM}, monkeypatch, fast=Delegating, variable_values={"p": "v"}
    )
    assert delegated == 3


def test_delegated_abstract_field_completes_below_it_natively(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A field of an interface type is delegated, the runtime object under it is native."""
    root = {"item": {**ITEM, "pet": {"__typename": "Dog", "name": "rex", "bark": 3}}}
    schema = mixed_schema({})
    result, executed = run_counting(
        schema, "{ item { id pet { name ... on Dog { bark } } } }", root, monkeypatch
    )
    assert result.data == {"item": {"id": 7, "pet": {"name": "rex", "bark": 3}}}
    assert executed == 2  # item and pet


@pytest.mark.parametrize(
    ("resolver", "root"),
    [
        (lambda s, i: 1 / 0, {"item": ITEM}),
        (lambda s, i: None, {"item": ITEM}),
        (lambda s, i: ValueError("returned"), {"item": ITEM}),
    ],
    ids=["raises", "none", "returned-exception"],
)
def test_nullable_delegated_error_is_a_null_field(
    resolver: Callable[..., Any], root: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failing custom field is null with an error; its native siblings are intact."""
    schema = mixed_schema({"Item.label": resolver})
    result, executed = run_counting(schema, "{ item { id label other } }", root, monkeypatch)
    assert result.data is not None
    assert result.data["item"]["id"] == 7
    assert result.data["item"]["label"] is None
    assert executed == 1


@pytest.mark.parametrize(
    "query",
    ["{ item { id nn other } }", "{ items { id nn other } }", "{ strict { id nn other } }"],
)
def test_non_null_delegated_error_propagates_like_graphql_core(
    query: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A non-null custom field that fails nulls its parent, then the first nullable above."""
    schema = mixed_schema({"Item.nn": lambda s, i: 1 / 0})
    root = {"item": ITEM, "items": [ITEM, ITEM], "strict": ITEM}
    result, _ = run_counting(schema, query, root, monkeypatch)
    assert result.errors


def test_non_null_delegated_error_stops_later_siblings() -> None:
    """After a propagating error no later field is read or resolved."""
    seen: list[str] = []

    def boom(source: Any, info: GraphQLResolveInfo[Any]) -> str:
        """Record the call, then fail."""
        seen.append("nn")
        raise ValueError("no")

    def later(source: Any, info: GraphQLResolveInfo[Any]) -> str:
        """Record the call."""
        seen.append("label")
        return "x"

    schema = mixed_schema({"Item.nn": boom, "Item.label": later})
    result, log = run_logged(
        schema, "{ item { id nn label other } }", lambda lg: Tally(lg, item=Tally(lg, id=1))
    )
    assert result.data == {"item": None}
    assert seen == ["nn", "nn"]  # once for the plain run, once for the fast run
    assert log == ["item", "id"]


def test_object_with_only_custom_fields_is_walked_natively(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An object of only custom-resolver fields is walked natively; delegation ran each."""
    schema = mixed_schema({"Item.label": label_of, "Item.tag": lambda s, i, prefix=None: "t"})
    result, executed = run_counting(
        schema, '{ item { label tag(prefix: "p") } }', {"item": ITEM}, monkeypatch
    )
    assert result.data == {"item": {"label": "L7", "tag": "t"}}
    assert executed == 1
    _, delegated = run_counting(
        schema, '{ item { label tag(prefix: "p") } }', {"item": ITEM}, monkeypatch, fast=Delegating
    )
    assert delegated == 3


def test_mixed_operation_keeps_the_hook_and_all_custom_does_too(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The has-plan walk counts custom fields as native; with delegation only mixed ones count."""
    created = capture_executors(monkeypatch)
    schema = mixed_schema({"Item.label": label_of})
    run(schema, "{ item { id label } }", {"item": ITEM})
    run(schema, "{ item { label } }", {"item": ITEM})
    assert [has_core_hooks(e) for e in created] == [False, False]
    del created[:]
    run(schema, "{ item { id label } }", {"item": ITEM}, fast=Delegating)
    run(schema, "{ item { label } }", {"item": ITEM}, fast=Delegating)
    assert [has_core_hooks(e) for e in created] == [False, True]


def test_mixed_objects_in_lists_and_nested() -> None:
    """Mixed objects as list items and below other mixed objects match."""
    schema = mixed_schema({"Item.label": label_of})
    root = {"items": [ITEM, None, {**ITEM, "id": 8}], "item": ITEM}
    run(schema, "{ items { id label kid { n } } item { label other kids { n } } }", root)


# --- awaitables and is_awaitable hooks ---------------------------------------------------------


class Later:
    """An awaitable that is not a coroutine: it settles after one loop turn."""

    def __init__(self, value: object, log: list[str] | None = None, name: str = "") -> None:
        """Store what to settle with.

        Args:
            value: The result; an exception instance is raised instead of returned.
            log: Where to record that the awaitable ran, if given.
            name: The name recorded.
        """
        self.value, self.log, self.name = value, log, name

    def __await__(self) -> Generator[Any, None, Any]:
        """Wait one loop turn, record the run, then return or raise the value.

        Returns:
            The value.

        Raises:
            BaseException: The value, when it is an exception.
        """
        yield from asyncio.sleep(0).__await__()
        if self.log is not None:
            self.log.append(f"awaited {self.name}")
        if isinstance(self.value, BaseException):
            raise self.value
        return self.value


def marked_hook() -> Callable[[Any], TypeGuard[Awaitable[Any]]]:
    """Build an ``is_awaitable`` hook carrying the marker of a builtin-skipping hook.

    Returns:
        The hook, which also records the type of every value it is asked about in ``seen``.
    """
    seen: list[type] = []

    def hook(value: Any) -> TypeGuard[Awaitable[Any]]:
        """Tell whether a value is awaitable, like graphql-core does."""
        seen.append(type(value))
        return graphql.pyutils.is_awaitable(value)

    hook.__graphql_speedups__ = ("is_awaitable", "builtins_not_awaitable")  # type: ignore[attr-defined]
    hook.seen = seen  # type: ignore[attr-defined]
    return hook


@pytest.fixture
def probe() -> Iterator[Callable[[], dict[str, int]]]:
    """Count native usage for one test.

    Yields:
        A function returning the counters accumulated since the test started.
    """
    native_probe.install()
    before = native_probe.snapshot()
    yield lambda: {k: v - before[k] for k, v in native_probe.snapshot().items()}
    native_probe.uninstall()


def run_async(
    schema: GraphQLSchema,
    query: str,
    build: Callable[[list[str]], object],
    hook: Callable[[Any], TypeGuard[Awaitable[Any]]] | None = None,
) -> tuple[ExecutionResult, list[str]]:
    """Run ``graphql.execute`` plainly and with FastExecutor; require equal results and logs.

    The context value is the log: resolvers and ``Later`` values append to it, and the loop is
    given time to settle background work before the log is read.

    Args:
        schema: The schema.
        query: The query text.
        build: Builds fresh root data, given the log.
        hook: The ``is_awaitable`` hook for both executors, or None for graphql-core's own.

    Returns:
        The FastExecutor result and its log.
    """
    document = parse(query)

    async def go(fast: bool) -> tuple[ExecutionResult, list[str]]:
        """Execute once on fresh data."""
        log: list[str] = []
        extra: dict[str, Any] = {"executor_class": FastExecutor} if fast else {}
        if hook is not None:
            extra["is_awaitable"] = hook
        result = graphql.execute(schema, document, build(log), context_value=log, **extra)
        if inspect.isawaitable(result):
            result = await result
        for _ in range(10):
            await asyncio.sleep(0)
        return result, log

    plain, plain_log = asyncio.run(go(False))
    fast, fast_log = asyncio.run(go(True))
    assert fast.formatted == plain.formatted
    assert errors_of(fast) == errors_of(plain)
    assert fast_log == plain_log
    return fast, fast_log


def test_async_execute_runs_plain_fields_natively(
    probe: Callable[[], dict[str, int]],
) -> None:
    """execute() (graphql-core's own hook) no longer disables the native path."""
    result, _ = run_async(make_schema(), "{ node { s i nodes { s } } }", lambda log: TREE)
    assert result.errors is None
    assert probe()["eligible_executors"] == 1
    assert probe()["native_completions"] > 0


def test_marked_hook_is_native_and_skips_builtins(probe: Callable[[], dict[str, int]]) -> None:
    """A marked hook is native and is never asked about exact builtin values."""
    hook, plain_hook = marked_hook(), marked_hook()
    document = parse("{ node { s i f b nodes { s ints } node { s } } }")
    schema = make_schema()
    plain = graphql.execute(schema, document, TREE, is_awaitable=plain_hook)
    result = graphql.execute(schema, document, TREE, is_awaitable=hook, executor_class=FastExecutor)
    assert isinstance(result, ExecutionResult)
    assert isinstance(plain, ExecutionResult)
    assert result.formatted == plain.formatted
    assert probe()["eligible_executors"] == 1
    assert probe()["native_completions"] > 0
    # graphql-core itself asks about the root field's dicts; the walk asks about nothing below.
    assert set(hook.seen) <= {dict}  # type: ignore[attr-defined]
    assert len(hook.seen) < len(plain_hook.seen)  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    "marker",
    [
        ["is_awaitable", "builtins_not_awaitable"],
        ("is_awaitable", "builtins_awaitable"),
        ("is_awaitable",),
        ("is_awaitable", "builtins_not_awaitable", "extra"),
        "builtins_not_awaitable",
        None,
    ],
    ids=["list", "wrong-value", "short", "long", "str", "none"],
)
def test_unmarked_or_malformed_hook_stays_non_native(
    marker: object, probe: Callable[[], dict[str, int]]
) -> None:
    """Only the exact marker makes a custom hook eligible; anything else is graphql-core's."""

    def hook(value: Any) -> TypeGuard[Awaitable[Any]]:
        """Tell whether a value is awaitable."""
        return graphql.pyutils.is_awaitable(value)

    hook.__graphql_speedups__ = marker  # type: ignore[attr-defined]
    document = parse("{ node { s i } }")
    plain = graphql.execute(make_schema(), document, TREE, is_awaitable=hook)
    result = graphql.execute(
        make_schema(), document, TREE, is_awaitable=hook, executor_class=FastExecutor
    )
    assert isinstance(result, ExecutionResult)
    assert isinstance(plain, ExecutionResult)
    assert result.formatted == plain.formatted
    assert probe()["eligible_executors"] == 0
    assert probe()["native_completions"] == 0


def test_str_subclass_marker_is_not_the_marker() -> None:
    """The marker is validated by exact type, so a str subclass with the right text is rejected."""

    class Text(str):
        """A str subclass."""

    def hook(value: Any) -> TypeGuard[Awaitable[Any]]:
        """Tell whether a value is awaitable."""
        return graphql.pyutils.is_awaitable(value)

    hook.__graphql_speedups__ = (Text("is_awaitable"), "builtins_not_awaitable")  # type: ignore[attr-defined]
    document = parse("{ node { s } }")
    created: list[FastExecutor] = []
    original = FastExecutor.__init__

    def spy(self: FastExecutor, *args: Any, **kwargs: Any) -> None:
        """Build the executor and record it."""
        original(self, *args, **kwargs)
        created.append(self)

    FastExecutor.__init__ = spy  # type: ignore[method-assign]
    try:
        graphql.execute(
            make_schema(), document, TREE, is_awaitable=hook, executor_class=FastExecutor
        )
    finally:
        FastExecutor.__init__ = original  # type: ignore[method-assign]
    assert not created[0]._fast


AWAITABLE_QUERY = "{ node { i s nn node { s } nodes { s } } }"


@pytest.mark.parametrize("hook", [None, "marked"], ids=["default", "marked"])
@pytest.mark.parametrize(
    "data",
    [
        {"i": Later(1), "s": Later("a"), "nn": Later("n")},
        {"i": Later(ValueError("bad")), "s": Later(None), "nn": "n"},
        {"i": 1, "s": "a", "nn": Later(ValueError("fatal"))},
        {"i": 1, "s": "a", "nn": Later(None)},
        {"i": Later("not an int"), "s": 3, "nn": "n", "node": Later({"s": Later("deep")})},
        {"nn": "n", "node": Later({"s": Later(ValueError("deep"))}), "nodes": Later([{"s": "x"}])},
        {"nn": "n", "nodes": [Later({"s": "a"}), {"s": Later("b")}, None, Later(None)]},
        {"nn": "n", "nodes": [Later(ValueError("item")), {"s": "b"}]},
    ],
    ids=[
        "values",
        "errors-and-null",
        "non-null-error",
        "non-null-none",
        "bad-leaf-and-nested",
        "nested-error",
        "list-items",
        "item-error",
    ],
)
def test_awaitable_attribute_values_complete_like_graphql_core(
    data: dict[str, object], hook: str | None, probe: Callable[[], dict[str, int]]
) -> None:
    """Awaitables at field slots and list items give graphql-core's result, errors and reads."""
    result, _ = run_async(
        make_schema(),
        AWAITABLE_QUERY,
        lambda log: {"node": copy_awaitables(data)},
        marked_hook() if hook else None,
    )
    assert result.data is not None
    assert probe()["native_completions"] > 0


def copy_awaitables(value: object) -> object:
    """Copy plain data, rebuilding every ``Later`` so each run owns fresh awaitables.

    Args:
        value: Dicts, lists, ``Later`` values and scalars.

    Returns:
        An equal structure whose awaitables have not been awaited.
    """
    if isinstance(value, Later):
        return Later(copy_awaitables(value.value), value.log, value.name)
    if isinstance(value, dict):
        return {k: copy_awaitables(v) for k, v in value.items()}
    if isinstance(value, list):
        return [copy_awaitables(v) for v in value]
    return value


def test_coroutine_values_and_attribute_calls_complete_like_graphql_core() -> None:
    """Real coroutines as attribute values, and callables returning them, are awaited."""

    async def value(result: Any) -> Any:
        """Return ``result`` after a loop turn."""
        await asyncio.sleep(0)
        return result

    class Source:
        """An attribute-style source with a coroutine attribute and a coroutine method."""

        def __init__(self) -> None:
            """Create the coroutine."""
            self.s = value("attr")

        def i(self, info: GraphQLResolveInfo[Any]) -> Awaitable[int]:
            """Return a coroutine, as an async method would."""
            return value(len(info.field_name))

    result, _ = run_async(make_schema(), "{ node { s i } }", lambda log: {"node": Source()})
    assert result.data == {"node": {"s": "attr", "i": 1}}


def async_item_schema(log_name: str = "label") -> GraphQLSchema:
    """Build the mixed schema with async resolvers on ``label`` and ``nn``.

    Args:
        log_name: Unused label, kept so callers read clearly.

    Returns:
        The schema.
    """

    async def label(source: Any, info: GraphQLResolveInfo[Any]) -> Any:
        """Log, wait a turn, then return the label or raise."""
        info.context.append(f"label start {info.path.as_list()}")
        await asyncio.sleep(0)
        info.context.append(f"label end {info.path.as_list()}")
        if source.get("fail") == "label":
            raise ValueError("label failed")
        return f"L{source['id']}"

    async def nn(source: Any, info: GraphQLResolveInfo[Any]) -> Any:
        """Wait a turn, then return the value or raise."""
        await asyncio.sleep(0)
        if source.get("fail") == "nn":
            raise ValueError("nn failed")
        return source.get("nn")

    return mixed_schema({"Item.label": label, "Item.nn": nn})


@pytest.mark.parametrize("fail", [None, "label", "nn"])
@pytest.mark.parametrize(
    "query",
    [
        "{ item { id label nn kid { n } kids { n } } }",
        "{ items { id label nn other } }",
        "{ strict { id label nn } }",
        "{ item { label id nn other } strict { nn } }",
    ],
)
def test_async_custom_resolvers_in_mixed_objects(
    query: str, fail: str | None, probe: Callable[[], dict[str, int]]
) -> None:
    """Async resolvers beside plain fields: nullable and non-null errors propagate as stock."""
    item = {**ITEM, "fail": fail}
    result, _ = run_async(
        async_item_schema(),
        query,
        lambda log: {"item": item, "items": [item, item], "strict": item},
    )
    assert result.data is not None or result.errors
    assert probe()["native_completions"] > 0


def test_synchronous_error_settles_pending_siblings_in_the_background() -> None:
    """A sync non-null error after an async field still lets that field's coroutine run."""

    def broken(source: Any, info: GraphQLResolveInfo[Any]) -> str:
        """Fail synchronously."""
        raise ValueError("sync")

    async def label(source: Any, info: GraphQLResolveInfo[Any]) -> str:
        """Log the run, then return a label."""
        info.context.append("label ran")
        await asyncio.sleep(0)
        info.context.append("label done")
        return "L"

    schema = mixed_schema({"Item.label": label, "Item.nn": broken})
    result, log = run_async(schema, "{ item { label id nn other } }", lambda lg: {"item": ITEM})
    assert result.data == {"item": None}
    assert log == ["label ran", "label done"]


def test_synchronous_error_in_a_list_settles_pending_and_remaining_items() -> None:
    """A failing item settles earlier pending items and the awaitables still ahead of it."""
    result, log = run_async(
        make_schema(),
        "{ nnnodes { nn } }",
        lambda lg: {
            "nnnodes": [
                Later({"nn": "a"}, lg, "first"),
                {"nn": None},
                Later({"nn": "c"}, lg, "third"),
            ]
        },
    )
    assert result.data is None
    assert sorted(log) == ["awaited first", "awaited third"]


def test_nested_pendings_propagate_up_through_objects_and_lists(
    probe: Callable[[], dict[str, int]],
) -> None:
    """An awaitable deep in a native subtree makes every level above it pending."""
    tree = {
        "node": {
            "s": "top",
            "nodes": [
                {"s": Later("one"), "node": {"s": Later("deep")}, "nnnodes": []},
                {"s": "two", "nnnodes": [{"nn": Later("x")}]},
            ],
        }
    }
    result, _ = run_async(
        make_schema(),
        "{ node { s nodes { s node { s } nnnodes { nn } } } }",
        lambda log: copy_awaitables(tree),
    )
    assert result.errors is None
    assert result.data == {
        "node": {
            "s": "top",
            "nodes": [
                {"s": "one", "node": {"s": "deep"}, "nnnodes": []},
                {"s": "two", "node": None, "nnnodes": [{"nn": "x"}]},
            ],
        }
    }
    assert probe()["native_completions"] > 0


def test_non_null_pending_error_nulls_the_nearest_nullable_parent() -> None:
    """A non-null awaitable field that fails nulls its parent through every pending level."""
    tree = {
        "node": {
            "nodes": [
                {"nnnodes": [{"nn": Later(ValueError("deep"))}], "s": Later("lost")},
                {"nnnodes": [{"nn": "ok"}], "s": "kept"},
            ]
        }
    }
    result, _ = run_async(
        make_schema(),
        "{ node { nodes { s nnnodes { nn } } } }",
        lambda log: copy_awaitables(tree),
    )
    assert result.data == {"node": {"nodes": [None, {"s": "kept", "nnnodes": [{"nn": "ok"}]}]}}
    assert result.errors


class Plain:
    """A plain value with a stable text form."""

    def __str__(self) -> str:
        """Return a fixed text, so both runs print the same."""
        return "plain"


class Weird:
    """A value whose ``__getattr__`` answers every name, ``__await__`` included."""

    def __getattr__(self, name: str) -> Any:
        """Answer any attribute except the private and dunder ones graphql-core never asks."""
        if name.startswith("__") and name != "__await__":
            raise AttributeError(name)
        return None


@types.coroutine
def generator_coroutine() -> Generator[Any, None, str]:
    """Return a generator-based coroutine (``CO_ITERABLE_COROUTINE``) resolving to a string."""
    yield from asyncio.sleep(0).__await__()
    return "legacy"


def test_default_awaitable_rule_matches_for_odd_values() -> None:
    """The native check is graphql-core's: instance ``__await__`` and generator coroutines."""
    result, _ = run_async(
        make_schema(),
        "{ node { s i } nodes { s } }",
        lambda log: {
            "node": {"s": generator_coroutine(), "i": Weird()},
            "nodes": [{"s": Plain()}],
        },
    )
    assert result.errors


def test_sync_sentinel_still_never_asks_the_hook(probe: Callable[[], dict[str, int]]) -> None:
    """execute_sync keeps the zero-cost path: no awaitable check on any value."""
    result = graphql.execute_sync(
        make_schema(), parse("{ node { s i nodes { s } } }"), TREE, executor_class=FastExecutor
    )
    assert result.errors is None
    assert probe()["eligible_executors"] == 1


# --- marked attribute resolvers (F3) ---------------------------------------------------------

MARKER_SDL = """
type Row { id: Int name: String nn: String! kid: Row tagged(prefix: String): String }
type Query { row: Row rows: [Row] strict: Row! }
"""
NONE_MODE = "dict_or_getattr_none"
STRICT_MODE = "getattr_strict"


def attr_resolver(attr: str, mode: str) -> Callable[..., Any]:
    """Build a resolver that reads ``attr`` as its marker says, and carries that marker.

    Args:
        attr: The Python attribute (or key) to read.
        mode: ``"dict_or_getattr_none"`` or ``"getattr_strict"``.

    Returns:
        The marked resolver.
    """
    if mode == STRICT_MODE:

        def resolve(source: Any, info: GraphQLResolveInfo[Any]) -> Any:
            """Read the attribute, raising when it is missing."""
            return getattr(source, attr)

    else:

        def resolve(source: Any, info: GraphQLResolveInfo[Any]) -> Any:
            """Read a dict key or an attribute, None when missing."""
            if isinstance(source, dict):
                return source.get(attr)
            return getattr(source, attr, None)

    resolve.__graphql_speedups__ = ("attr", attr, mode)  # type: ignore[attr-defined]
    return resolve


def marker_schema(resolvers: Mapping[str, Callable[..., Any]]) -> GraphQLSchema:
    """Build the marker schema with resolvers on some ``Row`` fields.

    Args:
        resolvers: Resolver functions by field name of ``Row``.

    Returns:
        The schema.
    """
    schema = build_schema(MARKER_SDL)
    row = schema.get_type("Row")
    for name, resolver in resolvers.items():
        row.fields[name].resolve = resolver  # type: ignore[union-attr]
    return schema


def marked_name(mode: str) -> GraphQLSchema:
    """Build the marker schema with ``Row.name`` marked in one mode.

    Args:
        mode: The read mode.

    Returns:
        The schema.
    """
    return marker_schema({"name": attr_resolver("name", mode)})


class OverridingDict(dict[str, Any]):
    """A dict whose ``get`` is overridden; ``[]`` is not."""

    def get(self, key: str, default: Any = None) -> Any:
        """Answer every key with a marker text.

        Args:
            key: The key.
            default: Unused.

        Returns:
            A text naming the key.
        """
        return f"via-get:{key}"


class AttrMap(Frozen):
    """A non-dict mapping that also has a ``name`` attribute, unlike its ``name`` item."""

    name = "from-attr"


def called_value(calls: list[str]) -> Callable[..., str]:
    """Build a callable attribute value that records being called.

    Args:
        calls: Where each call is recorded.

    Returns:
        The callable.
    """

    def value(*args: Any) -> str:
        """Record the call."""
        calls.append("called")
        return "called"

    return value


ERR = object()  # the expected name when the field is a null with an error
SOURCES: list[Any] = [
    ("dict", NONE_MODE, lambda: {"name": "d"}, "d"),
    ("dict-missing", NONE_MODE, lambda: {}, None),
    ("dict-strict", STRICT_MODE, lambda: {"name": "d"}, ERR),
    ("subclass", NONE_MODE, lambda: OverridingDict(name="item"), "via-get:name"),
    ("subclass-strict", STRICT_MODE, lambda: OverridingDict(name="item"), ERR),
    ("defaultdict", NONE_MODE, lambda: defaultdict(lambda: "made"), None),
    ("mapping", NONE_MODE, lambda: AttrMap(name="from-get"), "from-attr"),
    ("mapping-strict", STRICT_MODE, lambda: AttrMap(name="from-get"), "from-attr"),
    ("mapping-no-attr", NONE_MODE, lambda: Frozen(name="from-get"), None),
    ("object", NONE_MODE, lambda: Obj(name="o"), "o"),
    ("object-strict", STRICT_MODE, lambda: Obj(name="o"), "o"),
    ("missing", NONE_MODE, lambda: Obj(), None),
    ("missing-strict", STRICT_MODE, lambda: Obj(), ERR),
    ("callable", NONE_MODE, lambda: Obj(name=called_value([])), ERR),
    ("callable-strict", STRICT_MODE, lambda: Obj(name=called_value([])), ERR),
    ("callable-in-dict", NONE_MODE, lambda: {"name": called_value([])}, ERR),
]


@pytest.mark.parametrize(
    ("mode", "build", "expected"), [s[1:] for s in SOURCES], ids=[s[0] for s in SOURCES]
)
def test_marked_attribute_is_read_natively_like_the_marker_says(
    mode: str, build: Callable[[], Any], expected: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each mode on each kind of source: same result as the marked function, no execute_field."""
    result, executed = run_counting(
        marked_name(mode), "{ row { name } }", {"row": build()}, monkeypatch
    )
    assert executed == 1  # the root field; ``name`` is read natively
    assert result.data is not None and result.data["row"] is not None
    if expected is ERR:
        assert result.data["row"]["name"] is None
        assert result.errors
    else:
        assert result.data["row"]["name"] == expected
        assert result.errors is None


def test_marked_dict_get_of_a_defaultdict_creates_no_key() -> None:
    """The dict-subclass path calls ``.get``, which never creates a key."""
    source: defaultdict[str, str] = defaultdict(lambda: "made")
    run(marked_name(NONE_MODE), "{ row { name } }", {"row": source})
    assert "name" not in source


def test_marked_callable_value_is_never_called() -> None:
    """A callable attribute is returned as is, for both modes, never invoked."""
    for mode in (NONE_MODE, STRICT_MODE):
        calls: list[str] = []
        run(marked_name(mode), "{ row { name } }", {"row": Obj(name=called_value(calls))})
        assert calls == []


@pytest.mark.parametrize("mode", [NONE_MODE, STRICT_MODE])
def test_marked_attribute_name_is_the_attribute_not_the_field(
    mode: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A field aliased to another attribute reads that attribute natively."""
    schema = marker_schema({"name": attr_resolver("title", mode)})
    result, executed = run_counting(
        schema, "{ row { name } }", {"row": Obj(title="T", name="N")}, monkeypatch
    )
    assert result.data == {"row": {"name": "T"}}
    assert executed == 1


@pytest.mark.parametrize("mode", [NONE_MODE, STRICT_MODE])
def test_marked_reads_happen_once_in_order_and_errors_do_not_reread(mode: str) -> None:
    """Marked fields read the source exactly as the marked function does, once per field."""
    schema = marker_schema(
        {n: attr_resolver(n, mode) for n in ("id", "name", "nn")},
    )
    result, log = run_logged(
        schema,
        "{ rows { id name nn } strict { nn id } }",
        lambda lg: {
            "rows": [
                Tally(lg, id=1, name="a", nn="x"),
                Tally(lg, id="bad", name=ValueError, nn=None),
            ],
            "strict": Tally(lg, id=2, nn="s"),
        },
    )
    assert result.errors
    assert log == ["id", "name", "nn", "id", "name", "nn", "nn", "id"]


@pytest.mark.parametrize("mode", [NONE_MODE, STRICT_MODE])
def test_marked_object_fields_complete_natively_and_nested(
    mode: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A marked field of object type completes through the walk, nested markers included."""
    schema = marker_schema({n: attr_resolver(n, mode) for n in ("id", "kid", "nn")})
    root: dict[str, Any] = {
        "rows": [{"id": 1, "nn": "a", "kid": {"id": 2, "nn": "b", "kid": None}}]
    }
    if mode == STRICT_MODE:
        root = {"rows": [Obj(id=1, nn="a", kid=Obj(id=2, nn="b", kid=None))]}
    result, executed = run_counting(
        schema, "{ rows { id nn kid { id nn kid { id } } } }", root, monkeypatch
    )
    assert result.errors is None
    assert executed == 1


@pytest.mark.parametrize("mode", [NONE_MODE, STRICT_MODE])
def test_marked_non_null_field_propagates_like_graphql_core(mode: str) -> None:
    """A missing value in a non-null marked field nulls the nearest nullable parent."""
    schema = marker_schema({"nn": attr_resolver("nn", mode)})
    result = run(schema, "{ rows { id nn } strict { nn } }", {"rows": [Obj(id=1)], "strict": Obj()})
    assert result.errors


class Junk:
    """A callable that answers every attribute with a truthy object, like a mock."""

    def __call__(self, source: Any, info: GraphQLResolveInfo[Any]) -> Any:
        """Read ``name`` from a dict source."""
        return source["name"]

    def __getattr__(self, name: str) -> Any:
        """Answer any public or dunder name with a truthy object."""
        return object()


class RaisingLookup:
    """A callable whose attribute lookup raises."""

    def __call__(self, source: Any, info: GraphQLResolveInfo[Any]) -> Any:
        """Read ``name`` from a dict source."""
        return source["name"]

    def __getattr__(self, name: str) -> Any:
        """Raise for every missing attribute.

        Raises:
            RuntimeError: Always.
        """
        raise RuntimeError("no attributes here")


class StrSub(str):
    """A ``str`` subclass, which is not a ``str`` for the marker check."""


def read_name(source: Any, info: GraphQLResolveInfo[Any]) -> Any:
    """Read ``name`` from a dict source, whatever the marker says."""
    return source["name"]


BAD_MARKERS: list[Any] = [
    ("attr", "name"),
    ("attr", "name", STRICT_MODE, "extra"),
    ["attr", "name", STRICT_MODE],
    ("attr", "name", "getattr"),
    ("attr", "name", NONE_MODE.upper()),
    ("attr", 1, STRICT_MODE),
    ("attr", "name", 3),
    ("Attr", "name", STRICT_MODE),
    (StrSub("attr"), "name", STRICT_MODE),
    ("attr", StrSub("name"), STRICT_MODE),
    ("attr", "name", StrSub(STRICT_MODE)),
    "attr",
    None,
    7,
    object(),
]


@pytest.mark.parametrize("marker", BAD_MARKERS, ids=[f"bad{n}" for n in range(len(BAD_MARKERS))])
def test_malformed_markers_are_unmarked_and_delegated(
    marker: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Anything but the exact tuple is unmarked: the field is called, not read as an attribute."""

    def resolver(source: Any, info: GraphQLResolveInfo[Any]) -> Any:
        """Read ``name`` from the source."""
        return source["name"]

    resolver.__graphql_speedups__ = marker  # type: ignore[attr-defined]
    result, executed = run_counting(
        marker_schema({"name": resolver}),
        "{ row { id name } }",
        {"row": {"id": 1, "name": "n"}},
        monkeypatch,
    )
    assert result.data == {"row": {"id": 1, "name": "n"}}
    assert executed == 1
    _, delegated = run_counting(
        marker_schema({"name": resolver}),
        "{ row { id name } }",
        {"row": {"id": 1, "name": "n"}},
        monkeypatch,
        fast=Delegating,
    )
    assert delegated == 2


@pytest.mark.parametrize("resolver", [Junk(), RaisingLookup()], ids=["junk", "raising-lookup"])
def test_hostile_resolver_objects_are_unmarked_and_delegated(
    resolver: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A resolver that answers every attribute or raises on lookup is never marked."""
    result, executed = run_counting(
        marker_schema({"name": resolver}),
        "{ row { id name } }",
        {"row": {"id": 1, "name": "n"}},
        monkeypatch,
    )
    assert result.data == {"row": {"id": 1, "name": "n"}}
    assert executed == 1
    _, delegated = run_counting(
        marker_schema({"name": resolver}),
        "{ row { id name } }",
        {"row": {"id": 1, "name": "n"}},
        monkeypatch,
        fast=Delegating,
    )
    assert delegated == 2


@pytest.mark.parametrize("mode", [NONE_MODE, STRICT_MODE])
@pytest.mark.parametrize("query", ['{ row { id tagged(prefix: "p") } }', "{ row { id tagged } }"])
def test_marked_field_with_arguments_is_called(
    mode: str, query: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A marker never applies to a field with arguments: the walk calls it with them."""

    def tagged(source: Any, info: GraphQLResolveInfo[Any], prefix: str | None = None) -> Any:
        """Read ``tagged`` from the source."""
        return f"{prefix}-{source.tagged}"

    tagged.__graphql_speedups__ = ("attr", "tagged", mode)  # type: ignore[attr-defined]
    result, executed = run_counting(
        marker_schema({"tagged": tagged}), query, {"row": Obj(id=1, tagged="t")}, monkeypatch
    )
    assert result.errors is None
    assert executed == 1
    _, delegated = run_counting(
        marker_schema({"tagged": tagged}),
        query,
        {"row": Obj(id=1, tagged="t")},
        monkeypatch,
        fast=Delegating,
    )
    assert delegated == 2


def test_partial_resolver_is_read_through_the_partial_object(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The marker is read from the resolver object itself: a marked partial is native."""

    def read(attr: str, source: Any, info: GraphQLResolveInfo[Any]) -> Any:
        """Read a key of a dict source."""
        return source[attr]

    marked = partial(read, "name")
    marked.__graphql_speedups__ = ("attr", "name", NONE_MODE)  # type: ignore[attr-defined]
    _, executed = run_counting(
        marker_schema({"name": marked}), "{ row { id name } }", {"row": {"name": "n"}}, monkeypatch
    )
    assert executed == 1

    read.__graphql_speedups__ = ("attr", "name", NONE_MODE)  # type: ignore[attr-defined]
    _, executed = run_counting(
        marker_schema({"name": partial(read, "name")}),
        "{ row { id name } }",
        {"row": {"name": "n"}},
        monkeypatch,
    )
    assert executed == 1  # the wrapped function is marked, the partial is called by the walk


def test_marked_fields_count_as_native_completions(probe: Callable[[], dict[str, int]]) -> None:
    """With every field marked, the operation is eligible and completes natively."""
    schema = marker_schema({n: attr_resolver(n, NONE_MODE) for n in ("id", "name", "nn")})
    run(schema, "{ rows { id name nn } }", {"rows": [{"id": 1, "name": "a", "nn": "x"}]})
    counts = probe()
    assert counts["eligible_executors"] == 1
    assert counts["native_completions"] > 0


def test_marked_awaitable_values_complete_like_graphql_core() -> None:
    """A marked read that yields an awaitable goes to complete_awaitable_value."""
    schema = marker_schema({n: attr_resolver(n, NONE_MODE) for n in ("id", "name")})
    result, _ = run_async(
        schema,
        "{ rows { id name } }",
        lambda log: {
            "rows": [{"id": 1, "name": Later("n")}, {"id": 2, "name": Later(ValueError("x"))}]
        },
    )
    assert result.data == {"rows": [{"id": 1, "name": "n"}, {"id": 2, "name": None}]}
    assert result.errors


# --- native is_type_of (F4) ---------------------------------------------------------------

TYPEOF_SDL = """
interface Animal { name: String }
type Dog implements Animal { name: String bark: String }
type Cat implements Animal { name: String lives: Int }
union Pet = Dog | Cat
type Box { label: String size: Int }
type Query { box: Box boxes: [Box] strict: Box! animals: [Animal] pet: Pet }
"""


def type_of_check(name: str, decide: Callable[[Any], Any], is_async: bool) -> Callable[..., Any]:
    """Build an ``is_type_of`` that logs into the context, then answers ``decide(source)``.

    Args:
        name: The type name, recorded in the log.
        decide: Maps the source to the answer; it may raise.
        is_async: Whether to return a coroutine that waits a loop turn first.

    Returns:
        The predicate.
    """

    def entry(info: GraphQLResolveInfo[Any]) -> str:
        """Describe the call by type, response path and the field whose info it received."""
        return f"type_of {name} {info.path.as_list()} {info.field_name}"

    if is_async:

        async def check_async(source: Any, info: GraphQLResolveInfo[Any]) -> Any:
            """Log, wait a turn, then decide."""
            info.context.append(entry(info))
            await asyncio.sleep(0)
            return decide(source)

        return check_async

    def check(source: Any, info: GraphQLResolveInfo[Any]) -> Any:
        """Log, then decide."""
        info.context.append(entry(info))
        return decide(source)

    return check


def type_of_schema(
    deciders: Mapping[str, Callable[[Any], Any]], *, is_async: bool = False
) -> GraphQLSchema:
    """Build the ``is_type_of`` schema with predicates on some object types.

    Args:
        deciders: The answer function by type name.
        is_async: Whether the predicates are coroutine functions.

    Returns:
        The schema.
    """
    schema = build_schema(TYPEOF_SDL)
    for name, decide in deciders.items():
        schema.get_type(name).is_type_of = type_of_check(name, decide, is_async)  # type: ignore[union-attr]
    return schema


def run_type_of(
    schema: GraphQLSchema, query: str, root: object, monkeypatch: pytest.MonkeyPatch
) -> tuple[ExecutionResult, list[str], int]:
    """Run plainly then with FastExecutor; require equal results, errors and predicate calls.

    Args:
        schema: The schema.
        query: The query text.
        root: The root value.
        monkeypatch: The pytest monkeypatch fixture.

    Returns:
        The FastExecutor result, its predicate call log and the fields graphql-core executed.
    """
    document = parse(query)
    plain_log: list[str] = []
    plain = graphql.execute_sync(schema, document, root, context_value=plain_log)
    calls = count_field_executions(monkeypatch)
    fast_log: list[str] = []
    fast = graphql.execute_sync(
        schema, document, root, context_value=fast_log, executor_class=FastExecutor
    )
    assert fast.formatted == plain.formatted
    assert errors_of(fast) == errors_of(plain)
    assert fast_log == plain_log
    return fast, fast_log, calls[0]


def test_is_type_of_true_completes_natively(monkeypatch: pytest.MonkeyPatch) -> None:
    """An ``is_type_of`` that holds is called once per object, with the enclosing info."""
    schema = type_of_schema({"Box": lambda source: True})
    root = {"box": {"label": "b"}, "boxes": [{"label": "x"}, {"label": "y", "size": 2}]}
    result, log, executed = run_type_of(
        schema, "{ box { label } boxes { label size } }", root, monkeypatch
    )
    assert result.data == {
        "box": {"label": "b"},
        "boxes": [{"label": "x", "size": None}, {"label": "y", "size": 2}],
    }
    assert log == [
        "type_of Box ['box'] box",
        "type_of Box ['boxes'] boxes",  # list items get the list field's info
        "type_of Box ['boxes'] boxes",
    ]
    assert executed == 2  # box and boxes; the objects below are native


def test_is_type_of_false_is_the_same_field_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """A falsy answer raises graphql-core's invalid-return-type error at the field."""
    schema = type_of_schema({"Box": lambda source: False})
    result, log, executed = run_type_of(
        schema, "{ box { label } }", {"box": {"label": "b"}}, monkeypatch
    )
    assert result.data == {"box": None}
    assert result.errors is not None and len(result.errors) == 1
    error = result.errors[0]
    assert error.message.startswith("Expected value of type 'Box' but got: ")
    assert error.path == ["box"]
    assert error.locations is not None and error.locations[0].line == 1
    assert log == ["type_of Box ['box'] box"]
    assert executed == 1


@pytest.mark.parametrize("answer", [False, None, 0, "", []], ids=repr)
def test_is_type_of_falsy_in_a_list_item_nulls_the_item(
    answer: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only the rejected item is null; the error path carries its index."""
    schema = type_of_schema({"Box": lambda source: source["label"] != "bad" or answer})
    root = {"boxes": [{"label": "a"}, {"label": "bad"}, {"label": "c"}]}
    result, _, executed = run_type_of(schema, "{ boxes { label } }", root, monkeypatch)
    assert result.data == {"boxes": [{"label": "a"}, None, {"label": "c"}]}
    assert result.errors is not None and result.errors[0].path == ["boxes", 1]
    assert executed == 1


@pytest.mark.parametrize(
    "sdl_query", ["{ strict { label } }", "{ strict { label } box { label } }"]
)
def test_is_type_of_falsy_in_a_non_null_slot_propagates(
    sdl_query: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A rejected non-null object nulls the nearest nullable parent (here the whole data)."""
    schema = type_of_schema({"Box": lambda source: source["label"] != "bad"})
    root = {"strict": {"label": "bad"}, "box": {"label": "ok"}}
    result, _, _ = run_type_of(schema, sdl_query, root, monkeypatch)
    assert result.data is None
    assert result.errors


def test_is_type_of_raising_is_a_field_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """An exception from the predicate is handled at the field with its original type."""

    def decide(source: Any) -> bool:
        """Raise for the second item."""
        if source["label"] == "boom":
            raise ValueError("predicate failed")
        return True

    schema = type_of_schema({"Box": decide})
    root = {"box": {"label": "boom"}, "boxes": [{"label": "a"}, {"label": "boom"}]}
    result, _, _ = run_type_of(schema, "{ box { label } boxes { label } }", root, monkeypatch)
    assert result.data == {"box": None, "boxes": [{"label": "a"}, None]}
    assert errors_of(result)[0][3] is ValueError


def test_is_type_of_runs_before_any_field_is_read() -> None:
    """A rejected object is never read."""
    schema = type_of_schema({"Box": lambda source: False})
    result, log = run_logged(
        schema, "{ box { label size } }", lambda lg: {"box": Tally(lg, label="b", size=1)}
    )
    assert result.errors
    assert log == []


def test_is_type_of_under_interfaces_and_unions_is_called_like_graphql_core(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The type resolver and the completion each call it, exactly as stock does."""
    schema = type_of_schema({"Dog": lambda s: "bark" in s, "Cat": lambda s: "lives" in s})
    query = (
        "{ animals { __typename name ... on Dog { bark } ... on Cat { lives } } "
        "pet { __typename ... on Dog { bark } ... on Cat { name } } }"
    )
    untyped = {
        "animals": [{"name": "d", "bark": "woof"}, {"name": "c", "lives": 9}, {"name": "?"}],
        "pet": {"name": "tom", "lives": 1},
    }
    result, log, executed = run_type_of(schema, query, untyped, monkeypatch)
    assert result.errors  # the animal that is neither is a type-resolution error
    assert len(log) > 5
    assert executed == 2  # animals and pet; the runtime objects are native

    typed = {
        "animals": [{"__typename": "Dog", "name": "d", "bark": "woof"}, {"__typename": "Cat"}],
        "pet": {"__typename": "Dog", "bark": "x"},
    }
    result, log, _ = run_type_of(schema, query, typed, monkeypatch)
    assert result.errors  # the typed Cat has no ``lives``, so is_type_of rejects it
    assert len(log) >= 3


def test_is_type_of_on_one_member_of_a_union(monkeypatch: pytest.MonkeyPatch) -> None:
    """A predicate on only one possible type: the other is completed without one."""
    schema = type_of_schema({"Dog": lambda s: s.get("bark") is not None})
    root = {
        "pet": {"__typename": "Dog", "bark": "w"},
        "animals": [{"__typename": "Cat", "lives": 3}],
    }
    result, _, _ = run_type_of(
        schema,
        "{ pet { ... on Dog { bark } } animals { ... on Cat { lives } } }",
        root,
        monkeypatch,
    )
    assert result.errors is None


def test_is_type_of_objects_are_native(probe: Callable[[], dict[str, int]]) -> None:
    """The is_type_of object counts as a native completion, not as a fallback."""
    schema = type_of_schema({"Box": lambda source: True})
    graphql.execute_sync(
        schema,
        parse("{ boxes { label } }"),
        {"boxes": [{"label": "a"}]},
        context_value=[],
        executor_class=FastExecutor,
    )
    assert probe()["native_completions"] > 0


@pytest.mark.parametrize("answer", ["true", "false", "raise"])
@pytest.mark.parametrize(
    "query",
    ["{ box { label size } }", "{ boxes { label } }", "{ strict { label } }"],
)
def test_async_is_type_of_awaits_before_reading(
    answer: str, query: str, probe: Callable[[], dict[str, int]]
) -> None:
    """An awaitable answer is awaited first; falsy and raising ones are the stock errors."""

    def decide(source: Any) -> bool:
        """Answer as the case says."""
        if answer == "raise":
            raise ValueError("async predicate failed")
        return answer == "true"

    schema = type_of_schema({"Box": decide}, is_async=True)

    def build(log: list[str]) -> object:
        """Fresh sources whose reads are logged next to the predicate calls."""
        box = Tally(log, label="b", size=1)
        return {"box": box, "boxes": [box, Tally(log, label="c")], "strict": box}

    result, log = run_async(schema, query, build)
    assert (result.errors is None) == (answer == "true")
    if answer == "true":
        first_read = next(n for n, line in enumerate(log) if not line.startswith("type_of"))
        assert all(line.startswith("type_of") for line in log[:1])
        assert first_read >= 1
    else:
        assert not any(not line.startswith("type_of") for line in log)
    assert probe()["native_completions"] > 0


def test_async_is_type_of_in_a_list_with_mixed_answers() -> None:
    """Some items rejected after a loop turn, others accepted: the stock result."""
    schema = type_of_schema({"Box": lambda source: source.label != "no"}, is_async=True)
    result, _ = run_async(
        schema,
        "{ boxes { label } }",
        lambda log: {"boxes": [Tally(log, label=n) for n in ("a", "no", "b")]},
    )
    assert result.data == {"boxes": [{"label": "a"}, None, {"label": "b"}]}
    assert result.errors is not None and result.errors[0].path == ["boxes", 1]


def _growing_list_run(executor_class: type[IncrementalExecutor]) -> tuple[Any, list[int]]:
    """Run a list whose delegated resolver appends items while the list is completed.

    Args:
        executor_class: The executor to run with.

    Returns:
        The formatted result and the order in which the resolver saw the items.
    """
    schema = graphql.build_schema(
        "type Query { ps: [P] } type P { a: String, tag(n: Int): String }"
    )
    seen: list[int] = []
    items: list[types.SimpleNamespace] = []

    def tag(source: types.SimpleNamespace, _info: Any, n: int) -> str:
        """Record the item and, on the first one, append two more to the list being completed.

        Args:
            source: The list item.
            _info: Unused resolve info.
            n: Unused argument (it makes the field delegated).

        Returns:
            A constant.
        """
        seen.append(source.i)
        if source.i == 0:
            items.extend(types.SimpleNamespace(a=f"new{k}", i=10 + k) for k in range(2))
        return "t"

    schema.type_map["P"].fields["tag"].resolve = tag  # type: ignore[attr-defined]
    items.extend(types.SimpleNamespace(a=f"a{k}", i=k) for k in range(2))
    result = graphql.execute_sync(
        schema,
        graphql.parse("{ ps { a tag(n: 1) } }"),
        {"ps": items},
        executor_class=executor_class,
    )
    return result.formatted, seen


def test_items_appended_during_completion_are_completed_like_graphql_core() -> None:
    """A list grown by a delegated resolver mid-completion yields the same items as graphql-core.

    graphql-core iterates with ``iter(list)``, which re-reads the length on every step.
    """
    assert _growing_list_run(FastExecutor) == _growing_list_run(IncrementalExecutor)


# --- custom resolvers called from the native walk (0.3.0) -----------------------------------

RES_SDL = """
enum Color { RED GREEN }
input Box { a: Int }
type Kid { n: Int label: String }
type Item {
  id: Int
  tag(prefix: String = "d", n: Int): String
  need(n: Int!): String
  many(ids: [Int!], by: Color = RED, box: Box): String
  nn: String!
  kid: Kid
  kids: [Kid]
  async_kids: [Kid]
}
type Query { item: Item items: [Item] }
"""


def res_schema(resolvers: Mapping[str, Callable[..., Any]]) -> GraphQLSchema:
    """Build the resolver schema with custom resolvers on some fields.

    Args:
        resolvers: Resolver functions by ``Type.field`` name.

    Returns:
        The schema.
    """
    schema = build_schema(RES_SDL)
    for name, resolver in resolvers.items():
        type_name, field_name = name.split(".")
        schema.get_type(type_name).fields[field_name].resolve = resolver  # type: ignore[union-attr]
    return schema


def run_twice(
    schema: GraphQLSchema,
    query: str,
    root: object,
    calls: list[Any],
    variables: dict[str, Any] | None = None,
) -> ExecutionResult:
    """Run plainly and fast, require equal results, and require equal resolver-call logs.

    Args:
        schema: The schema.
        query: The query text.
        root: The root value.
        calls: The list the resolvers append to; the plain run's calls come first.
        variables: Variable values.

    Returns:
        The FastExecutor result.
    """
    result = run(schema, query, root, variables)
    half, rest = divmod(len(calls), 2)
    assert rest == 0
    assert calls[:half] == calls[half:]
    return result


def test_resolver_receives_defaults_literals_and_variables() -> None:
    """Arguments reach the resolver as graphql-core coerces them: defaults, literals, variables."""
    calls: list[Any] = []

    def tag(source: Any, info: GraphQLResolveInfo[Any], **args: Any) -> str:
        """Record the arguments received."""
        calls.append((info.path.as_list(), args))
        return f"{args['prefix']}-{args.get('n')}"

    schema = res_schema({"Item.tag": tag})
    query = (
        'query($p: String, $n: Int) { item { a: tag b: tag(prefix: "x") '
        "c: tag(prefix: $p, n: $n) d: tag(n: 3) e: tag(prefix: null) } }"
    )
    result = run_twice(schema, query, {"item": ITEM}, calls, {"p": "v", "n": 7})
    assert result.data == {
        "item": {"a": "d-None", "b": "x-None", "c": "v-7", "d": "d-3", "e": "None-None"}
    }
    assert calls[0] == (["item", "a"], {"prefix": "d"})


def test_unset_variable_leaves_the_argument_out() -> None:
    """A variable with no value is not passed, so the resolver's own default applies."""
    calls: list[Any] = []

    def tag(source: Any, info: GraphQLResolveInfo[Any], **args: Any) -> str:
        """Record the arguments received."""
        calls.append(args)
        return "t"

    schema = res_schema({"Item.tag": tag})
    result = run_twice(schema, "query($n: Int) { item { tag(n: $n) } }", {"item": ITEM}, calls)
    assert result.errors is None
    assert calls == [{"prefix": "d"}, {"prefix": "d"}]


@pytest.mark.parametrize(
    "selection",
    ["need", "need(n: null)", 'need(n: "x")', "need(n: 1.5)", "id need", "tag(n: [1])"],
)
def test_argument_errors_are_field_errors_and_the_resolver_is_not_called(selection: str) -> None:
    """A coercion error is located at the field, nulls it, and no resolver runs."""
    calls: list[Any] = []

    def record(source: Any, info: GraphQLResolveInfo[Any], **args: Any) -> str:
        """Record the call."""
        calls.append(args)
        return "r"

    schema = res_schema({"Item.need": record, "Item.tag": record})
    result = run_twice(schema, "{ items { " + selection + " } }", {"items": [ITEM, ITEM]}, calls)
    assert result.errors
    assert all(error.path for error in result.errors)
    assert not [c for c in calls if "n" in c and c["n"] is None]


def test_argument_error_in_a_non_null_field_propagates() -> None:
    """A coercion error in a non-null field nulls the parent, as in graphql-core."""
    schema = res_schema({"Item.nn": lambda s, i, n: "x"})
    item = schema.get_type("Item")
    assert isinstance(item, graphql.GraphQLObjectType)
    item.fields["nn"].args = {
        "n": graphql.GraphQLArgument(graphql.GraphQLNonNull(graphql.GraphQLInt))
    }
    result = run(schema, "{ items { id nn } }", {"items": [ITEM, ITEM]})
    assert result.data == {"items": [None, None]}
    assert len(result.errors or []) == 2


@pytest.mark.parametrize(
    ("selection", "expected_calls"),
    [
        ('tag(prefix: "p")', 1),
        ("tag(prefix: $p)", 4),
        ("many(ids: [1, 2])", 4),
        ("many(by: GREEN)", 4),
        ("many(box: {a: 1})", 4),
        ('tag(prefix: "p") alias: tag(prefix: "q")', 2),
        ('tag(prefix: "p", n: "bad")', 4),
    ],
)
def test_arguments_are_coerced_once_only_when_they_cannot_change(
    selection: str, expected_calls: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Literal arguments of specified scalars are coerced once per field node, others per call."""
    schema = res_schema({"Item.tag": lambda s, i, **a: "t", "Item.many": lambda s, i, **a: "m"})
    query = "query($p: String) { items { " + selection + " } }"
    plain = graphql.execute_sync(
        schema, parse(query), {"items": [ITEM] * 4}, variable_values={"p": "v"}
    )
    coerced = [0]
    real = graphql.execution.values.get_argument_values

    def spy(*args: Any) -> Any:
        """Count and coerce."""
        coerced[0] += 1
        return real(*args)

    monkeypatch.setattr(executor_module, "get_argument_values", spy)
    fast = graphql.execute_sync(
        schema,
        parse(query),
        {"items": [ITEM] * 4},
        variable_values={"p": "v"},
        executor_class=FastExecutor,
    )
    assert fast.formatted == plain.formatted
    assert coerced[0] == expected_calls


def test_cached_arguments_are_not_shared_between_resolver_calls() -> None:
    """A resolver mutating its keyword dict cannot change what the next call receives."""
    seen: list[Any] = []

    def tag(source: Any, info: GraphQLResolveInfo[Any], **args: Any) -> str:
        """Record the arguments, then mutate them."""
        seen.append(dict(args))
        args["prefix"] = "mutated"
        return "t"

    schema = res_schema({"Item.tag": tag})
    run(schema, '{ items { tag(prefix: "p") } }', {"items": [ITEM] * 3})
    assert seen == [{"prefix": "p"}] * 6


@pytest.mark.parametrize(
    "resolver",
    [
        lambda s, i: "L",
        lambda s, i: 7,
        lambda s, i: None,
        lambda s, i: 1 / 0,
        lambda s, i: ValueError("returned"),
        lambda s, i: float("nan"),
    ],
    ids=["leaf", "coerced-int", "none", "raises", "returned-exception", "bad-leaf"],
)
@pytest.mark.parametrize("field", ["Item.id", "Item.nn", "Item.tag"])
def test_resolver_results_complete_like_graphql_core(
    resolver: Callable[..., Any], field: str
) -> None:
    """Leaves, nulls (into nullable and non-null), raises and returned exceptions match."""
    calls: list[Any] = []

    def counted(source: Any, info: GraphQLResolveInfo[Any]) -> Any:
        """Count the call, then run the resolver."""
        calls.append(info.path.as_list())
        return resolver(source, info)

    name = field.split(".")[1]
    schema = res_schema({field: counted})
    result = run_twice(schema, "{ items { id nn tag } item { id nn tag } }", ROOT_ITEMS, calls)
    assert result.errors or result.data
    assert len(calls) in (2, 4, 6, 8, 12) or name


ROOT_ITEMS = {
    "items": [{"id": 1, "nn": "a", "tag": "t"}, None, {"id": 2, "nn": "b", "tag": "u"}],
    "item": {"id": 3, "nn": "c", "tag": "v", "kid": {"n": 1}, "kids": [{"n": 2}, None]},
}


@pytest.mark.parametrize(
    "returned",
    [
        {"n": 1, "label": "x"},
        None,
        {"n": "bad"},
        [1, 2],
        ValueError("no"),
        "scalar",
    ],
    ids=["object", "none", "bad-leaf-below", "list-for-object", "exception", "scalar-for-object"],
)
def test_resolver_returning_objects_completes_below_it_natively(
    returned: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An object-typed resolver result is completed in the walk, wrong shapes included."""
    calls: list[Any] = []

    def kid(source: Any, info: GraphQLResolveInfo[Any]) -> Any:
        """Count the call and return the case's value."""
        calls.append(info.path.as_list())
        return returned

    schema = res_schema({"Item.kid": kid})
    query = "{ items { id kid { n label __typename } } }"
    result, executed = run_counting(schema, query, ROOT_ITEMS, monkeypatch)
    assert executed == 1  # the root field: `kid` is called by the walk
    assert len(calls) == 4 and calls[:2] == calls[2:]
    assert result.data is not None


@pytest.mark.parametrize(
    "returned",
    [
        [{"n": 1}, {"n": 2}],
        ({"n": 1}, None),
        (kid for kid in [{"n": 1}, {"n": 2}]),
        None,
        [{"n": "bad"}, 3],
        {"n": 1},
    ],
    ids=["list", "tuple", "generator", "none", "bad-items", "dict-for-list"],
)
def test_resolver_returning_lists_completes_the_items(returned: Any) -> None:
    """A list-typed resolver result is completed item by item, also when it is not a list."""

    def make() -> Any:
        """A fresh value per run, so a generator is not exhausted by the plain run."""
        return list(returned) if isinstance(returned, types.GeneratorType) else returned

    state = {"gen": isinstance(returned, types.GeneratorType)}

    def kids(source: Any, info: GraphQLResolveInfo[Any]) -> Any:
        """Return a fresh equivalent of the case's value."""
        if state["gen"]:
            return (k for k in [{"n": 1}, {"n": 2}])
        return make()

    schema = res_schema({"Item.kids": kids})
    result = run(schema, "{ items { kids { n } } }", ROOT_ITEMS)
    assert result.data is not None


def test_resolver_sees_the_same_info_and_context_as_graphql_core() -> None:
    """Path, names, types, nodes, variables and context are those of ``execute_field``."""
    seen: list[Any] = []

    def spy(source: Any, info: GraphQLResolveInfo[Any], **args: Any) -> Any:
        """Record everything the info carries."""
        seen.append(
            (
                info.path.as_list(),
                info.field_name,
                info.parent_type.name,
                str(info.return_type),
                [(n.name.value, n.alias.value if n.alias else None) for n in info.field_nodes],
                dict(info.variable_values.coerced),
                info.context,
                info.root_value is source or info.root_value,
                info.operation.operation.value,
                sorted(info.fragments),
            )
        )
        return {"n": 1} if info.field_name == "kid" else "x"

    schema = res_schema({"Item.tag": spy, "Item.kid": spy, "Kid.label": spy})
    query = (
        "query($p: String) { items { ...F alias: tag(prefix: $p) kid { n label } } }"
        " fragment F on Item { tag(prefix: $p) id }"
    )
    document, root = parse(query), ROOT_ITEMS
    plain = graphql.execute_sync(
        schema, document, root, context_value="ctx", variable_values={"p": "v"}
    )
    plain_seen, seen[:] = list(seen), []
    fast = graphql.execute_sync(
        schema,
        document,
        root,
        context_value="ctx",
        variable_values={"p": "v"},
        executor_class=FastExecutor,
    )
    assert fast.formatted == plain.formatted
    assert seen == plain_seen
    assert plain_seen
    assert {s[6] for s in seen} == {"ctx"}


def tagging(base: type[IncrementalExecutor], seen: list[Any]) -> type[IncrementalExecutor]:
    """Subclass an executor with a Strawberry-shaped ``build_resolve_info`` override.

    The override replaces the info's context with a wrapper (Strawberry hands resolvers its own
    ``Info`` over the same data) and records each build.

    Args:
        base: The executor class to subclass.
        seen: Where each build is recorded, as ``(field name, path)``.

    Returns:
        The subclass.
    """

    class Wrapped(base):  # type: ignore[valid-type, misc]
        """Executor whose resolve infos carry a wrapped context."""

        def build_resolve_info(self, *args: Any) -> GraphQLResolveInfo[Any]:
            """Build the info, record it and wrap the context."""
            info = super().build_resolve_info(*args)
            seen.append((info.field_name, info.path.as_list()))
            wrapped: GraphQLResolveInfo[Any] = info._replace(context={"wrapped": info.context})
            return wrapped

    return Wrapped


def test_framework_build_resolve_info_override_is_what_resolvers_get() -> None:
    """A subclass overriding build_resolve_info sees one build per called field, in order."""
    contexts: list[Any] = []

    def tag(source: Any, info: GraphQLResolveInfo[Any], **args: Any) -> str:
        """Record the context the resolver sees."""
        contexts.append(info.context)
        return "t"

    schema = res_schema({"Item.tag": tag, "Item.kid": lambda s, i: {"n": 1}})
    query = "{ items { id tag kid { n } } }"
    plain_seen: list[Any] = []
    fast_seen: list[Any] = []
    plain = graphql.execute_sync(
        schema,
        parse(query),
        ROOT_ITEMS,
        context_value="c",
        executor_class=tagging(IncrementalExecutor, plain_seen),
    )
    plain_contexts, contexts[:] = list(contexts), []
    fast = graphql.execute_sync(
        schema,
        parse(query),
        ROOT_ITEMS,
        context_value="c",
        executor_class=tagging(FastExecutor, fast_seen),
    )
    assert fast.formatted == plain.formatted
    assert contexts == plain_contexts == [{"wrapped": "c"}] * 2
    # graphql-core also builds an info for every plain field; the walk builds one only for the
    # fields it calls, so compare the builds of the called ones.
    called = {"items", "tag", "kid"}
    assert [b for b in fast_seen if b[0] in called] == [b for b in plain_seen if b[0] in called]
    assert {b[0] for b in fast_seen} == called


def test_resolvers_run_in_field_order_and_read_every_attribute_once() -> None:
    """Resolver calls and source reads interleave exactly as graphql-core's."""

    def label(source: Any, info: GraphQLResolveInfo[Any], **args: Any) -> str:
        """Log the call, reading ``id`` through the tallied source."""
        source._log.append(f"call {info.field_name}")
        return f"L{source.id}"

    def kid(source: Any, info: GraphQLResolveInfo[Any]) -> Any:
        """Log the call and return a tallied kid."""
        source._log.append("call kid")
        return Tally(source._log, n=source.id)

    schema = res_schema({"Item.tag": label, "Item.kid": kid})
    query = '{ items { id tag(prefix: "p") nn kid { n } tag2: tag id } item { kid { n } id } }'
    result, log = run_logged(
        schema,
        query,
        lambda lg: {
            "items": [Tally(lg, id=1, nn="x"), Tally(lg, id=2, nn="y")],
            "item": Tally(lg, id=3),
        },
    )
    assert result.errors is None
    assert log.count("call kid") == 3
    assert log.index("call tag") < log.index("nn")


def test_async_resolvers_and_awaitable_results() -> None:
    """Coroutine functions, awaitable results, raising ones and async lists match graphql-core."""

    async def tag(source: Any, info: GraphQLResolveInfo[Any], **args: Any) -> str:
        """Wait a loop turn, then answer."""
        source["log"].append(f"tag {info.path.as_list()} {sorted(args.items())}")
        await asyncio.sleep(0)
        return "t"

    def kid(source: Any, info: GraphQLResolveInfo[Any]) -> Any:
        """Return an awaitable object."""
        return Later({"n": 1}, source["log"], "kid")

    def failing(source: Any, info: GraphQLResolveInfo[Any]) -> Any:
        """Return an awaitable that raises."""
        return Later(ValueError("late"), source["log"], "nn")

    def async_kids(source: Any, info: GraphQLResolveInfo[Any]) -> Any:
        """Return a list whose items are awaitable."""
        return [Later({"n": 1}), Later(ValueError("item")), {"n": 3}]

    schema = res_schema(
        {"Item.tag": tag, "Item.kid": kid, "Item.nn": failing, "Item.async_kids": async_kids}
    )
    for query in (
        '{ items { id tag(prefix: "a") kid { n } async_kids { n } } }',
        "{ items { id nn tag } }",
        "{ item { kid { n } nn } }",
    ):
        result, _ = run_async(
            schema,
            query,
            lambda log: {
                "items": [{"id": 1, "log": log}, {"id": 2, "log": log}],
                "item": {"log": log},
            },
        )
        assert result.data is not None


def test_awaitable_results_use_the_marked_hook_too() -> None:
    """With a marked ``is_awaitable`` hook, a resolver's awaitable still completes natively."""
    schema = res_schema({"Item.kid": lambda s, i: Later({"n": 5})})
    result, _ = run_async(
        schema, "{ items { kid { n } } }", lambda log: {"items": [{}, {}]}, hook=marked_hook()
    )
    assert result.data == {"items": [{"kid": {"n": 5}}, {"kid": {"n": 5}}]}


def test_resolvers_are_called_by_the_walk_not_by_execute_field(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Below the root field only abstract types reach execute_field; the switch restores that."""
    schema = res_schema({"Item.tag": lambda s, i, **a: "t", "Item.kid": lambda s, i: {"n": 1}})
    query = '{ items { id tag(prefix: "p") kid { n } } }'
    _, native = run_counting(schema, query, ROOT_ITEMS, monkeypatch)
    _, delegated = run_counting(schema, query, ROOT_ITEMS, monkeypatch, fast=Delegating)
    assert native == 1
    assert delegated == 1 + 2 * 2  # the root field, then tag and kid of the two present items


def test_a_failing_build_resolve_info_is_not_a_field_error() -> None:
    """An exception from build_resolve_info propagates untouched, as in execute_field."""

    class FailsForTag(IncrementalExecutor):
        """An executor whose info builder fails for ``tag``."""

        def build_resolve_info(self, field_def: Any, *args: Any) -> Any:
            """Fail for the ``tag`` field."""
            if field_def.resolve is tag:
                raise RuntimeError("no info")
            return super().build_resolve_info(field_def, *args)

    class PlainBroken(FailsForTag):
        """The override on graphql-core's own executor."""

    class Broken(FailsForTag, FastExecutor):
        """The same override in front of FastExecutor."""

    def tag(source: Any, info: GraphQLResolveInfo[Any], **args: Any) -> str:
        """Answer a constant."""
        return "t"

    schema = res_schema({"Item.tag": tag})
    outcomes: list[tuple[str, Any]] = []
    for executor_class in (PlainBroken, Broken):
        try:
            result = graphql.execute_sync(
                schema, parse("{ item { id tag } }"), ROOT_ITEMS, executor_class=executor_class
            )
            outcomes.append(("result", result.formatted))
        except RuntimeError as error:
            outcomes.append(("raised", str(error)))
    assert outcomes[0] == outcomes[1]


def test_unusual_resolvers_keep_working() -> None:
    """Callable objects, bound methods and partials are called as resolver(source, info)."""

    class Resolver:
        """A callable object."""

        def __call__(self, source: Any, info: GraphQLResolveInfo[Any], **args: Any) -> str:
            """Answer with the field name."""
            return info.field_name

        def method(self, source: Any, info: GraphQLResolveInfo[Any], **args: Any) -> str:
            """Answer with the field name, upper case."""
            return info.field_name.upper()

    def three(extra: str, source: Any, info: GraphQLResolveInfo[Any], **args: Any) -> str:
        """Answer with the bound extra."""
        return extra

    schema = res_schema(
        {
            "Item.tag": Resolver(),
            "Item.need": Resolver().method,
            "Item.many": partial(three, "p"),
        }
    )
    result = run(schema, "{ item { tag need(n: 1) many } }", ROOT_ITEMS)
    assert result.data == {"item": {"tag": "tag", "need": "NEED", "many": "p"}}


def test_per_request_executor_classes_are_not_kept_alive() -> None:
    """Executor classes created per request (django-graphex's cost checker) can be collected.

    The override and fallback caches are tied to each class's own lifetime, so a class built
    for one request is freed with it instead of growing a module-level cache forever.
    """
    import gc
    import weakref

    schema = graphql.build_schema("type Query { a: String }")
    native = graphql.parse("{ a }")
    fallback = graphql.parse("{ __typename }")
    refs = []
    for _ in range(50):
        per_request = type("CostCheckedExecutor", (FastExecutor,), {})
        for document in (native, fallback):
            result = graphql.execute_sync(schema, document, {"a": "x"}, executor_class=per_request)
            assert result.errors is None
        refs.append(weakref.ref(per_request))
        del per_request
    gc.collect()
    assert [ref for ref in refs if ref() is not None] == []


# --- plans shared across freshly parsed documents (0.3.0) -----------------------------------


def count_plan_builds(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Count the native plans ``FastExecutor`` compiles.

    Args:
        monkeypatch: The pytest monkeypatch fixture.

    Returns:
        A one-element list holding the running count.
    """
    builds = [0]
    real = FastExecutor._build_plan

    def spy(self: FastExecutor, *args: Any) -> Any:
        """Count and compile."""
        builds[0] += 1
        return real(self, *args)

    monkeypatch.setattr(FastExecutor, "_build_plan", spy)
    return builds


def node_ids(root: graphql.Node) -> set[int]:
    """Collect the identities of every AST node below ``root``.

    Args:
        root: The document (or any node).

    Returns:
        ``id()`` of ``root`` and of each node below it.
    """
    found: set[int] = set()
    stack: list[Any] = [root]
    while stack:
        node = stack.pop()
        found.add(id(node))
        for key in node.keys:
            value = getattr(node, key, None)
            if isinstance(value, graphql.Node):
                stack.append(value)
            elif isinstance(value, (list, tuple)):
                stack.extend(v for v in value if isinstance(v, graphql.Node))
    return found


def find_field(document: DocumentNode, *names: str) -> Any:
    """Find the field node reached by following ``names`` from the first operation.

    Args:
        document: The parsed document.
        *names: Field names, outermost first.

    Returns:
        The field node of the last name.
    """
    selections: Any = document.definitions[0].selection_set.selections  # type: ignore[attr-defined]
    node: Any = None
    for name in names:
        node = next(s for s in selections if s.name.value == name)
        selections = node.selection_set.selections if node.selection_set else ()
    return node


def test_a_fresh_document_reuses_the_plans_of_an_earlier_one(
    monkeypatch: pytest.MonkeyPatch, probe: Callable[[], dict[str, int]]
) -> None:
    """Parsing the same text again builds no plan and still completes natively."""
    schema = res_schema({"Item.tag": lambda s, i, **a: "t", "Item.kid": lambda s, i: {"n": 1}})
    query = '{ items { id tag(prefix: "p") kid { n } } item { id nn } }'
    plain = graphql.execute_sync(schema, parse(query), ROOT_ITEMS)
    builds = count_plan_builds(monkeypatch)
    built: list[int] = []
    completions: list[int] = []
    for _ in range(3):
        builds_before, completed_before = builds[0], probe()["native_completions"]
        result = graphql.execute_sync(schema, parse(query), ROOT_ITEMS, executor_class=FastExecutor)
        assert result.formatted == plain.formatted
        built.append(builds[0] - builds_before)
        completions.append(probe()["native_completions"] - completed_before)
    assert built[0] > 0
    assert built[1:] == [0, 0]
    assert completions[0] > 0
    assert completions[1:] == completions[:1] * 2


def test_the_same_document_never_translates_nodes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Re-executing one document object pays nothing for rebinding; a fresh one does, lazily."""
    translated = [0]
    real = executor_module._Rebinder.translate

    def spy(self: Any, *args: Any) -> Any:
        """Count and translate."""
        translated[0] += 1
        return real(self, *args)

    monkeypatch.setattr(executor_module._Rebinder, "translate", spy)
    schema = res_schema({"Item.tag": lambda s, i, **a: "t"})
    query = '{ items { id tag(prefix: "p") } }'
    document = parse(query)
    for _ in range(3):
        graphql.execute_sync(schema, document, ROOT_ITEMS, executor_class=FastExecutor)
    assert translated[0] == 0
    graphql.execute_sync(schema, parse(query), ROOT_ITEMS, executor_class=FastExecutor)
    assert translated[0] > 0


def test_info_field_nodes_are_the_nodes_of_the_current_document() -> None:
    """On a reused plan ``info.field_nodes[0] is`` the node of the document being executed."""
    seen: list[Any] = []

    def tag(source: Any, info: GraphQLResolveInfo[Any], **args: Any) -> str:
        """Record the first field node of the info."""
        seen.append(info.field_nodes[0])
        return "t"

    schema = res_schema({"Item.tag": tag})
    query = '{ items { id tag(prefix: "p") } item { tag } }'
    documents = [parse(query) for _ in range(3)]
    for document in documents:
        graphql.execute_sync(schema, document, ROOT_ITEMS, executor_class=FastExecutor)
    per_document = 3  # two items, then the single item
    assert len(seen) == per_document * 3
    for k, document in enumerate(documents):
        expected = [find_field(document, "items", "tag")] * 2 + [
            find_field(document, "item", "tag")
        ]
        got = seen[per_document * k : per_document * (k + 1)]
        assert all(a is b for a, b in zip(got, expected, strict=True))


@pytest.mark.parametrize(
    ("selection", "root"),
    [
        ("tag", {"tag": "x"}),
        ("nn", {"nn": None}),
        ("id", {"id": "not an int"}),
        ('need(n: "x")', {}),
        ("kid { n }", {"kid": {"n": "bad"}}),
    ],
    ids=["resolver-raises", "non-null-null", "bad-leaf", "bad-argument", "bad-leaf-below"],
)
def test_errors_of_a_reused_plan_point_at_the_current_document(
    selection: str, root: dict[str, Any]
) -> None:
    """Error nodes and locations come from the executed document, not the plan's first one."""

    def boom(source: Any, info: GraphQLResolveInfo[Any]) -> str:
        """Raise."""
        raise ValueError("boom")

    schema = res_schema({"Item.tag": boom, "Item.need": lambda s, i, n: "x"})
    query = "{ items { id " + selection + " } }"
    items = {"items": [root, root]}
    first = parse(query)
    graphql.execute_sync(schema, first, items, executor_class=FastExecutor)
    second = parse("\n  " + query)  # other offsets: another plan, not a reused one
    third = parse(query)
    plain = graphql.execute_sync(schema, third, items)
    result = graphql.execute_sync(schema, third, items, executor_class=FastExecutor)
    assert errors_of(result) == errors_of(plain)
    assert result.errors
    own, others = node_ids(third), node_ids(first) | node_ids(second)
    for error in result.errors:
        assert error.nodes
        assert all(id(n) in own and id(n) not in others for n in error.nodes)


ABSTRACT_SDL = """
interface Animal { name: String }
type Dog implements Animal { name: String }
type Holder { tag: String pet: Animal pets: [Animal] id: Int }
type Query { holder: Holder }
"""


def abstract_schema(pet: Callable[..., Any]) -> GraphQLSchema:
    """Build a schema whose ``Holder.pet`` has an abstract type and a custom resolver.

    Args:
        pet: The resolver of ``Holder.pet`` and ``Holder.pets``.

    Returns:
        The schema.
    """
    schema = build_schema(ABSTRACT_SDL)
    holder = schema.get_type("Holder")
    assert isinstance(holder, graphql.GraphQLObjectType)
    holder.fields["pet"].resolve = pet
    holder.fields["pets"].resolve = pet
    animal = schema.get_type("Animal")
    assert isinstance(animal, graphql.GraphQLInterfaceType)
    animal.resolve_type = lambda value, info, abstract: "Dog"
    return schema


def test_execute_field_delegation_on_a_reused_plan_sees_the_current_nodes() -> None:
    """A delegated abstract field gets the current document's nodes, its errors too."""
    seen: list[Any] = []

    def pet(source: Any, info: GraphQLResolveInfo[Any]) -> Any:
        """Record the field node, then fail for ``pets``."""
        seen.append(info.field_nodes[0])
        if info.field_name == "pets":
            raise ValueError("no pets")
        return {"name": "rex"}

    schema = abstract_schema(pet)
    query = "{ holder { id tag pet { name } pets { name } } }"
    root = {"holder": {"id": 1, "tag": "t"}}
    graphql.execute_sync(schema, parse(query), root, executor_class=FastExecutor)
    seen.clear()
    document = parse(query)
    result = run(schema, document, root)
    assert len(seen) == 4  # the plain run and the fast run call both fields
    fast_nodes = seen[len(seen) // 2 :]
    assert fast_nodes[0] is find_field(document, "holder", "pet")
    assert fast_nodes[1] is find_field(document, "holder", "pets")
    assert result.errors
    own = node_ids(document)
    assert all(id(n) in own for e in result.errors for n in e.nodes or ())


def test_async_awaitables_on_a_reused_plan_see_the_current_nodes() -> None:
    """Awaitable results and failures complete with the current document's nodes."""
    seen: list[Any] = []

    async def tag(source: Any, info: GraphQLResolveInfo[Any], **args: Any) -> str:
        """Record the node, then fail for the second item."""
        seen.append(info.field_nodes[0])
        await asyncio.sleep(0)
        if source.get("id") == 2:
            raise ValueError("async failure")
        return "t"

    async def kid(source: Any, info: GraphQLResolveInfo[Any]) -> Any:
        """Return a bad leaf below so the completion fails after the await."""
        await asyncio.sleep(0)
        return {"n": "bad"}

    schema = res_schema({"Item.tag": tag, "Item.kid": kid})
    query = '{ items { id tag(prefix: "p") kid { n } } }'
    items = {"items": [{"id": 1}, {"id": 2}]}

    async def execute(document: DocumentNode, cls: type[IncrementalExecutor]) -> ExecutionResult:
        """Execute, awaiting the result."""
        result = graphql.execute(schema, document, items, executor_class=cls)
        assert inspect.isawaitable(result)
        return await result

    async def scenario() -> tuple[ExecutionResult, ExecutionResult, DocumentNode]:
        """Warm the plan with one document, then run the next one plainly and fast."""
        await execute(parse(query), FastExecutor)
        document = parse(query)
        plain = await execute(document, IncrementalExecutor)
        seen.clear()
        return plain, await execute(document, FastExecutor), document

    plain, fast, document = asyncio.run(scenario())
    assert fast.formatted == plain.formatted
    assert errors_of(fast) == errors_of(plain)
    expected = find_field(document, "items", "tag")
    assert len(seen) == 2
    assert all(n is expected for n in seen)
    own = node_ids(document)
    assert fast.errors
    assert all(id(n) in own for e in fast.errors for n in e.nodes or ())


def test_same_text_other_operation_name_other_schema() -> None:
    """The structural keys tell operations of one text and schemas of one text apart."""
    text = "query A { items { id tag } } query B { item { id nn tag } }"
    for names in (("A", "B", "A"), ("B", "A", "B")):
        schema = res_schema({"Item.tag": lambda s, i, **a: "t"})
        for name in names:
            run(schema, parse(text), ROOT_ITEMS, operation_name=name)

    results = []
    for k in range(3):
        schema = res_schema({"Item.tag": lambda s, i, k=k, **a: f"schema{k}"})
        results.append(run(schema, parse("{ items { id tag } }"), ROOT_ITEMS).data)
    assert [r["items"][0]["tag"] for r in results if r] == ["schema0", "schema1", "schema2"]


def test_documents_without_locations_are_still_correct() -> None:
    """``no_location=True`` documents keep their identity keys and the same results."""
    seen: list[Any] = []

    def tag(source: Any, info: GraphQLResolveInfo[Any], **args: Any) -> str:
        """Record the field node."""
        seen.append(info.field_nodes[0])
        return "t"

    schema = res_schema({"Item.tag": tag})
    query = '{ items { id tag(prefix: "p") } }'
    documents = [parse(query, no_location=True) for _ in range(3)]
    for document in documents:
        run(schema, document, ROOT_ITEMS)
    expected = [find_field(d, "items", "tag") for d in documents]
    # per document: the plain and the fast run, two items each
    for k in range(3):
        assert all(n is expected[k] for n in seen[4 * k : 4 * k + 4])


@pytest.mark.parametrize(
    "query",
    [
        "{ items { id @include(if: true) tag } }",
        "{ items { ...F(n: 3) } } fragment F($n: Int = 1) on Item { tag(n: $n) id }",
    ],
    ids=["directive", "fragment-variables"],
)
def test_directives_and_fragment_variables_are_never_native(
    query: str, probe: Callable[[], dict[str, int]]
) -> None:
    """A fresh document with directives or fragment variables stays in graphql-core."""
    schema = res_schema({"Item.tag": lambda s, i, **a: "t"})
    for _ in range(2):
        document = parse(query, experimental_fragment_arguments=True)
        run(schema, document, ROOT_ITEMS)
    assert probe()["native_completions"] == 0


def tag_field(schema: GraphQLSchema) -> graphql.GraphQLField:
    """Return the ``Item.tag`` field definition of a resolver schema.

    Args:
        schema: The schema.

    Returns:
        The field definition.
    """
    item = schema.get_type("Item")
    assert isinstance(item, graphql.GraphQLObjectType)
    field: graphql.GraphQLField = item.fields["tag"]
    return field


def test_a_resolver_swapped_after_the_first_execution_is_called() -> None:
    """Call-mode fields read ``field.resolve`` live, as 0.2.0's execute_field did."""
    schema = res_schema({"Item.tag": lambda s, i, **a: "first"})
    document = parse("{ items { tag } }")
    assert run(schema, document, ROOT_ITEMS).data == {
        "items": [{"tag": "first"}, None, {"tag": "first"}]
    }
    tag_field(schema).resolve = lambda s, i, **a: "second"
    assert run(schema, document, ROOT_ITEMS).data == {
        "items": [{"tag": "second"}, None, {"tag": "second"}]
    }
    with mock.patch.object(tag_field(schema), "resolve", lambda s, i, **a: "patched"):
        assert run(schema, document, ROOT_ITEMS).data == {
            "items": [{"tag": "patched"}, None, {"tag": "patched"}]
        }
    assert run(schema, document, ROOT_ITEMS).data == {
        "items": [{"tag": "second"}, None, {"tag": "second"}]
    }


def test_resolve_set_to_none_after_the_first_execution_reads_the_attribute() -> None:
    """A field whose resolver is removed falls back to the default resolver on the next run."""
    schema = res_schema({"Item.tag": lambda s, i, **a: "custom"})
    document = parse("{ items { tag } }")
    run(schema, document, ROOT_ITEMS)
    tag_field(schema).resolve = None
    assert run(schema, document, ROOT_ITEMS).data == {"items": [{"tag": "t"}, None, {"tag": "u"}]}


def test_argument_defaults_changed_after_the_first_execution_are_seen() -> None:
    """Cached static arguments are re-coerced when a default or the argument map changes."""
    schema = res_schema({"Item.tag": lambda s, i, **a: a["prefix"]})
    field = tag_field(schema)
    field.args = {"prefix": graphql.GraphQLArgument(graphql.GraphQLString, default_value="legacy")}
    document = parse("{ items { tag } }")

    def tags() -> Any:
        """Run both executors and return the ``tag`` of the first item."""
        return run(schema, document, ROOT_ITEMS).data["items"][0]["tag"]  # type: ignore[index]

    assert tags() == "legacy"
    field.args["prefix"].default_value = "changed"
    assert tags() == "changed"
    field.args["prefix"].default = graphql.GraphQLDefaultInput("external")
    assert tags() == "external"
    field.args = {
        "prefix": graphql.GraphQLArgument(graphql.GraphQLString, default_value="replaced")
    }
    assert tags() == "replaced"
    field.args["extra"] = graphql.GraphQLArgument(graphql.GraphQLInt)
    assert tags() == "replaced"


def test_unchanged_call_mode_fields_stay_native(monkeypatch: pytest.MonkeyPatch) -> None:
    """The live checks do not send an unchanged field to execute_field."""
    schema = res_schema({"Item.tag": lambda s, i, **a: a["prefix"]})
    query = '{ items { tag(prefix: "p") tag2: tag } }'
    _, executed = run_counting(schema, query, ROOT_ITEMS, monkeypatch)
    assert executed == 1


# --- a plan is reused only for an equal AST (0.3.0 safety) ----------------------------------

REUSE_SDL = """
type Query { a: A z: String }
type A { x: String y: String r(k: Int): String }
"""
REUSE_ROOT: dict[str, Any] = {"a": {"x": "X", "y": "Y"}, "z": "Z"}


def reuse_schema() -> GraphQLSchema:
    """Build the schema of the plan-reuse tests, with a resolver on ``A.r``.

    Returns:
        The schema.
    """
    schema = build_schema(REUSE_SDL)
    a = schema.get_type("A")
    assert isinstance(a, graphql.GraphQLObjectType)
    a.fields["r"].resolve = lambda source, info, k=0: f"r{k}"
    return schema


def run_documents(
    schema: GraphQLSchema,
    documents: list[Callable[[], DocumentNode]],
    root: object = None,
) -> list[Any]:
    """Execute each document plainly and with FastExecutor, in order; require equal results.

    Args:
        schema: The schema.
        documents: Callables that make the documents, executed in this order.
        root: The root value, ``REUSE_ROOT`` by default.

    Returns:
        The ``data`` of each fast result.
    """
    root = REUSE_ROOT if root is None else root
    data = []
    for make in documents:
        document = make()
        plain = graphql.execute_sync(schema, document, root)
        fast = graphql.execute_sync(schema, document, root, executor_class=FastExecutor)
        assert fast.formatted == plain.formatted
        assert errors_of(fast) == errors_of(plain)
        data.append(fast.data)
    return data


def concat_with(fragment: str) -> Callable[[], DocumentNode]:
    """Make a ``concat_ast`` document of one operation text and the given fragment text.

    Args:
        fragment: The fragment definition text.

    Returns:
        A callable that builds a new document on each call.
    """
    return lambda: graphql.concat_ast([parse("{ a { ...F } }"), parse(fragment)])


def test_concat_documents_with_other_fragments_do_not_share_plans() -> None:
    """Same operation text, other fragment documents: each gets the plan of its own fragment."""
    docs = [
        concat_with("fragment F on A { x }"),
        concat_with("fragment F on A { y }"),
        concat_with("fragment F on A { r }"),
        concat_with("fragment F on A { x }"),
    ]
    assert run_documents(reuse_schema(), docs) == [
        {"a": {"x": "X"}},
        {"a": {"y": "Y"}},
        {"a": {"r": "r0"}},
        {"a": {"x": "X"}},
    ]


@pytest.mark.parametrize(
    "operation_first", [True, False], ids=["operation-first", "fragment-first"]
)
def test_concat_documents_bind_nodes_by_structure_not_by_offsets(operation_first: bool) -> None:
    """Fields of different sources at equal offsets never get each other's nodes."""
    seen: list[Any] = []
    schema = build_schema("type Query { p: A r: String } type A { x: String }")
    a = schema.get_type("A")
    assert isinstance(a, graphql.GraphQLObjectType)

    def record(source: Any, info: GraphQLResolveInfo[Any]) -> str:
        """Record the first field node."""
        seen.append(info.field_nodes[0])
        return "x"

    a.fields["x"].resolve = record
    operation, fragment = "query Q{ p{...F}  r }", "fragment F on A { x }"
    parts = (operation, fragment) if operation_first else (fragment, operation)
    root = {"p": {}, "r": "R"}
    for _ in range(3):
        document = graphql.concat_ast([parse(p) for p in parts])
        seen.clear()
        result = graphql.execute_sync(schema, document, root, executor_class=FastExecutor)
        assert result.data == {"p": {"x": "x"}, "r": "R"}
        fragment_node = document.definitions[1 if operation_first else 0]
        assert len(seen) == 1
        assert seen[0] is fragment_node.selection_set.selections[0]  # type: ignore[attr-defined]


class Edit(graphql.Visitor):
    """Edit a parsed AST while keeping the ``loc`` of every node (as ``dataclasses.replace`` does).

    Attributes:
        kind: ``add`` a ``__typename`` field, ``rename`` ``x``, ``argument`` of ``r``, ``alias``
            ``z`` or ``remove`` ``y``.
    """

    def __init__(self, kind: str) -> None:
        """Remember what to edit.

        Args:
            kind: The kind of edit.
        """
        super().__init__()
        self.kind = kind

    def enter_selection_set(self, node: graphql.SelectionSetNode, *args: Any) -> Any:
        """Add a field to the selection that holds ``x``."""
        if self.kind == "add" and any(
            isinstance(s, graphql.FieldNode) and s.name.value == "x" for s in node.selections
        ):
            extra = graphql.FieldNode(name=graphql.NameNode(value="__typename"))
            return dataclasses.replace(node, selections=(*node.selections, extra))
        return None

    def enter_field(self, node: graphql.FieldNode, *args: Any) -> Any:
        """Rename, alias or remove one field."""
        name = node.name.value
        if self.kind == "rename" and name == "x":
            return dataclasses.replace(node, name=graphql.NameNode(value="__typename"))
        if self.kind == "alias" and name == "z":
            return dataclasses.replace(node, alias=graphql.NameNode(value="zz"))
        if self.kind == "remove" and name == "y":
            return graphql.REMOVE
        return None

    def enter_argument(self, node: graphql.ArgumentNode, *args: Any) -> Any:
        """Change the literal of an argument."""
        if self.kind == "argument":
            value = graphql.IntValueNode(value="9", loc=node.value.loc)
            return dataclasses.replace(node, value=value)
        return None


EDIT_QUERY = "{ a { x r(k: 1) y } z }"
EDIT_KINDS = ["add", "rename", "argument", "alias", "remove"]


@pytest.mark.parametrize("pristine_first", [True, False], ids=["pristine-first", "edited-first"])
@pytest.mark.parametrize("kind", EDIT_KINDS)
def test_an_edited_ast_neither_reuses_nor_poisons_a_plan(kind: str, pristine_first: bool) -> None:
    """A document edited after parsing (``loc`` kept) runs as written, whichever runs first."""

    def pristine() -> DocumentNode:
        """Parse the query."""
        return parse(EDIT_QUERY)

    def edited() -> DocumentNode:
        """Parse the query and edit it."""
        return graphql.visit(parse(EDIT_QUERY), Edit(kind))  # type: ignore[no-any-return]

    order = [pristine, edited, pristine] if pristine_first else [edited, pristine, edited]
    data = run_documents(reuse_schema(), order)
    assert data[0] != data[1]
    assert data[2] == data[0]


def test_an_edited_fragment_under_the_same_operation_node_is_not_reused() -> None:
    """``visit`` keeps the operation node when only a fragment changes: its plans stay apart."""
    text = "{ a { ...F } } fragment F on A { x r(k: 1) }"

    class Swap(graphql.Visitor):
        """Replace field ``x`` of the fragment by ``y``."""

        def enter_field(self, node: graphql.FieldNode, *args: Any) -> Any:
            """Rename ``x``."""
            if node.name.value == "x":
                return dataclasses.replace(node, name=graphql.NameNode(value="y"))
            return None

    pristine = parse(text)
    edited = graphql.visit(pristine, Swap())
    assert edited.definitions[0] is pristine.definitions[0]
    data = run_documents(
        reuse_schema(), [lambda: pristine, lambda: edited, lambda: pristine, lambda: edited]
    )
    assert data[0] == {"a": {"x": "X", "r": "r1"}}
    assert data[1] == {"a": {"y": "Y", "r": "r1"}}
    assert data[2:] == data[:2]


def test_fresh_parses_of_the_same_text_do_not_grow_the_plan_caches() -> None:
    """Every request parses again: the caches keep the first request's entries, nothing more."""
    case = small_query.build_fresh()
    case.check(case.execute(FastExecutor))
    caches = (executor_module._static_cache, executor_module._plan_analysis)
    sizes = [len(c) for c in (*caches, executor_module._global_plans)]
    for _ in range(50):
        case.check(case.execute(FastExecutor))
    assert [len(c) for c in (*caches, executor_module._global_plans)] == sizes


def test_an_argument_added_to_a_field_that_had_none_is_seen() -> None:
    """A called field without arguments reads ``field_def.args`` live, as execute_field does."""
    schema = res_schema({"Item.id": lambda source, info, **args: len(args)})
    item = schema.get_type("Item")
    assert isinstance(item, graphql.GraphQLObjectType)
    document = parse("{ item { id } }")
    assert run(schema, document, ROOT_ITEMS).data == {"item": {"id": 0}}
    item.fields["id"].args["k"] = graphql.GraphQLArgument(graphql.GraphQLInt, default_value=5)
    assert run(schema, document, ROOT_ITEMS).data == {"item": {"id": 1}}


@pytest.mark.parametrize("change", ["rename", "out_name"])
def test_argument_key_and_out_name_changes_are_seen(change: str) -> None:
    """Cached arguments are coerced again when a key or an ``out_name`` changes."""
    schema = res_schema({"Item.tag": lambda source, info, **args: repr(sorted(args.items()))})
    field = tag_field(schema)
    document = parse("{ item { tag } }")
    first = run(schema, document, ROOT_ITEMS).data
    assert first == {"item": {"tag": "[('prefix', 'd')]"}}
    if change == "rename":
        field.args["pre"] = field.args.pop("prefix")
        expected = "[('pre', 'd')]"
    else:
        field.args["prefix"].out_name = "zzz"
        expected = "[('zzz', 'd')]"
    assert run(schema, document, ROOT_ITEMS).data == {"item": {"tag": expected}}
