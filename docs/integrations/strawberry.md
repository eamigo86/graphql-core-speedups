# Strawberry

Strawberry 0.341.3 runs on graphql-core 3.3.2. `FastExecutor` works with it and returns identical results,
but Strawberry does not reach the native path today.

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

| Entry point | Result equals plain | Native path | How it was observed |
|-------------|---------------------|-------------|---------------------|
| `schema.execute_sync` | yes | no | executor became `_FallbackFast`; `execute_field` calls 5 → 5 |
| `await schema.execute` | yes | no | same |

Versions: strawberry-graphql 0.341.3, graphql-core 3.3.2, graphql-core-speedups 0.1.0.

Strawberry always passes its own `is_awaitable` (`optimized_is_awaitable`), even from `execute_sync`, and
v0.1 runs natively only with graphql-core's synchronous sentinel. Strawberry also gives every field a
resolver (`_get_basic_result`) and sets `is_type_of` on types that implement an interface, which v0.1 does
not support natively either.

**The cost.** The combined class is no slower than Strawberry alone: 1.01× in the gate (1,000 people with 3
friends each, `Schema.execute_sync`, interleaved; target 0.95× or better). When the native path is not
available, the combined class switches to graphql-core's own object and list completion
(`_FallbackFast`) and keeps Strawberry's `build_resolve_info`. See
[Framework reach](../v0.1/results.md#framework-reach).

!!! note "Possible future work"
    Support for an `is_awaitable` hook in `FastExecutor` and for native `is_type_of` is listed under
    [Limitations](../usage/limitations.md#not-in-v01). Nothing is promised.
