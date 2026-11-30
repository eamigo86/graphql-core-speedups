"""Differential test: ``FastExecutor`` must give graphql-core's exact result on arbitrary data.

Hypothesis draws the nullability of every schema slot, which fields have a custom resolver, a
plain *description* of the data (about 80 % valid values, 20 % invalid or edge ones) and a query.
``materialize`` turns the description into fresh Python objects for each executor, so generators
and call-counting resolvers are never shared between the two runs. Every attribute and
``Mapping.get`` read of a described object and every call of a custom resolver is logged, so the
two runs must also read and resolve exactly the same things in the same order. A custom resolver
reads the field like ``default_field_resolver`` and raises when the value is an exception, so
objects mix native and called fields. Resolver fields also declare arguments (``tag`` with a
default, ``n``) and one query passes literal ones, some of them invalid, so argument coercion,
its errors and the arguments each resolver receives are compared too.

The async test runs ``graphql.execute`` on the same kind of data where some values are awaitables
(settling at once or after a loop turn, or raising) and custom resolvers may be ``async def``,
with graphql-core's own ``is_awaitable`` and with a marked hook. How often an ``is_awaitable``
hook is called is not compared: graphql-core also asks about values the native walk skips.

Some fields get a *marked* attribute resolver (``__graphql_speedups__ = ("attr", name, mode)``,
in both modes, as a function or a ``functools.partial``): the plain run executes the very same
function that the fast run replaces with a native read. Some object types get an ``is_type_of``
that answers True, False or None, or raises (and, in the async test, returns awaitables); every
call is logged with its response path, so the call counts must match graphql-core's.
"""

from __future__ import annotations

import asyncio
import copy
import inspect
import json
import os
from collections.abc import Generator, Iterator, Mapping
from dataclasses import make_dataclass, replace
from decimal import Decimal
from functools import cache, lru_cache, partial
from types import SimpleNamespace
from typing import Any

import pytest
from graphql import (
    REMOVE,
    DocumentNode,
    FieldNode,
    GraphQLArgument,
    GraphQLInt,
    GraphQLResolveInfo,
    GraphQLSchema,
    GraphQLString,
    NameNode,
    SelectionSetNode,
    Visitor,
    build_schema,
    default_field_resolver,
    execute,
    execute_sync,
    parse,
    visit,
)
from graphql.pyutils import is_awaitable
from graphql_core_speedups import FastExecutor
from hypothesis import event, example, given, settings
from hypothesis import strategies as st

from bench import large_response, small_query
from tests.upstream import native_probe

settings.register_profile("default", max_examples=300, deadline=None)
settings.register_profile("ci", max_examples=2000, deadline=None)
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "default"))

Desc = tuple[Any, ...]

# type -> [(field, type)]; "[T]" is a list, a lowercase-free name that is a key here is an object.
SHAPE: dict[str, list[tuple[str, str]]] = {
    "Query": [("people", "[Person]"), ("person", "Person")],
    "Person": [
        ("id", "ID"),
        ("name", "String"),
        ("lastname", "String"),
        ("age", "Int"),
        ("address", "Address"),
        ("job", "Job"),
        ("partner", "Partner"),
        ("pets", "[Pet]"),
        ("school", "School"),
    ],
    "Address": [("street", "String"), ("number", "Int")],
    "Job": [("id", "ID"), ("org_name", "String")],
    "Partner": [("id", "ID"), ("name", "String")],
    "Pet": [("name", "String"), ("type", "PetType")],
    "School": [("id", "ID"), ("name", "String")],
}
N_FLAGS = sum(2 if ftype.startswith("[") else 1 for fs in SHAPE.values() for _, ftype in fs)
ALL_NON_NULL = (True,) * N_FLAGS
PET_TYPES = ("DOG", "CAT", "BIRD")

FIELDS = [(tname, fname) for tname, fs in SHAPE.items() for fname, _ in fs]

ALIASED = (
    "{ people { ...P } me: person { who: name __typename ...P } __typename }"
    " fragment P on Person { id name nick: name age address { street number __typename }"
    " job { id org_name } partner { id name } pets { name kind: type __typename }"
    " school { id name } __typename }"
)
# Arguments on many fields: valid ones, an invalid one (``n: "oops"``) and ones the fields that
# have no custom resolver do not declare (those are handed to graphql-core).
WITH_ARGS = (
    '{ people { ...P } me: person { who: name(tag: "x", n: 1) __typename ...P } __typename }'
    ' fragment P on Person { id name(n: 2) bad: name(n: "oops") nick: name(tag: "t")'
    ' age(tag: "a") address { street(n: 3) number } job { id(tag: "j") org_name }'
    ' partner { id name(tag: "p", n: 4) } pets { name(n: 5) kind: type(tag: "k") __typename }'
    " school { id name } __typename }"
)
QUERIES = (large_response.QUERY, small_query.QUERY, ALIASED, WITH_ARGS)
ARGS_DOC = QUERIES.index(WITH_ARGS)
DOCS = [parse(q) for q in QUERIES]
# The same operations with error propagation disabled (graphql-core reads the flag only there).
NO_PROPAGATION_QUERIES = tuple("query @experimental_disableErrorPropagation " + q for q in QUERIES)
DOCS_NO_PROPAGATION = [parse(q) for q in NO_PROPAGATION_QUERIES]


