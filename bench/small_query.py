"""Small query case: 17 fields over one person."""

from __future__ import annotations

import argparse
from dataclasses import replace

from graphql import ExecutionResult

from bench._harness import Case, make_document
from bench.schema import SCHEMA, make_people, make_root

QUERY = (
    "{ person { id name lastname age address { street number } job { id org_name } "
    "pets { name type } school { id name } } }"
)


def build() -> Case:
    """Build the small query case.

    Returns:
        The benchmark case.
    """
    root = make_root(1)
    p = make_people(1)[0]
    expected = {
        "person": {
            "id": str(p.id),
            "name": p.name,
            "lastname": p.lastname,
            "age": p.age,
            "address": {"street": p.address.street, "number": p.address.number},
            "job": {"id": str(p.job.id), "org_name": p.job.org_name},
            "pets": [{"name": x.name, "type": x.type} for x in p.pets],
            "school": {"id": str(p.school.id), "name": p.school.name},
        }
    }

    def check(result: ExecutionResult) -> None:
        """Assert the result has no errors and the expected data."""
        assert result.errors is None, result.errors
        assert result.data == expected

    return Case("small", SCHEMA, make_document(SCHEMA, QUERY), root, check)


def build_fresh() -> Case:
    """Build the small query case, parsing the query again on every execution.

    Returns:
        The benchmark case.
    """
    return replace(build(), name="small-fresh", source=QUERY)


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
