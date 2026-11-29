"""Show which resolver each framework puts on a plain attribute field.

FastExecutor's native path only takes fields whose ``resolve`` is None (graphql-core's
default resolver). Each framework needs its own environment because their graphql-core
ranges differ. From the repo root, for each (PACKAGE, NAME) in (graphene, graphene),
(strawberry-graphql, strawberry) and (ariadne, ariadne):

    uv run --no-project -q --python 3.12 --with PACKAGE python -I bench/frameworks.py NAME

No ``from __future__ import annotations`` here: Strawberry must evaluate the annotations of
the function-local classes eagerly.
"""

# mypy: ignore-errors
# (the frameworks are not dependencies of this repo, so their imports cannot be typed)

import importlib.metadata as md
import sys
from typing import Any

import graphql


def graphene_field() -> tuple[str, Any]:
    """Build a one-field graphene schema.

    Returns:
        The graphene version and the ``resolve`` of ``Person.name``.
    """
    import graphene

    class Person(graphene.ObjectType):
        """A plain object type."""

        name = graphene.String()

    class Query(graphene.ObjectType):
        """The query root."""

        person = graphene.Field(Person)

    schema = graphene.Schema(query=Query).graphql_schema
    return md.version("graphene"), schema.type_map["Person"].fields["name"].resolve


def strawberry_field() -> tuple[str, Any]:
    """Build a one-field Strawberry schema.

    Returns:
        The Strawberry version and the ``resolve`` of ``Person.name``.
    """
    import strawberry

    @strawberry.type
    class Person:
        """A plain object type."""

        name: str

    @strawberry.type
    class Query:
        """The query root."""

        person: Person

    schema = strawberry.Schema(query=Query)._schema
    return md.version("strawberry-graphql"), schema.type_map["Person"].fields["name"].resolve


def ariadne_field() -> tuple[str, Any]:
    """Build a one-field Ariadne schema with no bound resolvers.

    Returns:
        The Ariadne version and the ``resolve`` of ``Person.name``.
    """
    from ariadne import QueryType, make_executable_schema

    schema = make_executable_schema(
        "type Query { person: Person } type Person { name: String }", QueryType()
    )
    return md.version("ariadne"), schema.type_map["Person"].fields["name"].resolve


BUILDERS = {"graphene": graphene_field, "strawberry": strawberry_field, "ariadne": ariadne_field}


def main() -> None:
    """Print graphql-core's version and the framework's resolver for a plain field."""
    name = sys.argv[1]
    version, resolve = BUILDERS[name]()
    print(
        f"{name} {version} on graphql-core {graphql.__version__}: Person.name.resolve = {resolve!r}"
    )


if __name__ == "__main__":
    main()