def fresh_document(doc_index: int, propagate: bool) -> DocumentNode:
    """Parse a query text again, as a web framework does for every request.

    Plans built from the module's documents (or from an earlier fresh parse) are shared with
    the new document object through the structural cache keys, so a run with it checks that
    nothing of the old document leaks into the result, errors and their locations included.

    Args:
        doc_index: Index of the query in ``QUERIES``.
        propagate: Whether to take the text with error propagation enabled.

    Returns:
        A new document with the text of ``DOCS[doc_index]`` (or its no-propagation twin).
    """
    return parse((QUERIES if propagate else NO_PROPAGATION_QUERIES)[doc_index])


class _Edit(Visitor):
    """Edit the first selection of a parsed document, keeping the ``loc`` of every node."""

    def __init__(self, kind: int) -> None:
        """Choose the edit.

        Args:
            kind: 0 adds a ``__typename`` field, 1 renames the first field, 2 removes it.
        """
        super().__init__()
        self.kind, self.done = kind, False

    def enter_selection_set(self, node: SelectionSetNode, *args: Any) -> Any:
        """Append ``__typename`` to the first selection set."""
        if self.kind or self.done:
            return None
        self.done = True
        extra = FieldNode(name=NameNode(value="__typename"))
        return replace(node, selections=(*node.selections, extra))

    def enter_field(self, node: FieldNode, *args: Any) -> Any:
        """Rename or remove the first field."""
        if self.kind == 0 or self.done:
            return None
        self.done = True
        if self.kind == 2:
            return REMOVE
        return replace(node, name=NameNode(value="__typename"), arguments=())


def edited_document(doc_index: int, propagate: bool) -> DocumentNode:
    """Parse a query text and edit the AST while keeping its locations.

    The plans of the unedited text must not be reused for it, and it must not replace them.

    Args:
        doc_index: Index of the query in ``QUERIES``.
        propagate: Whether to take the text with error propagation enabled.

    Returns:
        The edited document: a field added, renamed or removed, by ``doc_index``.
    """
    return visit(fresh_document(doc_index, propagate), _Edit(doc_index % 3))  # type: ignore[no-any-return]


def sdl_for(flags: tuple[bool, ...], custom: bool = False) -> str:
    """Build the schema SDL; each flag makes the next slot (list item, list, field) non-null.

    Args:
        flags: One flag per slot, in ``SHAPE`` order.
        custom: Whether ``Partner.name`` is the custom scalar ``Slug``.

    Returns:
        The SDL text.
    """
    nn = iter(flags)
    types = []
    for tname, fields in SHAPE.items():
        body = []
        for fname, ftype in fields:
            if ftype.startswith("["):
                ftype = f"[{ftype[1:-1]}{'!' if next(nn) else ''}]"
            if custom and (tname, fname) == ("Partner", "name"):
                ftype = "Slug"
            body.append(f"{fname}: {ftype}{'!' if next(nn) else ''}")
        types.append(f"type {tname} {{ {' '.join(body)} }}")
    return "scalar Slug\nenum PetType { DOG CAT BIRD }\n" + "\n".join(types)


def _slug(value: Any) -> Any:
    """Coerce a ``Slug``: upper-case strings, return None for True, raise for anything else."""
    if isinstance(value, str):
        return value.upper()
    if value is True:
        return None
    raise ValueError("not a slug")


def _pet_type(value: Any) -> Any:
    """Coerce a ``PetType`` the way the stock enum would, for strings only."""
    if value in PET_TYPES:
        return value
    if value == 3:
        return None
    raise ValueError("not a pet type")


_LOG: list[list[str]] = [[]]  # the log of the run in progress, for the custom resolvers


def _resolver(mode: str) -> Any:
    """Build a custom resolver: read like the default one, log the call, raise exceptions.

    The log line carries the response path, the arguments received and the parent type and
    field name of the info.

    Args:
        mode: ``"sync"`` for a plain function, ``"async"`` for a coroutine function that awaits
            nothing and ``"sleep"`` for one that waits a loop turn before returning.

    Returns:
        The resolver function.
    """

    def resolve(source: Any, info: GraphQLResolveInfo[Any], **args: Any) -> Any:
        """Read the field, record the call and raise the value if it is an exception."""
        value = default_field_resolver(source, info)
        path = ".".join(map(str, info.path.as_list()))
        _LOG[0].append(f"resolve {path} {sorted(args.items())} {info.parent_type.name}")
        if isinstance(value, Exception):
            raise value
        return value

    if mode == "sync":
        return resolve

    async def resolve_async(source: Any, info: GraphQLResolveInfo[Any], **args: Any) -> Any:
        """Run ``resolve`` in a coroutine, after a loop turn in ``"sleep"`` mode."""
        value = resolve(source, info, **args)
        if mode == "sleep":
            await asyncio.sleep(0)
        # An async function returns a settled value, not an awaitable (its text form would
        # carry an address); the awaitable is awaited, as an ``await`` in the body would.
        return await value if isinstance(value, _Awaited) else value

    return resolve_async


