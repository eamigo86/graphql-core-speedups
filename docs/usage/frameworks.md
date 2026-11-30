# Frameworks

The entry point differs per framework. Each one below was probed with `bench/frameworks.py`, which reports
whether the framework's users get the native path and why not.

| Framework | Entry point | Native path |
|-----------|-------------|-------------|
| graphql-core | `executor_class=FastExecutor` | yes |
| Ariadne 1.1.1 | `execution_context_class=FastExecutor` | yes |
| Strawberry 0.341.3 | `Fast(FastExecutor, StrawberryGraphQLCoreExecutionContext)` | no, same speed as Strawberry alone |
| django-graphex 4.4.0 | `executor_class=FastExecutor` on the view | no |
| graphene 3.4.3 | none | not compatible |

## graphql-core

```python
from graphql import execute_sync
from graphql_core_speedups import FastExecutor

result = execute_sync(schema, document, root_value, executor_class=FastExecutor)
```

## Ariadne

Ariadne leaves `resolve=None` on plain fields, so its schemas qualify.

```python
from ariadne import graphql_sync
from graphql_core_speedups import FastExecutor

ok, payload = graphql_sync(schema, data, execution_context_class=FastExecutor)
```

## Strawberry

Strawberry needs its own execution context, so combine the two classes:

```python
import strawberry
from strawberry.schema.schema import StrawberryGraphQLCoreExecutionContext
from graphql_core_speedups import FastExecutor


class Fast(FastExecutor, StrawberryGraphQLCoreExecutionContext): ...


schema = strawberry.Schema(query=Query, execution_context_class=Fast)
```

Strawberry always passes its own `is_awaitable`, which v0.1 does not support, so the native path is not
reached. The combined class is no slower than Strawberry alone: 1.01× in the gate (1,000 people with 3
friends each).

## django-graphex

```python
# urls.py
from django.urls import path
from django_graphex.views import GraphQLView
from graphql_core_speedups import FastExecutor

urlpatterns = [
    path("graphql/", GraphQLView.as_view(schema=schema, executor_class=FastExecutor)),
]
```

This works and returns the same results, but there is no speed-up yet. Two things block it, both in
django-graphex: every model field gets a private resolver closure, and the view passes
`is_awaitable=track_awaitable`.

## graphene

Not compatible: graphene 3.4.3 requires graphql-core `<3.3`, and this package needs 3.3.2.

## Any other framework executor

```python
class Executor(FastExecutor, TheirExecutor): ...
```

When an operation cannot use the native path, such a subclass also switches to graphql-core's own object and
list completion, and keeps its other overrides.

!!! warning "Overriding the hooks"
    A subclass that overrides `complete_object_value` or `complete_list_value` itself keeps
    `FastExecutor`'s hook, because its override must see every call. It pays for that on operations that
    cannot use the native path: 1.26× on introspection for the hook alone, before the cost of its own
    override.
