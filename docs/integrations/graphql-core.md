# graphql-core

The reference integration: plain graphql-core 3.3.2, run synchronously or asynchronously (async needs 0.2.0, unreleased).

## Install

=== "pip"

    ```bash
    pip install graphql-core-speedups
    ```

=== "uv"

    ```bash
    uv add graphql-core-speedups
    ```

This also installs graphql-core (`>=3.3.1,<3.4`) if it is missing. See [Installation](../installation.md).

## Use

Pass the class, not an instance:

```python
from graphql import build_schema, execute_sync, graphql_sync, parse
from graphql_core_speedups import FastExecutor

schema = build_schema("""
type Query { people: [Person!]! }
type Person { name: String! age: Int! }
""")


class Person:
    def __init__(self, name, age):
        self.name, self.age = name, age


root = {"people": [Person("Ada", 36), Person("Linus", 54)]}

# a parsed document
result = execute_sync(schema, parse("{ people { name age } }"), root, executor_class=FastExecutor)

# or a source string
result = graphql_sync(schema, "{ people { name age } }", root, executor_class=FastExecutor)
print(result.data)
```

Fields without a custom resolver are read from the objects (or dictionaries) by graphql-core's default
resolver and completed in Rust.

## Observed

| Entry point | Result equals plain | Native path, 0.1.0 (released) | Native path, 0.2.0 (unreleased) | How it was observed |
|-------------|---------------------|-------------------------------|---------------------------------|---------------------|
| `execute_sync` | yes | **yes** | **yes** | executor stayed `FastExecutor`; `execute_field` calls 5 → 1 |
| `graphql_sync` | yes | **yes** | **yes** | same |

Versions: graphql-core 3.3.2, graphql-core-speedups 0.1.0 (released) and 0.2.0 (built from the
`feat/framework-reach` branch, unreleased).

**0.3.0 measurement (unreleased).** Timed with and without `FastExecutor`, interleaved, large = 5,000
persons ([0.3.0 results](../v0.3/results.md)): `execute_sync` 18.199× large, 4.129× small, 9.651× mixed;
`execute` (async) 12.543× large, 1.930× small, 8.051× mixed. Native in every row.

!!! info "Async"
    `await graphql(...)` and `execute(...)` accept `executor_class=FastExecutor` too. With 0.1.0 they ran
    graphql-core's own code. With 0.2.0 (unreleased) `await graphql(...)` took the native path in the async
    Django, FastAPI and Litestar handlers of [Web frameworks](web-frameworks.md): graphql-core passes its own
    `is_awaitable`, which `FastExecutor` accepts, and an awaitable is completed like graphql-core completes it.
    `execute(...)` was not run on its own.