MARK_KINDS = ("none", "strict", "none-partial", "strict-partial")
# ``checks`` are (type, behaviour); the async ones return awaitables.
SYNC_BEHAVIOURS = ("true", "false", "none", "raise")
ASYNC_BEHAVIOURS = ("aw-true", "aw-false", "aw-raise", "sleep-true", "sleep-false")
CHECKED_TYPES = [t for t in SHAPE if t != "Query"]


def _read_attr(name: str, strict: bool, source: Any) -> Any:
    """Read an attribute the way the two marker modes promise.

    Args:
        name: The attribute (or dict key).
        strict: ``getattr`` with no default for every root (True), else ``dict.get`` for dicts
            and ``getattr(..., None)`` for the rest.
        source: The parent value.

    Returns:
        The value; a callable value is returned, never called.
    """
    if strict:
        return getattr(source, name)
    if isinstance(source, dict):
        return source.get(name)
    return getattr(source, name, None)


def _marked_resolver(name: str, kind: str) -> Any:
    """Build a marked attribute resolver, as a function or a ``functools.partial``.

    Args:
        name: The attribute read.
        kind: One of ``MARK_KINDS``.

    Returns:
        The resolver, carrying ``("attr", name, mode)``. It logs nothing: the fast run does not
        call it, so reads are the only trace and they must match.
    """
    strict = kind.startswith("strict")
    resolve: Any
    if kind.endswith("partial"):
        resolve = partial(_read_attr_for_partial, name, strict)
    else:

        def resolve(source: Any, info: GraphQLResolveInfo[Any], **_: Any) -> Any:
            """Read the attribute."""
            return _read_attr(name, strict, source)

    resolve.__graphql_speedups__ = (
        "attr",
        name,
        "getattr_strict" if strict else "dict_or_getattr_none",
    )
    return resolve


def _read_attr_for_partial(name: str, strict: bool, source: Any, info: Any, **_: Any) -> Any:
    """Read an attribute; ``functools.partial`` binds the first two arguments."""
    return _read_attr(name, strict, source)


def _type_of(tname: str, behaviour: str) -> Any:
    """Build an ``is_type_of`` that logs its call and answers as ``behaviour`` says.

    Args:
        tname: The object type name, recorded in the log.
        behaviour: One of ``SYNC_BEHAVIOURS`` or ``ASYNC_BEHAVIOURS``.

    Returns:
        The predicate: a function, or a coroutine function for the async behaviours.
    """

    def decide() -> Any:
        """Answer, or raise, as the behaviour says."""
        if behaviour.endswith("raise"):
            raise ValueError(f"is_type_of {tname}")
        if behaviour == "none":
            return None
        return behaviour.endswith("true")

    def log(info: GraphQLResolveInfo[Any]) -> None:
        """Record the call by type, response path and field."""
        _LOG[0].append(f"type_of {tname} {info.path.as_list()} {info.field_name}")

    if behaviour in SYNC_BEHAVIOURS:

        def check(source: Any, info: GraphQLResolveInfo[Any]) -> Any:
            """Log, then answer."""
            log(info)
            return decide()

        return check

    async def check_async(source: Any, info: GraphQLResolveInfo[Any]) -> Any:
        """Log, wait a loop turn when asked to, then answer."""
        log(info)
        if behaviour.startswith("sleep"):
            await asyncio.sleep(0)
        return decide()

    return check_async


@lru_cache(maxsize=1024)
def schema_for(
    sdl: str,
    custom: bool = False,
    resolvers: frozenset[tuple[str, str]] = frozenset(),
    mode: str = "sync",
    markers: frozenset[tuple[str, str, str]] = frozenset(),
    checks: frozenset[tuple[str, str]] = frozenset(),
) -> GraphQLSchema:
    """Build (once per distinct SDL, flavour and resolver set) the schema.

    A schema must not be mutated once executed: native plans are cached by type identity.

    Args:
        sdl: The SDL text.
        custom: Whether ``Slug`` and ``PetType`` get their own ``coerce_output_value``, which
            makes them generic native leaves instead of the built-in fast paths.
        resolvers: The ``(type, field)`` pairs that get a custom resolver.
        mode: The kind of custom resolver, see ``_resolver``.
        markers: The ``(type, field, kind)`` triples that get a marked attribute resolver (it
            replaces a custom resolver on the same field), see ``_marked_resolver``.
        checks: The ``(type, behaviour)`` pairs that get an ``is_type_of``, see ``_type_of``;
            when a type is drawn twice the later behaviour in sorted order wins.

    Returns:
        The schema.
    """
    schema = build_schema(sdl)
    if custom:
        schema.type_map["Slug"].coerce_output_value = _slug  # type: ignore[attr-defined]
        schema.type_map["PetType"].coerce_output_value = _pet_type  # type: ignore[attr-defined]
    for tname, fname in resolvers:
        field = schema.type_map[tname].fields[fname]  # type: ignore[attr-defined]
        field.resolve = _resolver(mode)
        field.args = {
            "tag": GraphQLArgument(GraphQLString, default_value="dflt"),
            "n": GraphQLArgument(GraphQLInt),
        }
    for tname, fname, kind in sorted(markers):
        schema.type_map[tname].fields[fname].resolve = _marked_resolver(fname, kind)  # type: ignore[attr-defined]
    for tname, behaviour in sorted(checks):
        schema.type_map[tname].is_type_of = _type_of(tname, behaviour)  # type: ignore[attr-defined]
    return schema


