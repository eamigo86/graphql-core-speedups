"""Mixed case: the large response, with custom resolvers on ``Person.name`` and ``Pet.name``.

Every ``Person`` and every ``Pet`` is a mixed object: FastExecutor reads its plain fields
natively and, since 0.3.0, calls the custom ``name`` resolver from the native walk (0.2.0 handed it
to graphql-core's ``execute_field``, 0.1.x completed the whole object in graphql-core). The
``address``, ``job``, ``partner`` and ``school`` objects under each person are fully native.

The ``mixed-marked`` case is the same schema with the resolver marked as the attribute read it
is (``getattr_strict``), so FastExecutor reads ``name`` natively too and nothing below the root
field reaches graphql-core.
"""

from __future__ import annotations

from typing import Any

from graphql import ExecutionResult, build_schema

from bench import large_response
from bench._harness import Case, make_document
from bench.schema import SDL, make_root


def resolve_name(obj: Any, _info: Any) -> Any:
    """Return ``obj.name``, as a custom resolver.

    Args:
        obj: The parent person or pet.
        _info: The resolve info (unused).

    Returns:
        The name.
    """
    return obj.name


def resolve_name_marked(obj: Any, _info: Any) -> Any:
    """Return ``obj.name``, marked as exactly that read (Strawberry's basic-field read).

    Args:
        obj: The parent person or pet.
        _info: The resolve info (unused).

    Returns:
        The name.
    """
    return obj.name


resolve_name_marked.__graphql_speedups__ = ("attr", "name", "getattr_strict")  # type: ignore[attr-defined]


def build(n: int = 5000, *, marked: bool = False) -> Case:
    """Build the mixed case, or its marked variant.

    Args:
        n: Number of persons, one pet each.
        marked: Whether ``name`` carries the ``getattr_strict`` marker (case ``mixed-marked``).

    Returns:
        The benchmark case, with the same query and expected data as the large case.
    """
    schema = build_schema(SDL)
    resolver = resolve_name_marked if marked else resolve_name
    for type_name in ("Person", "Pet"):
        schema.type_map[type_name].fields["name"].resolve = resolver  # type: ignore[attr-defined]
    large = large_response.build(n)

    def check(result: ExecutionResult) -> None:
        """Assert the result equals the large case's expected rows.

        Args:
            result: The execution result.
        """
        large.check(result)

    name = "mixed-marked" if marked else "mixed"
    return Case(name, schema, make_document(schema, large_response.QUERY), make_root(n), check)


def build_marked(n: int = 5000) -> Case:
    """Build the ``mixed-marked`` case.

    Args:
        n: Number of persons, one pet each.

    Returns:
        The mixed case with its ``name`` resolver marked.
    """
    return build(n, marked=True)
