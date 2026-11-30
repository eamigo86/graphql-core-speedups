# django-graphex

[django-graphex](https://github.com/eamigo86/django-graphex) 4.4.0 builds GraphQL schemas from Django
models on graphql-core 3.3 (it requires `graphql-core>=3.3.1,<3.4`, the same range as `graphql-core-speedups`).
`FastExecutor` plugs into its views and returns identical results.

!!! warning "No speed-up yet"
    With django-graphex 4.4.0 the native path is **not** reached, for two reasons that sit in
    django-graphex. See [What reaches the native path](#what-reaches-the-native-path). The steps below are
    safe to follow: results are identical. They prepare the setup for the day the blockers go away.

## Install

=== "pip"

    ```bash
    pip install django-graphex graphql-core-speedups
    ```

=== "uv"

    ```bash
    uv add django-graphex graphql-core-speedups
    ```

django-graphex needs Python 3.12 or newer and Django 5.2 or newer. Observed here with django-graphex 4.4.0,
Django 6.1.3, graphql-core 3.3.2 and graphql-core-speedups 0.1.0.

## Settings

Nothing in `settings.py` is required for `FastExecutor`. Adding the app is recommended by django-graphex
(at startup it compiles your registered `InputType` subclasses, and the `graphql_schema` management
command needs it):

```python
# settings.py
INSTALLED_APPS = [
    # ...
    "django.contrib.contenttypes",
    "django_graphex",
]
```

There is **no settings-level way to set the executor class**. The `DJANGO_GRAPHEX` dictionary has no key for
it (none of its keys mentions an executor or a backend). Pass it to the view, as below.

## Wire the view

```python
# urls.py
from django.urls import path
from django_graphex.views import GraphQLView
from graphql_core_speedups import FastExecutor

from myapp.schema import schema  # your DjangoGraphQLSchema

urlpatterns = [
    path("graphql/", GraphQLView.as_view(schema=schema, executor_class=FastExecutor)),
]
```

`executor_class` is also accepted by the constructor and as a class attribute on a subclass. An explicit
argument overrides the attribute. The older `execution_context_class=` spelling is an alias for it.

```python
class FastGraphQLView(GraphQLView):
    executor_class = FastExecutor
```

The same keyword works on `AuthenticatedGraphQLView`. Observed: the view built with `FastExecutor` returned
HTTP 200 and the same JSON as the view without it, through `as_view(...)`, through a subclass attribute and
through a URLconf with Django's test client.

## Async

django-graphex has no async HTTP view. All its HTTP views execute synchronously: if a resolver, middleware
or execution backend produces an awaitable, the view answers with HTTP 500 and a GraphQL error
("Async execution is not supported by this HTTP view"). Observed with an `async def` resolver: HTTP 500 with that message. Under an ASGI
server, Django runs the synchronous view in a thread. Observed through Django's `AsyncClient`: HTTP 200, the
same result as the synchronous call, and the same executor outcome (not native, see below).

## What reaches the native path

Nothing in a model-backed schema, today. Two independent blockers, both verified against 4.4.0:

1. **Every model field gets a private resolver closure.** Each field of `BookType` (`id`, `title`, `pages`,
   `author`, ...) has `resolve = _to_graphql_field.<locals>._default_resolver`. The native path requires
   graphql-core's default resolver, so these fields stay in graphql-core. Relation list fields use
   `partial(DjangoNestedListObjectField.list_resolver)`; choices fields use
   `_compile_choices_enum_field.<locals>._default_resolver`
   (see `bench/results/v0.1/frameworks/django-graphex.txt` for every field kind).
2. **The view passes `is_awaitable=track_awaitable`.** The view runs graphql-core with its own
   `track_awaitable` predicate (to close unstarted coroutines). `FastExecutor` takes the native path only
   when `is_awaitable` is graphql-core's synchronous sentinel, so every execution through the view falls
   back, even for a schema with no model fields.

The second point was checked with a schema that has no resolver closures: a plain `ObjectType` with
`CharField` and `IntField`, whose `resolve` is graphql-core's `default_field_resolver`.

| Execution | Result equals plain | Native path | How it was observed |
|-----------|---------------------|-------------|---------------------|
| Model schema, `GraphQLView.as_view(executor_class=FastExecutor)` | yes | no | executor became `_FallbackExecutor`; `execute_field` calls 21 → 21; `is_awaitable` was `track_awaitable` |
| Same view as a subclass with `executor_class = FastExecutor` | yes | no | same |
| Plain (non-model) schema through the view | yes | no | executor became `_FallbackExecutor`; calls 3 → 3 |
| Same plain schema, `graphql_sync(schema.graphql_schema, ..., executor_class=FastExecutor)`, **without the view** | yes | **yes** | executor stayed `FastExecutor`; calls 3 → 1 |

The last row shows that the blocker is the view, not django-graphex's schema objects. It also bypasses what
the view provides (validation, caching, depth and cost limits, error formatting, atomic mutations), so it is
a diagnostic, not a recommendation.

## What you get today

- Identical results.
- No speed-up: the executor is built, then falls back to graphql-core's own completion.
- The cost of building `FastExecutor` and falling back through django-graphex's view: **not measured**. The
  only measured fallback overhead is for introspection (0.99×) and for Strawberry's own executor (1.01×);
  see [Framework reach](../v0.1/results.md#framework-reach). Do not read either as a django-graphex figure.

## How to check that it is active

Swap `FastExecutor` for the `CheckedExecutor` from
[Check that the native path is active](index.md#check-that-the-native-path-is-active) and send one request:

```python
GraphQLView.as_view(schema=schema, executor_class=CheckedExecutor)
```

With django-graphex 4.4.0 it prints `native path: False` for the model schema, and for the plain schema too.
`True` would mean django-graphex or this package changed.

## Troubleshooting

| Symptom | Cause | What to do |
|---------|-------|------------|
| `ImproperlyConfigured`: `executor_class and execution_context_class must reference the same class` | both arguments given, with different classes (observed) | pass only `executor_class` |
| HTTP 500 with "Async execution is not supported by this HTTP view" | a resolver or middleware returns an awaitable (observed with an `async def` resolver) | make it synchronous; `FastExecutor` is not the cause |
| Results are right but nothing is faster | expected today (see above) | none yet |

## Possible future work

v0.1 found two things that would have to change before django-graphex benefits:

- django-graphex would give plain scalar model fields graphql-core's default resolver (or no resolver)
  instead of a private closure, where reading the attribute is equivalent.
- The view would need to execute synchronously with graphql-core's own `is_awaitable`, or
  `FastExecutor` would need to support an `is_awaitable` hook (RFC v0.2 scope).

These are options, not plans, and neither project has committed to them. django-graphex was not modified.
See [Framework reach](../v0.1/results.md#framework-reach) and [Limitations](../usage/limitations.md).