# --- data descriptions ---------------------------------------------------------------------------
# ("lit", value) | ("exc", message) | ("call", desc) | ("seq", style, [desc])
# | ("obj", type, style, {field: desc}, dropped_fields) | ("aw", sleeps, desc)


def _lit(values: st.SearchStrategy[Any]) -> st.SearchStrategy[Desc]:
    """Wrap raw values as literal descriptions."""
    return values.map(lambda v: ("lit", v))


_EXC = st.text(max_size=5).map(lambda m: ("exc", m))
_NONE = st.just(("lit", None))
_VALID = {
    "Int": st.integers(-(2**31), 2**31 - 1),
    "ID": st.one_of(st.text(max_size=8), st.integers(-(10**6), 10**6)),
    "String": st.text(max_size=8),
    "PetType": st.sampled_from(PET_TYPES),
}
_INVALID = {
    "Int": st.one_of(
        st.integers(2**31, 2**40),
        st.integers(-(2**40), -(2**31) - 1),
        st.booleans(),
        st.sampled_from([1.0, 1.5, float("nan"), "12", "x", Decimal(3), Decimal("1.5")]),
    ),
    "ID": st.one_of(st.floats(allow_nan=False), st.booleans()),
    "String": st.one_of(st.integers(), st.just(float("inf")), st.booleans(), st.just(["a"])),
    "PetType": st.sampled_from(["FISH", 3, ["DOG"]]),
}


def _awaitable(
    base: st.SearchStrategy[Desc],
    aw: bool,
    direct: st.SearchStrategy[Desc] | None = None,
) -> st.SearchStrategy[Desc]:
    """Let a described value, about one time in three, arrive as an awaitable.

    Args:
        base: The strategy of the values that may be awaited (a callable is not: its text
            form carries an address, which differs between runs).
        aw: Whether awaitables may be drawn at all.
        direct: The strategy of the values that may also arrive directly, ``base`` by default.

    Returns:
        ``direct`` itself, or a mix of ``direct`` and awaitables of ``base`` values.
    """
    direct = base if direct is None else direct
    if not aw:
        return direct
    awaited = st.tuples(st.booleans(), base).map(lambda t: ("aw", *t))
    return st.one_of(direct, direct, awaited)


@cache
def _value(ftype: str, bad: bool, aw: bool = False) -> st.SearchStrategy[Desc]:
    """Strategy for the description of a value of a field type.

    Args:
        ftype: A leaf kind, an object type name or ``"[Object]"``.
        bad: Whether invalid and edge values may be drawn (about 20 %).
        aw: Whether values may be awaitables.

    Returns:
        The strategy.
    """
    if ftype.startswith("["):
        return _awaitable(_seq(ftype[1:-1], bad, aw), aw)
    if ftype in SHAPE:
        return _source(ftype, bad, aw)
    valid = _lit(_VALID[ftype])
    if not bad:
        return _awaitable(valid, aw)
    odd = st.one_of(_lit(_INVALID[ftype]), _NONE, _EXC)
    extras = st.one_of(odd, valid.map(lambda d: ("call", d)))
    return _awaitable(
        st.one_of(valid, valid, valid, valid, odd),
        aw,
        st.one_of(valid, valid, valid, valid, extras),
    )


@cache
def _object(tname: str, bad: bool, aw: bool = False) -> st.SearchStrategy[Desc]:
    """Strategy for a valid object source (dataclass, dict, namespace or Mapping).

    Args:
        tname: The object type name.
        bad: Whether its field values (and missing fields) may be invalid or edge cases.
        aw: Whether field values may be awaitables.

    Returns:
        The strategy.
    """
    names = [f for f, _ in SHAPE[tname]]
    drops: st.SearchStrategy[frozenset[str]] = st.just(frozenset())
    if bad:
        missing = st.frozensets(st.sampled_from(names), min_size=1, max_size=2)
        drops = st.one_of(drops, drops, drops, missing)
    fields = st.fixed_dictionaries({f: _value(t, bad, aw) for f, t in SHAPE[tname]})
    styles = ("dataclass", "dict", "dictsub", "ns", "map")
    return st.tuples(st.sampled_from(styles), fields, drops).map(lambda t: ("obj", tname, *t))


@cache
def _source(tname: str, bad: bool, aw: bool = False) -> st.SearchStrategy[Desc]:
    """Strategy for an object source: a valid object or, when ``bad``, an invalid source."""
    good = _object(tname, bad, aw)
    if not bad:
        return _awaitable(good, aw)
    invalid = st.one_of(_NONE, _lit(st.sampled_from([5, "x"])), _EXC)
    return _awaitable(st.one_of(good, good, good, good, invalid), aw)


