# graphql-core

The reference integration: plain graphql-core 3.3.2, run synchronously.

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

| Entry point | Result equals plain | Native path | How it was observed |
|-------------|---------------------|-------------|---------------------|
| `execute_sync` | yes | **yes** | executor stayed `FastExecutor`; `execute_field` calls 5 → 1 |
| `graphql_sync` | yes | **yes** | same |

Versions: graphql-core 3.3.2, graphql-core-speedups 0.1.0.

!!! warning "Async"
    `await graphql(...)` and `execute(...)` accept `executor_class=FastExecutor` too, but run
    graphql-core's own code. See [Web frameworks](web-frameworks.md) for what that means in an ASGI app.
