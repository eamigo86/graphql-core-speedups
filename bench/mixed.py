"""Mixed case: the large response, with custom resolvers on ``Person.name`` and ``Pet.name``.

Every ``Person`` and every ``Pet`` is a mixed object: FastExecutor reads its plain fields
natively and hands only ``name`` to graphql-core's ``execute_field`` (before 0.2.0 the whole
object was completed by graphql-core). The ``address``, ``job``, ``partner`` and ``school``
objects under each person are fully native.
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


def build(n: int = 5000) -> Case:
    """Build the mixed case.

    Args:
        n: Number of persons, one pet each.

    Returns:
        The benchmark case, with the same query and expected data as the large case.
    """
    schema = build_schema(SDL)
    for type_name in ("Person", "Pet"):
        schema.type_map[type_name].fields["name"].resolve = resolve_name  # type: ignore[attr-defined]
    large = large_response.build(n)

    def check(result: ExecutionResult) -> None:
        """Assert the result equals the large case's expected rows.

        Args:
            result: The execution result.
        """
        large.check(result)

    return Case("mixed", schema, make_document(schema, large_response.QUERY), make_root(n), check)