@cache
def _seq(tname: str, bad: bool, aw: bool = False) -> st.SearchStrategy[Desc]:
    """Strategy for a list of ``tname`` sources: list, tuple, generator, None or a str."""
    cap = 3 if tname == "Pet" else 4
    items = st.lists(_source(tname, bad, aw), max_size=cap)
    styles = ("list", "tuple", "gen") if bad else ("list", "tuple")
    good = st.tuples(st.sampled_from(styles), items).map(lambda t: ("seq", *t))
    if not bad:
        return good
    return st.one_of(good, good, good, good, _NONE, _lit(st.just("abc")))


# One example in three is clean, so native-complete runs are common even with many slots. The
# root value itself is always a valid object: an invalid root only exercises graphql-core.
ROOTS = st.one_of(_object("Query", False), _object("Query", True), _object("Query", True))
ROOTS_AW = st.one_of(
    _object("Query", False, True), _object("Query", True, True), _object("Query", True, True)
)

_FIELD_NAMES = frozenset(f for fs in SHAPE.values() for f, _ in fs)


class _Logged:
    """Mixin that records every read of a schema field name into ``_log``."""

    _log: list[str]
    _label: str

    def __getattribute__(self, name: str) -> Any:
        """Log the read of a field attribute, then perform it.

        Args:
            name: The attribute name.

        Returns:
            The attribute value.
        """
        if name in _FIELD_NAMES:
            label = object.__getattribute__(self, "_label")
            object.__getattribute__(self, "_log").append(f"read {label}.{name}")
        return object.__getattribute__(self, name)


class _Awaited:
    """An awaitable (not a coroutine) that settles with a described value or raises it."""

    def __init__(self, sleeps: bool, value: Any, log: list[str], label: str) -> None:
        """Store what to settle with.

        Args:
            sleeps: Whether to wait one loop turn first.
            value: The value; an exception instance is raised instead of returned.
            log: The run's log.
            label: The position of this value in the description.
        """
        self._sleeps, self._value, self._log, self._label = sleeps, value, log, label

    def __await__(self) -> Generator[Any, None, Any]:
        """Settle, recording that the awaitable ran.

        Returns:
            The value.

        Raises:
            Exception: The value, if it is an exception.
        """
        if self._sleeps:
            yield from asyncio.sleep(0).__await__()
        self._log.append(f"await {self._label}")
        if isinstance(self._value, Exception):
            raise self._value
        return self._value


class _LogDict(dict[str, Any]):
    """A logged ``dict`` subclass: ``get`` is overridden, so it is what readers must call."""

    def __init__(self, data: dict[str, Any], log: list[str], label: str) -> None:
        """Store the data and where to log.

        Args:
            data: The dict content.
            log: The read log.
            label: The position of this object in the description.
        """
        super().__init__(data)
        self._log, self._label = log, label

    def get(self, key: str, default: Any = None) -> Any:
        """Log the read, then look the key up.

        Args:
            key: The key.
            default: Returned when the key is missing.

        Returns:
            The stored value or ``default``.
        """
        self._log.append(f"read {self._label}.{key}")
        return super().get(key, default)


class _Ns(_Logged, SimpleNamespace):
    """A logged ``SimpleNamespace``."""


class _Map(Mapping[str, Any]):
    """A logged ``Mapping`` that is not a dict; ``get`` is what graphql-core calls."""

    def __init__(self, data: dict[str, Any], log: list[str], label: str) -> None:
        """Store the data and where to log.

        Args:
            data: The mapping content.
            log: The read log.
            label: The position of this object in the description.
        """
        self._data, self._log, self._label = data, log, label

    def get(self, key: str, default: Any = None) -> Any:
        """Log the read, then look the key up.

        Args:
            key: The key.
            default: Returned when the key is missing.

        Returns:
            The stored value or ``default``.
        """
        self._log.append(f"read {self._label}.{key}")
        return self._data.get(key, default)

    def __getitem__(self, key: str) -> Any:
        """Return the item for ``key``."""
        return self._data[key]

    def __iter__(self) -> Iterator[str]:
        """Iterate over the keys."""
        return iter(self._data)

    def __len__(self) -> int:
        """Return the number of items."""
        return len(self._data)


_CLASSES = {t: make_dataclass(t, [f for f, _ in fs], bases=(_Logged,)) for t, fs in SHAPE.items()}


def materialize(description: Desc) -> tuple[Any, list[str]]:
    """Build fresh Python objects from a description.

    Args:
        description: A description drawn by the strategies above.

    Returns:
        The object and the log that records every attribute or ``Mapping.get`` read of an
        object and the response path of every callable invocation, in order.
    """
    log: list[str] = []
    return _build(description, log, "root"), log


def _build(d: Desc, log: list[str], label: str) -> Any:
    """Recursive worker of ``materialize``."""
    tag = d[0]
    if tag == "lit":
        return copy.deepcopy(d[1])
    if tag == "exc":
        return Exception(d[1])
    if tag == "aw":
        return _Awaited(d[1], _build(d[2], log, label), log, label)
    if tag == "call":

        def resolve(info: GraphQLResolveInfo[Any], **_: Any) -> Any:
            """Record the call, then return the described value."""
            log.append("call " + ".".join(map(str, info.path.as_list())))
            return _build(d[1], log, label)

        return resolve
    if tag == "seq":
        items = [_build(i, log, f"{label}[{n}]") for n, i in enumerate(d[2])]
        return {"list": items, "tuple": tuple(items), "gen": (x for x in items)}[d[1]]
    _, tname, style, fields, drops = d
    built = {k: _build(v, log, f"{label}.{k}") for k, v in fields.items()}
    values = {k: v for k, v in built.items() if k not in drops}
    if style == "dict":
        return values
    if style == "map":
        return _Map(values, log, label)
    if style == "dictsub":
        return _LogDict(values, log, label)
    obj = _CLASSES[tname](**built) if style == "dataclass" else _Ns(**values)
    obj._log, obj._label = log, label
    return obj


