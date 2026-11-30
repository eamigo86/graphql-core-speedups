# Quick Start

Pass `FastExecutor` as the executor class. Nothing else in your schema or resolvers changes.

```python
from graphql import build_schema, execute_sync, graphql_sync, parse
from graphql_core_speedups import FastExecutor

schema = build_schema("type Query { items: [Item!]! } type Item { name: String! n: Int! }")
root = {"items": [{"name": f"item-{k}", "n": k} for k in range(3)]}

document = parse("{ items { name n } }")
result = execute_sync(schema, document, root, executor_class=FastExecutor)
print(result.data)

# or from a source string
result = graphql_sync(schema, "{ items { name n } }", root, executor_class=FastExecutor)
```

Fields without a custom resolver, here read from the dictionaries by graphql-core's default resolver, are
completed in Rust.

!!! tip "To get the speed-up"
    Keep most of the response on graphql-core's default resolver and run synchronously. Each custom resolver
    hands control back to Python. See [How it works](usage/how-it-works.md) for the exact conditions.

Using a library or a web framework? See [Integrations](integrations/index.md).
