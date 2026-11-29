"""Shared schema and deterministic data for the benchmarks.

Every field uses graphql-core's default resolver.
"""

from __future__ import annotations

from dataclasses import dataclass

from graphql import GraphQLSchema, build_schema

SDL = """
type Query { people: [Person!]! person: Person! }
type Person {
  id: ID! name: String! lastname: String! age: Int! address: Address! job: Job!
  partner: Partner! pets: [Pet!]! school: School!
}
type Address { street: String! number: Int! }
type Job { id: ID! org_name: String! }
type Partner { id: ID! name: String! }
enum PetType { DOG CAT BIRD }
type Pet { name: String! type: PetType! }
type School { id: ID! name: String! }
"""

SCHEMA: GraphQLSchema = build_schema(SDL)

PET_TYPES = ("DOG", "CAT", "BIRD")


@dataclass(slots=True)
class Address:
    """Street address."""

    street: str
    number: int


@dataclass(slots=True)
class Job:
    """Employment."""

    id: int
    org_name: str


@dataclass(slots=True)
class Partner:
    """Partner of a person."""

    id: int
    name: str


@dataclass(slots=True)
class Pet:
    """A pet; ``type`` is the enum name."""

    name: str
    type: str


@dataclass(slots=True)
class School:
    """School attended."""

    id: int
    name: str


@dataclass(slots=True)
class Person:
    """A person with nested objects."""

    id: int
    name: str
    lastname: str
    age: int
    address: Address
    job: Job
    partner: Partner
    pets: list[Pet]
    school: School


def make_people(n: int, pets_per_person: int = 1) -> list[Person]:
    """Build ``n`` deterministic people.

    Args:
        n: Number of people.
        pets_per_person: Pets for each person.

    Returns:
        The people, with values derived from the index.
    """
    return [
        Person(
            id=i,
            name=f"name-{i}",
            lastname=f"lastname-{i}",
            age=18 + i % 70,
            address=Address(street=f"street-{i}", number=i % 500),
            job=Job(id=1_000_000 + i, org_name=f"org-{i}"),
            partner=Partner(id=2_000_000 + i, name=f"partner-{i}"),
            pets=[
                Pet(name=f"pet-{i}-{j}", type=PET_TYPES[(i + j) % len(PET_TYPES)])
                for j in range(pets_per_person)
            ],
            school=School(id=3_000_000 + i, name=f"school-{i}"),
        )
        for i in range(n)
    ]


def make_root(n: int) -> dict[str, object]:
    """Build the root value for ``n`` people.

    Args:
        n: Number of people.

    Returns:
        A mapping with ``people`` and ``person`` (the first person).
    """
    people = make_people(n)
    return {"people": people, "person": people[0]}