def _valid_root() -> Desc:
    """Describe a fully valid root with two people, as an ``@example``."""

    def o(tname: str, **fields: Desc) -> Desc:
        return ("obj", tname, "dataclass", fields, frozenset())

    def person(i: int) -> Desc:
        return o(
            "Person",
            id=("lit", i),
            name=("lit", f"n{i}"),
            lastname=("lit", f"l{i}"),
            age=("lit", 20 + i),
            address=o("Address", street=("lit", "s"), number=("lit", i)),
            job=o("Job", id=("lit", i), org_name=("lit", "org")),
            partner=o("Partner", id=("lit", i), name=("lit", "p")),
            pets=("seq", "list", [o("Pet", name=("lit", "rex"), type=("lit", "DOG"))]),
            school=o("School", id=("lit", i), name=("lit", "sch")),
        )

    people = [person(0), person(1)]
    return o("Query", people=("seq", "list", people), person=people[0])


@pytest.fixture(scope="module", autouse=True)
def native_counters() -> Iterator[None]:
    """Count native completions and aborts for the module's tests."""
    native_probe.install()
    yield
    native_probe.uninstall()


def _run(
    schema: GraphQLSchema, document: DocumentNode, root: Desc, fast: bool
) -> tuple[Any, list[str]]:
    """Execute one query on freshly built data; return the formatted result and read log."""
    value, log = materialize(root)
    _LOG[0] = log
    executor_class = FastExecutor if fast else None
    result = execute_sync(schema, document, value, executor_class=executor_class)
    return result.formatted, log


# Most examples keep the plain schema; the rest give a few fields a custom resolver.
RESOLVERS: st.SearchStrategy[frozenset[tuple[str, str]]] = st.one_of(
    st.just(frozenset()),
    st.frozensets(st.sampled_from(FIELDS), min_size=1, max_size=5),
    st.frozensets(st.sampled_from(FIELDS), min_size=1, max_size=5),
)
MARKERS: st.SearchStrategy[frozenset[tuple[str, str, str]]] = st.one_of(
    st.just(frozenset()),
    st.just(frozenset()),
    st.frozensets(
        st.tuples(st.sampled_from(FIELDS), st.sampled_from(MARK_KINDS)).map(
            lambda t: (*t[0], t[1])
        ),
        min_size=1,
        max_size=8,
    ),
)
_CHECK_TYPES = st.sampled_from(CHECKED_TYPES)
_CHECK_SETS = st.frozensets(
    st.tuples(_CHECK_TYPES, st.sampled_from(("true", "true", "true", "false", "none", "raise"))),
    min_size=1,
    max_size=3,
)
CHECKS: st.SearchStrategy[frozenset[tuple[str, str]]] = st.one_of(
    st.just(frozenset()), _CHECK_SETS, _CHECK_SETS
)
CHECKS_ASYNC: st.SearchStrategy[frozenset[tuple[str, str]]] = st.one_of(
    st.just(frozenset()),
    _CHECK_SETS,
    st.frozensets(
        st.tuples(_CHECK_TYPES, st.sampled_from(SYNC_BEHAVIOURS + ASYNC_BEHAVIOURS * 2)),
        min_size=1,
        max_size=3,
    ),
)
NO_MARKS: frozenset[tuple[str, str, str]] = frozenset()
NO_CHECKS: frozenset[tuple[str, str]] = frozenset()
PLAIN: frozenset[tuple[str, str]] = frozenset()
MIXED: frozenset[tuple[str, str]] = frozenset({("Person", "name"), ("Pet", "type"), ("Job", "id")})


