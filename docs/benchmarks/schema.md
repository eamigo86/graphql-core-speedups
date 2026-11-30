# Schema and data

The benchmarks run against one schema and deterministic data, so every figure can be reproduced and every
result checked. The code is in `bench/`: `schema.py` (types and data), `large_response.py`, `small_query.py`,
`mixed.py` and `_harness.py`. What follows is taken from those files; docstrings are shortened.

Every field of the schema uses graphql-core's **default resolver** (`resolve` is `None`), and the data are
plain Python objects, so the default resolver reads their attributes.

## The schema

```graphql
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
```

It is built with `build_schema(SDL)`. A `Person` has nine fields: four scalars, four single nested objects
and one list (`pets`).

## The data

Plain dataclasses, with the enum stored as its name:

```python
from dataclasses import dataclass

PET_TYPES = ("DOG", "CAT", "BIRD")


@dataclass(slots=True)
class Address:
    street: str
    number: int


@dataclass(slots=True)
class Job:
    id: int
    org_name: str


@dataclass(slots=True)
class Partner:
    id: int
    name: str


@dataclass(slots=True)
class Pet:
    name: str
    type: str  # the enum name


@dataclass(slots=True)
class School:
    id: int
    name: str


@dataclass(slots=True)
class Person:
    id: int
    name: str
    lastname: str
    age: int
    address: Address
    job: Job
    partner: Partner
    pets: list[Pet]
    school: School
```

Values derive from the index, so runs are repeatable:

```python
def make_people(n: int, pets_per_person: int = 1) -> list[Person]:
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
    people = make_people(n)
    return {"people": people, "person": people[0]}  # person is the first person
```

For example, `make_people(1)[0]` is person `0`: name `name-0`, age 18, address `street-0` number 0, one pet
`pet-0-0` of type `DOG`.

## The cases

Each case has a query, a root value and a check that the result has no errors and exactly the expected data.
Each is linked to its figure in [v0.1 results](../v0.1/results.md).

### Large response

Reproduces graphql-core issue 189: 5,000 persons, one pet each, selecting all nine `Person` fields with
their nested fields. Result: [14.50×](../v0.1/results.md#results) (13.36× to 14.50× across v0.1 runs).

```graphql
{ people { id name lastname age address { street number } job { id org_name } partner { id name } pets { name type } school { id name } } }
```

The root value is `make_root(5000)`. The expected data are built from the same objects, with `ID` fields
as strings:

```python
{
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
```

### Small query

One person, 17 fields, with `partner` left out. Result: [4.37×](../v0.1/results.md#results).

```graphql
{ person { id name lastname age address { street number } job { id org_name } pets { name type } school { id name } } }
```

The root value is `make_root(1)`.

### Mixed: custom resolvers

The large query on a schema where `Person.name` and `Pet.name` have a custom resolver. Result with the
released 0.1.0: [1.47×](../v0.1/results.md#mixed-schema); with 0.2.0 (unreleased): see the
[benchmarks overview](../benchmarks.md#020-unreleased).

```python
from graphql import build_schema


def resolve_name(obj, _info):
    return obj.name


schema = build_schema(SDL)
for type_name in ("Person", "Pet"):
    schema.type_map[type_name].fields["name"].resolve = resolve_name
```

The query, root value (`make_root(5000)`) and expected data are those of the large case. With 0.1.0, every
`Person` and every `Pet` was completed by graphql-core, because one of its fields has a custom resolver; only
the `address`, `job`, `partner` and `school` objects below were native (4 native subtrees per person, 20,000
entered from graphql-core per execution). With 0.2.0 (unreleased) `Person` and `Pet` are mixed objects: their
plain fields are read natively and only `name` goes to graphql-core's `execute_field`.

The `mixed-marked` case of `bench/mixed.py` is the same schema with the resolver marked as the attribute read
it is (`("attr", "name", "getattr_strict")`, see [Markers](../usage/markers.md)), so nothing below the root
field reaches graphql-core.

### Introspection

The fallback case: graphql-core's full introspection query over a generated schema of 10,000 linked object
types (`type T<i> { id: ID! name: String count(first: Int = 10): Int next: T<i+1> list: [T<i>!] }`). Every
introspection field has an explicit resolver, so nothing can run natively. Result:
[0.99×, 1.5 % slower](../v0.1/results.md#fallback-overhead). It is built by `bench/introspection.py`, not by
the files above; `bench/overhead.py` compares four executors on it.

## The harness

`bench/_harness.py` wraps each case in a `Case`: the schema, a parsed and validated document, the root value
and the check. Execution is synchronous:

```python
graphql.execute_sync(schema, document, root_value, executor_class=executor_class)
```

with `executor_class=None` for plain graphql-core and `FastExecutor` for the accelerator. The two are timed
interleaved in one process, after checking that they return identical results. The setup is the one in
[Benchmarks](../benchmarks.md): 1 warm-up and 11 measured samples, medians reported. The commands to
reproduce every number are in [Quick path](../v0.1/results.md#quick-path-reproduce-every-number).

## Run it yourself

The cases run against the released package. From a checkout of the repository:

```bash
uv run --no-project --python 3.12 --with graphql-core-speedups==0.1.0 python -c "
from bench import large_response, mixed, small_query
from graphql_core_speedups import FastExecutor
for case in (small_query.build(), large_response.build(200), mixed.build(200)):
    case.check(case.execute())
    case.check(case.execute(FastExecutor))
    print(case.name, 'ok')
"
```

Observed with graphql-core 3.3.2 and graphql-core-speedups 0.1.0: for `small`, `large` (200 persons) and
`mixed` (200 persons) both checks pass and the two results are identical. `execute_field` calls, plain →
fast, were 17 → 1 (small), 3,801 → 1 (large) and 3,801 → 2,201 (mixed): the native path completes the
whole response in the large case, and only the four object subtrees per person in the mixed case.
