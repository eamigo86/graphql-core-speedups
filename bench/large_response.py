"""Large response case: reproduces graphql-core issue 189 (5,000 persons)."""

from __future__ import annotations

import argparse

from graphql import ExecutionResult

from bench._harness import Case, make_document
from bench.schema import SCHEMA, Person, make_people, make_root

QUERY = (
    "{ people { id name lastname age address { street number } job { id org_name } "
    "partner { id name } pets { name type } school { id name } } }"
)


def _expected(p: Person) -> dict[str, object]:
    """Return the expected response dict for one person."""
    return {
        "id": str(p.id),
        "name": p.name,
        "lastname": p.lastname,
        "age": p.age,
        "address": {"street": p.address.street, "number": p.address.number},
        "job": {"id": str(p.job.id), "org_name": p.job.org_name},
        "partner": {"id": str(p.partner.id), "name": p.partner.name},
        "pets": [{"name": pet.name, "type": pet.type} for pet in p.pets],
        "school": {"id": str(p.school.id), "name": p.school.name},
    }


def build(n: int = 5000) -> Case:
    """Build the large response case.

    Args:
        n: Number of persons, one pet each.

    Returns:
        The benchmark case.
    """
    root = make_root(n)
    first = _expected(make_people(1)[0])

    def check(result: ExecutionResult) -> None:
        """Assert the result has no errors and the expected data."""
        assert result.errors is None, result.errors
        assert result.data is not None
        people = result.data["people"]
        assert len(people) == n
        assert people[0] == first

    return Case("large", SCHEMA, make_document(SCHEMA, QUERY), root, check)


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
