# Ariadne

Ariadne 1.1.1 runs on graphql-core 3.3.2 and leaves `resolve=None` on plain fields, so its schemas qualify
for the native path.

## Install

=== "pip"

    ```bash
    pip install ariadne graphql-core-speedups
    ```

=== "uv"

    ```bash
    uv add ariadne graphql-core-speedups
    ```

## Use: `graphql_sync`

```python
from ariadne import QueryType, graphql_sync, make_executable_schema
from graphql_core_speedups import FastExecutor

type_defs = """
type Query { people: [Person!]! }
type Person { name: String! age: Int! }
"""
query = QueryType()


@query.field("people")
def resolve_people(*_):
    return [{"name": "Ada", "age": 36}, {"name": "Linus", "age": 54}]


schema = make_executable_schema(type_defs, query)
data = {"query": "{ people { name age } }"}

ok, payload = graphql_sync(schema, data, execution_context_class=FastExecutor)
print(ok, payload)
```

Ariadne calls the argument `execution_context_class`; it accepts a graphql-core 3.3 `Executor` subclass.
`Query.people` has a resolver, so graphql-core calls it. The `Person` fields have none and are completed
natively.

## Use: the ASGI app

```python
from ariadne.asgi import GraphQL
from graphql_core_speedups import FastExecutor

app = GraphQL(schema, execution_context_class=FastExecutor)
```

This works and returns the same payload as `GraphQL(schema)`. It executes asynchronously: with 0.1.0 that meant
no native path; with 0.2.0 (unreleased) it is native. With 0.1.0, the native path in an ASGI stack needed
`graphql_sync` from a sync handler; see [Web frameworks](web-frameworks.md).

## Observed

| Entry point | Result equals plain | Native path, 0.1.0 (released) | Native path, 0.2.0 (unreleased) | How it was observed |
|-------------|---------------------|-------------------------------|---------------------------------|---------------------|
| `graphql_sync(..., execution_context_class=FastExecutor)` | yes | **yes** | **yes** | executor stayed `FastExecutor`; `execute_field` calls 5 → 1 |
| `await graphql(..., execution_context_class=FastExecutor)` | yes | no | **yes** | 0.1.0: executor became `_FallbackExecutor`, calls 5 → 5. 0.2.0: executor stayed `FastExecutor` with graphql-core's `is_awaitable`, calls 5 → 1 |
| `ariadne.asgi.GraphQL(..., execution_context_class=FastExecutor)` | yes (HTTP 200, same JSON) | no | **yes** | 0.1.0: executor became `_FallbackExecutor`. 0.2.0: executor stayed `FastExecutor` (`is_awaitable`) |

Versions: ariadne 1.1.1, graphql-core 3.3.2, graphql-core-speedups 0.1.0 (released) and 0.2.0 (built from the
`feat/framework-reach` branch, unreleased). The v0.1 probe output is in
`bench/results/v0.1/frameworks/ariadne.txt`, the 0.2.0 one in `bench/results/v0.2/frameworks/ariadne.txt`.

**0.3.0 measurement (unreleased).** Ariadne 1.1.1, timed with and without `FastExecutor`, interleaved, large =
5,000 persons ([0.3.0 results](../v0.3/results.md)); `execute_field` 95,001 → 1 on large:

| Entry point | Large | Small | Mixed |
|-------------|------:|------:|------:|
| `graphql_sync` | 16.969× | 1.090× | 8.784× |
| `graphql` (async) | 11.979× | 1.077× | 7.427× |

Small queries gain little because parsing and validation dominate (610.233 µs without `FastExecutor`). With
0.3.0, custom resolvers on `Person.name` and `Pet.name` (`mixed`) stay in the native walk.

!!! tip "Keep fields on the default resolver"
    The speed-up depends on how much of the response avoids custom resolvers. A resolver on `Query.people`
    costs one Python call; a resolver on every field leaves nothing for Rust. See the mixed case in
    [Schema and data](../benchmarks/schema.md#mixed-custom-resolvers).
