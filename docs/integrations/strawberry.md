# Strawberry

Strawberry 0.341.3 runs on graphql-core 3.3.2. `FastExecutor` works with it and returns identical results,
but Strawberry does not reach the native path, with the released 0.1.0 or with 0.2.0 and 0.3.0 (unreleased).

## Install

=== "pip"

    ```bash
    pip install strawberry-graphql graphql-core-speedups
    ```

=== "uv"

    ```bash
    uv add strawberry-graphql graphql-core-speedups
    ```

## Use

Strawberry needs its own execution context, so combine the two classes:

```python
import strawberry
from strawberry.schema.schema import StrawberryGraphQLCoreExecutionContext
from graphql_core_speedups import FastExecutor


class Fast(FastExecutor, StrawberryGraphQLCoreExecutionContext): ...


@strawberry.type
class Person:
    name: str
    age: int


@strawberry.type
class Query:
    @strawberry.field
    def people(self) -> list[Person]:
        return [Person(name="Ada", age=36), Person(name="Linus", age=54)]


schema = strawberry.Schema(query=Query, execution_context_class=Fast)
result = schema.execute_sync("{ people { name age } }")
print(result.data)
```

The same `schema` works with Strawberry's routers and views; see
[Web frameworks](web-frameworks.md).

## What you get today

Identical results and no speed-up. Observed:

| Entry point | Result equals plain | Native path, 0.1.0 (released) | Native path, 0.2.0 (unreleased) | How it was observed |
|-------------|---------------------|-------------------------------|---------------------------------|---------------------|
| `schema.execute_sync` | yes | no | no | executor became `_FallbackFast`; `execute_field` calls 5 → 5 |
| `await schema.execute` | yes | no | no | same |
| FastAPI `GraphQLRouter`, Django `GraphQLView`, Litestar controller | yes | no | no | executor became `_FallbackFast` with `optimized_is_awaitable`; calls 5 |

Versions: strawberry-graphql 0.341.3, graphql-core 3.3.2, graphql-core-speedups 0.1.0 (released) and 0.2.0
(built from the `feat/framework-reach` branch, unreleased).

Strawberry always passes its own `is_awaitable` (`optimized_is_awaitable`), even from `execute_sync`. 0.2.0
accepts the sync sentinel, graphql-core's own hook and a [marked](../usage/markers.md#is_awaitable-hooks) hook,
and Strawberry's is unmarked, so the whole operation stays in graphql-core. Its objects would have no native
field either: every field gets a resolver (`_get_basic_result`), which is unmarked, so each field would be
delegated.

**0.3.0 measurement (unreleased).** Timed with and without `FastExecutor`, Strawberry 0.341.3, interleaved,
large = 5,000 persons ([0.3.0 results](../v0.3/results.md)):

| Variant | Large | Small | Mixed | Native |
|---------|------:|------:|------:|:------:|
| (a) as shipped, `execute_sync` | 0.994× | 0.998× | 0.997× | no |
| (a) as shipped, `execute` (async) | 0.998× | 1.014× | 0.979× | no |
| (b) markers applied by the harness, `execute_sync`: **potential, not Strawberry's current behaviour** | 16.963× | 1.056× | 5.749× | yes |
| (b) the same, `execute` (async) | 16.927× | 1.045× | 5.594× | yes |

Strawberry gains nothing until it marks its resolvers and hook. Row (b) is a simulation: the harness set the
markers; Strawberry does not.

**The cost.** The combined class is no slower than Strawberry alone: 1.01× in the gate (1,000 people with 3
friends each, `Schema.execute_sync`, interleaved; target 0.95× or better). When the native path is not
available, the combined class switches to graphql-core's own object and list completion
(`_FallbackFast`) and keeps Strawberry's `build_resolve_info`. See
[Framework reach](../v0.1/results.md#framework-reach).

## What would make it native

0.2.0 (unreleased) reads `is_type_of` natively, which removes one blocker. Two things in Strawberry would
still have to carry a [marker](../usage/markers.md):

- `_get_basic_result`, the resolver of basic fields, would carry `("attr", name, "getattr_strict")` for the
  field's Python name. It calls `field.get_result`, which for a basic field reads the attribute with
  Strawberry's configurable `default_resolver`; the marker is true only for the default, `getattr`;
- `optimized_is_awaitable` would carry `("is_awaitable", "builtins_not_awaitable")`. In 0.341.3 it returns
  False for exact `None`, `bool`, `int`, `float`, `str`, `list`, `tuple` and `dict` values (among others)
  before falling back to graphql-core's own check, which is what the marker promises.

This is a description of what the executor checks, not a plan or a request: Strawberry was not modified,
and nothing is promised from its maintainers.