@example(
    flags=ALL_NON_NULL,
    doc_index=0,
    root=_valid_root(),
    custom=False,
    propagate=True,
    resolvers=PLAIN,
    markers=NO_MARKS,
    checks=NO_CHECKS,
)
@example(
    flags=ALL_NON_NULL,
    doc_index=1,
    root=_valid_root(),
    custom=True,
    propagate=False,
    resolvers=PLAIN,
    markers=NO_MARKS,
    checks=NO_CHECKS,
)
@example(
    flags=ALL_NON_NULL,
    doc_index=2,
    root=_valid_root(),
    custom=False,
    propagate=False,
    resolvers=PLAIN,
    markers=NO_MARKS,
    checks=NO_CHECKS,
)
@example(
    flags=ALL_NON_NULL,
    doc_index=0,
    root=_valid_root(),
    custom=False,
    propagate=True,
    resolvers=MIXED,
    markers=NO_MARKS,
    checks=NO_CHECKS,
)
@example(
    flags=ALL_NON_NULL,
    doc_index=2,
    root=_valid_root(),
    custom=True,
    propagate=False,
    resolvers=MIXED,
    markers=NO_MARKS,
    checks=NO_CHECKS,
)
@example(
    flags=ALL_NON_NULL,
    doc_index=0,
    root=_valid_root(),
    custom=False,
    propagate=True,
    resolvers=PLAIN,
    markers=frozenset({(t, f, k) for (t, f), k in zip(FIELDS, MARK_KINDS * 20, strict=False)}),
    checks=frozenset({("Person", "true"), ("Pet", "true"), ("Address", "true")}),
)
@example(
    flags=ALL_NON_NULL,
    doc_index=2,
    root=_valid_root(),
    custom=False,
    propagate=False,
    resolvers=MIXED,
    markers=frozenset({("Person", "name", "strict"), ("Pet", "type", "none")}),
    checks=frozenset({("Person", "false"), ("Job", "raise")}),
)
@example(
    flags=ALL_NON_NULL,
    doc_index=ARGS_DOC,
    root=_valid_root(),
    custom=False,
    propagate=True,
    resolvers=MIXED,
    markers=NO_MARKS,
    checks=NO_CHECKS,
)
@example(
    flags=ALL_NON_NULL,
    doc_index=ARGS_DOC,
    root=_valid_root(),
    custom=False,
    propagate=False,
    resolvers=frozenset({("Person", "name"), ("Pet", "name"), ("Address", "street")}),
    markers=NO_MARKS,
    checks=NO_CHECKS,
)
@given(
    flags=st.tuples(*[st.booleans()] * N_FLAGS),
    doc_index=st.integers(0, len(DOCS) - 1),
    root=ROOTS,
    custom=st.booleans(),
    propagate=st.booleans(),
    resolvers=RESOLVERS,
    markers=MARKERS,
    checks=CHECKS,
)
def test_fast_matches_plain(
    flags: tuple[bool, ...],
    doc_index: int,
    root: Desc,
    custom: bool,
    propagate: bool,
    resolvers: frozenset[tuple[str, str]],
    markers: frozenset[tuple[str, str, str]],
    checks: frozenset[tuple[str, str]],
) -> None:
    """The formatted result, its key order and the read and resolver-call log are identical."""
    schema = schema_for(sdl_for(flags, custom), custom, resolvers, "sync", markers, checks)
    document = (DOCS if propagate else DOCS_NO_PROPAGATION)[doc_index]
    plain, plain_log = _run(schema, document, root, fast=False)
    before = native_probe.snapshot()
    fast, fast_log = _run(schema, document, root, fast=True)
    after = native_probe.snapshot()
    again, again_log = _run(schema, fresh_document(doc_index, propagate), root, fast=True)
    # An edited AST of the same text (locations kept) runs as written, and leaves the plans alone.
    edited = edited_document(doc_index, propagate)
    edited_plain, edited_plain_log = _run(schema, edited, root, fast=False)
    edited_fast, edited_fast_log = _run(schema, edited, root, fast=True)
    after_edit, after_edit_log = _run(schema, fresh_document(doc_index, propagate), root, fast=True)
    done = after["native_completions"] - before["native_completions"]
    aborted = after["aborts"] - before["aborts"]
    event("fallback-only" if not done else "native-partial" if aborted else "native-complete")
    if done and resolvers:
        event("native-with-custom-resolvers")
    if done and resolvers and doc_index == ARGS_DOC:
        event("native-with-resolver-args")
    if resolvers and any(line.startswith("resolve") and "[(" in line for line in fast_log):
        event("resolver-called-with-args")
    if done and markers:
        event("native-with-markers")
    if done and checks:
        event("native-with-is-type-of")
    if checks and "Expected value of type" in json.dumps(fast):
        event("is-type-of-rejected")
    if checks and any(line.startswith("type_of") for line in fast_log):
        event("is-type-of-called")
    if native_probe.snapshot()["raises"] - before["raises"]:
        event("native-error-propagated")
    if done and "errors" in fast:
        event("native-with-errors")
    if done and not propagate:
        event("native-no-propagation" + ("-with-errors" if "errors" in fast else ""))
    assert fast == plain
    assert json.dumps(fast) == json.dumps(plain)
    assert (edited_fast, edited_fast_log) == (edited_plain, edited_plain_log)
    assert (after_edit, after_edit_log) == (again, again_log)
    assert fast_log == plain_log
    # The same text parsed again shares the plans and must give the same everything.
    assert again == plain
    assert json.dumps(again) == json.dumps(plain)
    assert again_log == plain_log


def _marked_hook(value: Any) -> bool:
    """An ``is_awaitable`` hook that is False for exact builtins, and says so."""
    return is_awaitable(value)


_marked_hook.__graphql_speedups__ = ("is_awaitable", "builtins_not_awaitable")  # type: ignore[attr-defined]


async def _run_async(
    schema: GraphQLSchema,
    document: DocumentNode,
    root: Desc,
    fast: bool,
    hook: Any,
) -> tuple[Any, list[str]]:
    """Execute with ``graphql.execute`` on fresh data; return the result and the run log.

    The loop is given a few turns afterwards so that work settled in the background (after a
    synchronous error) has run before the log is read.
    """
    value, log = materialize(root)
    _LOG[0] = log
    kwargs: dict[str, Any] = {"executor_class": FastExecutor} if fast else {}
    if hook is not None:
        kwargs["is_awaitable"] = hook
    result = execute(schema, document, value, **kwargs)
    if inspect.isawaitable(result):
        result = await result
    for _ in range(60):
        await asyncio.sleep(0)
    return result.formatted, log


