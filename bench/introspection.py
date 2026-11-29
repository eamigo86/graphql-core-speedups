"""Introspection case: the full introspection query over a large generated schema."""

from __future__ import annotations

import argparse

import graphql
from graphql import ExecutionResult

from bench._harness import Case, make_document


def make_sdl(n_types: int = 10_000) -> str:
    """Generate an SDL with ``n_types`` linked object types.

    Args:
        n_types: Number of ``T<i>`` types.

    Returns:
        The SDL text.
    """
    parts = ["type Query { root: T0 }"]
    parts.extend(
        f"type T{i} {{ id: ID! name: String count(first: Int = 10): Int "
        f"next: T{(i + 1) % n_types} list: [T{i}!] }}"
        for i in range(n_types)
    )
    return "\n".join(parts)


def build(n_types: int = 10_000) -> Case:
    """Build the introspection case.

    Args:
        n_types: Number of generated types.

    Returns:
        The benchmark case.
    """
    schema = graphql.build_schema(make_sdl(n_types))
    document = make_document(schema, graphql.get_introspection_query())

    def check(result: ExecutionResult) -> None:
        """Assert no errors and that every generated type is present."""
        assert result.errors is None, result.errors
        assert result.data is not None
        types = result.data["__schema"]["types"]
        assert sum(t["name"].startswith("T") for t in types) == n_types

    # Calls alternate between ~1.1 s and ~1.4 s (a full GC pass every other call over the
    # 10,000-type schema), so each sample spans at least two calls.
    return Case("introspection", schema, document, None, check, min_sample_s=2.0)


def main() -> None:
    """Run the case ``--loops`` times without timing, for profilers."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--loops", type=int, default=1)
    loops = parser.parse_args().loops
    case = build()
    for _ in range(loops):
        case.execute()


if __name__ == "__main__":
    main()
