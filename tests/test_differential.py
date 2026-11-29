"""Differential test: ``FastExecutor`` must give graphql-core's exact result on arbitrary data.

Hypothesis draws the nullability of every schema slot, a plain *description* of the data (about
80 % valid values, 20 % invalid or edge ones) and a query. ``materialize`` turns the description
into fresh Python objects for each executor, so generators and call-counting resolvers are never
shared between the two runs.
"""

from __future__ import annotations

import copy
import json
import os
from collections.abc import Iterator
from dataclasses import make_dataclass
from decimal import Decimal
from functools import cache, lru_cache
from types import SimpleNamespace
from typing import Any

import pytest
from graphql import GraphQLResolveInfo, GraphQLSchema, build_schema, execute_sync, parse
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

ALIASED = (
    "{ people { ...P } me: person { who: name __typename ...P } __typename }"
    " fragment P on Person { id name nick: name age address { street number __typename }"
    " job { id org_name } partner { id name } pets { name kind: type __typename }"
    " school { id name } __typename }"
)
DOCS = [parse(q) for q in (large_response.QUERY, small_query.QUERY, ALIASED)]


def sdl_for(flags: tuple[bool, ...]) -> str:
    """Build the schema SDL; each flag makes the next slot (list item, list, field) non-null.

    Args:
        flags: One flag per slot, in ``SHAPE`` order.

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
            body.append(f"{fname}: {ftype}{'!' if next(nn) else ''}")
        types.append(f"type {tname} {{ {' '.join(body)} }}")
    return "enum PetType { DOG CAT BIRD }\n" + "\n".join(types)


@lru_cache(maxsize=512)
def schema_for(sdl: str) -> GraphQLSchema:
    """Build (once per distinct SDL) the schema.

    Args:
        sdl: The SDL text.

    Returns:
        The schema.
    """
    return build_schema(sdl)


# --- data descriptions ---------------------------------------------------------------------------
# ("lit", value) | ("exc", message) | ("call", desc) | ("seq", style, [desc])
# | ("obj", type, style, {field: desc}, dropped_fields)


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


@cache
def _value(ftype: str, bad: bool) -> st.SearchStrategy[Desc]:
    """Strategy for the description of a value of a field type.

    Args:
        ftype: A leaf kind, an object type name or ``"[Object]"``.
        bad: Whether invalid and edge values may be drawn (about 20 %).

    Returns:
        The strategy.
    """
    if ftype.startswith("["):
        return _seq(ftype[1:-1], bad)
    if ftype in SHAPE:
        return _source(ftype, bad)
    valid = _lit(_VALID[ftype])
    if not bad:
        return valid
    extras = st.one_of(_lit(_INVALID[ftype]), _NONE, _EXC, valid.map(lambda d: ("call", d)))
    return st.one_of(valid, valid, valid, valid, extras)


@cache
def _source(tname: str, bad: bool) -> st.SearchStrategy[Desc]:
    """Strategy for an object source: dataclass, dict or namespace, or an invalid source."""
    names = [f for f, _ in SHAPE[tname]]
    drops: st.SearchStrategy[frozenset[str]] = st.just(frozenset())
    if bad:
        missing = st.frozensets(st.sampled_from(names), min_size=1, max_size=2)
        drops = st.one_of(drops, drops, drops, missing)
    fields = st.fixed_dictionaries({f: _value(t, bad) for f, t in SHAPE[tname]})
    good = st.tuples(st.sampled_from(("dataclass", "dict", "ns")), fields, drops).map(
        lambda t: ("obj", tname, *t)
    )
    if not bad:
        return good
    invalid = st.one_of(_NONE, _lit(st.sampled_from([5, "x"])), _EXC)
    return st.one_of(good, good, good, good, invalid)


@cache
def _seq(tname: str, bad: bool) -> st.SearchStrategy[Desc]:
    """Strategy for a list of ``tname`` sources: list, tuple, generator, None or a str."""
    cap = 3 if tname == "Pet" else 4
    items = st.lists(_source(tname, bad), max_size=cap)
    styles = ("list", "tuple", "gen") if bad else ("list", "tuple")
    good = st.tuples(st.sampled_from(styles), items).map(lambda t: ("seq", *t))
    if not bad:
        return good
    return st.one_of(good, good, good, good, _NONE, _lit(st.just("abc")))


# One example in three is clean, so native-complete runs are common even with many slots.
ROOTS = st.one_of(_source("Query", False), _source("Query", True), _source("Query", True))

_CLASSES = {t: make_dataclass(t, [f for f, _ in fs]) for t, fs in SHAPE.items()}


def materialize(description: Desc) -> tuple[Any, list[str]]:
    """Build fresh Python objects from a description.

    Args:
        description: A description drawn by the strategies above.

    Returns:
        The object and the list that records the response path of every callable invocation.
    """
    calls: list[str] = []
    return _build(description, calls), calls


def _build(d: Desc, calls: list[str]) -> Any:
    """Recursive worker of ``materialize``."""
    tag = d[0]
    if tag == "lit":
        return copy.deepcopy(d[1])
    if tag == "exc":
        return Exception(d[1])
    if tag == "call":

        def resolve(info: GraphQLResolveInfo[Any], **_: Any) -> Any:
            """Record the call, then return the described value."""
            calls.append(".".join(map(str, info.path.as_list())))
            return _build(d[1], calls)

        return resolve
    if tag == "seq":
        built = [_build(i, calls) for i in d[2]]
        return {"list": built, "tuple": tuple(built), "gen": (x for x in built)}[d[1]]
    _, tname, style, fields, drops = d
    if style == "dataclass":
        return _CLASSES[tname](**{k: _build(v, calls) for k, v in fields.items()})
    values = {k: _build(v, calls) for k, v in fields.items() if k not in drops}
    return values if style == "dict" else SimpleNamespace(**values)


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


def _run(schema: GraphQLSchema, doc_index: int, root: Desc, fast: bool) -> tuple[Any, list[str]]:
    """Execute one query on freshly built data; return the formatted result and call log."""
    value, calls = materialize(root)
    executor_class = FastExecutor if fast else None
    result = execute_sync(schema, DOCS[doc_index], value, executor_class=executor_class)
    return result.formatted, calls


@example(flags=ALL_NON_NULL, doc_index=0, root=_valid_root())
@example(flags=ALL_NON_NULL, doc_index=1, root=_valid_root())
@example(flags=ALL_NON_NULL, doc_index=2, root=_valid_root())
@given(
    flags=st.tuples(*[st.booleans()] * N_FLAGS),
    doc_index=st.integers(0, len(DOCS) - 1),
    root=ROOTS,
)
def test_fast_matches_plain(flags: tuple[bool, ...], doc_index: int, root: Desc) -> None:
    """The formatted result, its key order and the resolver call log are identical."""
    schema = schema_for(sdl_for(flags))
    plain, plain_calls = _run(schema, doc_index, root, fast=False)
    before = native_probe.snapshot()
    fast, fast_calls = _run(schema, doc_index, root, fast=True)
    after = native_probe.snapshot()
    done = after["native_completions"] - before["native_completions"]
    aborted = after["aborts"] - before["aborts"]
    event("fallback-only" if not done else "native-partial" if aborted else "native-complete")
    assert fast == plain
    assert json.dumps(fast) == json.dumps(plain)
    assert fast_calls == plain_calls