@example(
    flags=ALL_NON_NULL,
    doc_index=0,
    root=_valid_root(),
    custom=False,
    propagate=True,
    resolvers=MIXED,
    markers=NO_MARKS,
    checks=NO_CHECKS,
    mode="sleep",
    hook=None,
)
@example(
    flags=ALL_NON_NULL,
    doc_index=2,
    root=_valid_root(),
    custom=True,
    propagate=False,
    resolvers=PLAIN,
    markers=NO_MARKS,
    checks=NO_CHECKS,
    mode="async",
    hook=_marked_hook,
)
@example(
    flags=ALL_NON_NULL,
    doc_index=0,
    root=_valid_root(),
    custom=False,
    propagate=True,
    resolvers=PLAIN,
    markers=frozenset({("Person", "name", "none"), ("Person", "age", "strict-partial")}),
    checks=frozenset({("Person", "sleep-true"), ("Pet", "aw-true"), ("Address", "true")}),
    mode="sync",
    hook=None,
)
@example(
    flags=ALL_NON_NULL,
    doc_index=2,
    root=_valid_root(),
    custom=False,
    propagate=False,
    resolvers=PLAIN,
    markers=NO_MARKS,
    checks=frozenset({("Person", "sleep-false"), ("Job", "aw-raise")}),
    mode="async",
    hook=_marked_hook,
)
@example(
    flags=ALL_NON_NULL,
    doc_index=ARGS_DOC,
    root=_valid_root(),
    custom=False,
    propagate=True,
    resolvers=MIXED,
    markers=NO_MARKS,
    checks=NO_CHECKS,
    mode="sleep",
    hook=_marked_hook,
)
@given(
    flags=st.tuples(*[st.booleans()] * N_FLAGS),
    doc_index=st.integers(0, len(DOCS) - 1),
    root=ROOTS_AW,
    custom=st.booleans(),
    propagate=st.booleans(),
    resolvers=RESOLVERS,
    markers=MARKERS,
    checks=CHECKS_ASYNC,
    mode=st.sampled_from(("sync", "async", "sleep")),
    hook=st.sampled_from((None, _marked_hook)),
)
@pytest.mark.filterwarnings(
    "ignore:coroutine .* was never awaited:RuntimeWarning",
    "ignore::pytest.PytestUnraisableExceptionWarning",
)
def test_fast_matches_plain_async(
    flags: tuple[bool, ...],
    doc_index: int,
    root: Desc,
    custom: bool,
    propagate: bool,
    resolvers: frozenset[tuple[str, str]],
    markers: frozenset[tuple[str, str, str]],
    checks: frozenset[tuple[str, str]],
    mode: str,
    hook: Any,
) -> None:
    """Under ``execute``, with awaitable values and async resolvers, results and logs are equal.

    A rejected or failed object can abandon coroutines that were never started, in graphql-core
    itself as much as in the native path, so the "never awaited" warnings are ignored.
    """
    schema = schema_for(sdl_for(flags, custom), custom, resolvers, mode, markers, checks)
    document = (DOCS if propagate else DOCS_NO_PROPAGATION)[doc_index]
    plain, plain_log = asyncio.run(_run_async(schema, document, root, False, hook))
    before = native_probe.snapshot()
    fast, fast_log = asyncio.run(_run_async(schema, document, root, True, hook))
    after = native_probe.snapshot()
    fresh = fresh_document(doc_index, propagate)
    again, again_log = asyncio.run(_run_async(schema, fresh, root, True, hook))
    edited = edited_document(doc_index, propagate)
    edited_plain, _ = asyncio.run(_run_async(schema, edited, root, False, hook))
    edited_fast, _ = asyncio.run(_run_async(schema, edited, root, True, hook))
    after_edit, _ = asyncio.run(
        _run_async(schema, fresh_document(doc_index, propagate), root, True, hook)
    )
    done = after["native_completions"] - before["native_completions"]
    event("fallback-only" if not done else "native")
    if done and resolvers and mode != "sync":
        event("native-with-async-resolvers")
    if done and resolvers and doc_index == ARGS_DOC:
        event("native-with-resolver-args")
    if done and any(line.startswith("await") for line in fast_log):
        event("native-with-awaited-values")
    if done and markers:
        event("native-with-markers")
    if done and any(b in ASYNC_BEHAVIOURS for _, b in checks):
        event("native-with-async-is-type-of")
    if checks and "Expected value of type" in json.dumps(fast):
        event("is-type-of-rejected")
    if done and "errors" in fast:
        event("native-with-errors")
    assert fast == plain
    assert json.dumps(fast) == json.dumps(plain)
    assert fast_log == plain_log
    assert again == plain
    assert json.dumps(again) == json.dumps(plain)
    assert again_log == plain_log
    assert edited_fast == edited_plain
    assert after_edit == plain
