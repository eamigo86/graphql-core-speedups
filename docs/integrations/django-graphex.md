# django-graphex

[django-graphex](https://github.com/eamigo86/django-graphex) 4.6.0 builds GraphQL schemas from Django
models on graphql-core 3.3 (it requires `graphql-core>=3.3.1,<3.4`, the same range as `graphql-core-speedups`).
`FastExecutor` plugs into its views and returns identical results. Release 4.5.0 ships the
[markers](../usage/markers.md) (PR #271) and the middleware scoping (PR #273) described below, and needs
`graphql-core-speedups` 0.3.0 or later; 4.6.0 also marks forward foreign-key and one-to-one fields as plain reads
(PR #278). `graphql-core-speedups` 0.3.1 is the version measured with the code released as 4.6.1 and is faster for alternating object types.

!!! warning "Verdict: a small gain from this library; django-graphex's own scoping gains more"
    - **Install `django-graphex>=4.6.0` and `graphql-core-speedups>=0.3.1` and pass `executor_class=FastExecutor`.**
      From 4.5.0 the native path is reached when the stock middleware is scoped away for the document (or with
      `middleware=[]`); any other middleware still disables it. The Linux figures below are from django-graphex at `24f9081` (the code
      released as 4.6.1); the M3 Max figures were measured on the PR branches and on 4.4.0, **not on a released package**.
    - **As 4.4.0 shipped (without the markers or the scoping): no gain.** The native path was not reached: 0.995× large,
      0.968× small, `execute_field` 2002 → 2002. Its resolvers and its `is_awaitable` hook carried no
      [markers](../usage/markers.md). Any `DJANGO_GRAPHEX["MIDDLEWARE"]` entry also disables the native path:
      the playground configures 3 (`failing conditions: ['no middleware']`, 1143 → 1143). django-graphex
      itself configures none by default.
    - **With the middleware scoping of
      [django-graphex PR #273](https://github.com/eamigo86/django-graphex/pull/273) (shipped in 4.5.0;
      measured at the PR's commit),** the playground's real middleware settings open the native path
      (`failing conditions: none`).
      Large: 1.103× from `FastExecutor` (31.721 → 28.767 ms) and 1.000× small. **Scoping alone is 1.431× on
      large** (45.391 → 31.721 ms): it is django-graphex's change, every django-graphex user gets it, and no
      library is needed. Scoping plus `FastExecutor` is 1.578× against the view before scoping. The middleware
      cost was mostly django-graphex's own per-field observer (11.665 ms of 13.800 ms).
    - **With the markers of django-graphex PR #271 (shipped in 4.5.0; measured on the PR branch) and
      `middleware=[]`:** about 1.1× large
      (1.11×) and 1.03× small in django-graphex's playground, and 1.67× only on the harness's model schema at its
      largest size (1.040× small). The ORM and the view dominate the request, and `FastExecutor` replaces only
      execution.
    - **django-graphex at `24f9081` (the code released as 4.6.1, installed from GitHub) with `middleware=[]` and the page size raised to 5,000, with `graphql-core-speedups` 0.3.1 (Linux, three GitHub-hosted runs):
      1.92–2.35× large, 1.05× small** (`execute_field` 100,002 → 1). django-graphex pages lists by 100
      by default (`DEFAULT_PAGE_SIZE = 100`), so at the default the harness query returned 100 of the 5,000
      persons (`execute_field` 2002 → 1); the PR #271 figures below were measured at that default. The native path
      saves 251.6–384.4 ms of the request, and the ORM and django-graphex's own layer are the rest.
      A Django + ORM control that loads the same 5,000 persons gains 2.27–2.54× large, so the ORM bounds
      both. With `FastExecutor`, about two thirds of django-graphex's request is the ORM (148.0–182.9 ms), most of the
      rest is `execute` (60.7–81.8 ms, including django-graphex's list resolvers, which are still unmarked) and `json.dumps` is
      4.7–5.0 % ([profile](../v0.3/results.md#where-django-graphexs-request-goes))
    - **The gain from this library is small:** about 1.1× on large responses (1.103× on the playground), and
      nothing on small ones. Install it for large responses; the scoping shipped in 4.5.0 gains more and needs no
      library. The reason for every number is in
      [Why each case gains, or not](../v0.3/results.md#why-each-case-gains-or-not).
    - The steps below are safe to follow: results are identical.

## Install

=== "pip"

    ```bash
    pip install "django-graphex>=4.6.0" "graphql-core-speedups>=0.3.1"
    ```

=== "uv"

    ```bash
    uv add "django-graphex>=4.6.0" "graphql-core-speedups>=0.3.1"
    ```

django-graphex needs Python 3.12 or newer and Django 5.2 or newer. Observed here with django-graphex 4.4.0 (the PR branches for the markers and the scoping),
Django 6.1.3, graphql-core 3.3.2 and graphql-core-speedups 0.1.0 (released); the 0.2.0 re-run used a build of the
`feat/framework-reach` branch.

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

In 4.4.0, nothing in a model-backed schema; the two blockers below are what 4.5.0's markers remove. Both were verified
against 4.4.0 and unchanged by 0.2.0, because 0.2.0 reads a resolver natively only with a marker:

1. **Every model field gets a private resolver closure.** Each field of `BookType` (`id`, `title`, `pages`,
   `author`, ...) has `resolve = _to_graphql_field.<locals>._default_resolver`. The native path requires
   graphql-core's default resolver, so these fields stay in graphql-core. Relation list fields use
   `partial(DjangoNestedListObjectField.list_resolver)`; choices fields use
   `_compile_choices_enum_field.<locals>._default_resolver`
   (see `bench/results/v0.1/frameworks/django-graphex.txt` for every field kind, and
   `bench/results/v0.2/frameworks/django-graphex.txt` for the 0.2.0 probe). With 0.2.0 a resolver of that
   kind would be read natively if it carried `("attr", name, "dict_or_getattr_none")`, which is exactly what
   the closure does for a plain scalar; 4.4.0 did not set it, 4.5.0 does.
2. **The view passes `is_awaitable=track_awaitable`.** The view runs graphql-core with its own
   `track_awaitable` predicate (to close unstarted coroutines). `FastExecutor` takes the native path only
   when `is_awaitable` is graphql-core's synchronous sentinel, graphql-core's own, or a hook with the
   [`is_awaitable` marker](../usage/markers.md#is_awaitable-hooks); `track_awaitable` had none in 4.4.0, so every execution
   through the view fell back, even for a schema with no model fields.

The second point was checked with a schema that has no resolver closures: a plain `ObjectType` with
`CharField` and `IntField`, whose `resolve` is graphql-core's `default_field_resolver`.

| Execution | Result equals plain | Native path, 0.1.0 (released) | Native path, 0.2.0 | How it was observed |
|-----------|---------------------|-------------------------------|---------------------------------|---------------------|
| Model schema, `GraphQLView.as_view(executor_class=FastExecutor)` | yes | no | no | executor became `_FallbackExecutor`; `execute_field` calls 21 → 21; `is_awaitable` was `track_awaitable` |
| Same view as a subclass with `executor_class = FastExecutor` | yes | no | no | same |
| Plain (non-model) schema through the view | yes | no | no | executor became `_FallbackExecutor`; calls 3 → 3 |
| Same plain schema, `graphql_sync(schema.graphql_schema, ..., executor_class=FastExecutor)`, **without the view** | yes | **yes** | **yes** | executor stayed `FastExecutor`; calls 3 → 1 |

This table and the checks above: django-graphex 4.4.0 from PyPI, Django 6.1.3, graphql-core 3.3.2.

The last row shows that the blocker is the view, not django-graphex's schema objects. It also bypasses what
the view provides (validation, caching, depth and cost limits, error formatting, atomic mutations), so it is
a diagnostic, not a recommendation.

## What you get today

- Identical results.
- With 4.5.0 and `graphql-core-speedups` 0.3.0 or later, the native path is reached when the stock middleware is
  scoped away for the document, or with `middleware=[]`; any other middleware still disables it. The M3 Max
  figures below were measured on the PR branches, not on a released package; the Linux figures above are from the code released as 4.6.1 (`24f9081`).
- No speed-up with 4.4.0: the executor is built, then falls back to graphql-core's own completion.
- The cost of building `FastExecutor` and falling back through django-graphex's view: **not measured**. The
  only measured fallback overhead is for introspection (0.99×) and for Strawberry's own executor (1.01×);
  see [Framework reach](../v0.1/results.md#framework-reach). Do not read either as a django-graphex figure.

## How to check that it is active

Swap `FastExecutor` for the `CheckedExecutor` from
[Check that the native path is active](index.md#check-that-the-native-path-is-active) and send one request:

```python
GraphQLView.as_view(schema=schema, executor_class=CheckedExecutor)
```

With django-graphex 4.4.0 it printed `native path: False` for the model schema, and for the plain schema too,
with 0.1.0 and with 0.2.0. With 4.5.0 and 0.3.0 or later, expect `True` for a document the middleware does not
apply to (or with `middleware=[]`); `False` means middleware still applies, or an older version of either package.

## Troubleshooting

| Symptom | Cause | What to do |
|---------|-------|------------|
| `ImproperlyConfigured`: `executor_class and execution_context_class must reference the same class` | both arguments given, with different classes (observed) | pass only `executor_class` |
| HTTP 500 with "Async execution is not supported by this HTTP view" | a resolver or middleware returns an awaitable (observed with an `async def` resolver) | make it synchronous; `FastExecutor` is not the cause |
| Results are right but nothing is faster | expected with 4.4.0 or earlier, with `graphql-core-speedups` older than 0.3.0, and with 4.5.0 while a middleware still applies to the document (see above) | upgrade to `django-graphex>=4.6.0` and `graphql-core-speedups>=0.3.1`, or pass `middleware=[]` if you can drop its middleware |

## Markers (shipped in 4.5.0)

What `FastExecutor` needs from django-graphex is on the django-graphex side. It was developed in a pull request
(django-graphex PR #271, branch `feat/speedups-markers`) that is not part of this repository, and shipped in 4.5.0:

- the plain closures marked `("attr", name, "dict_or_getattr_none")`;
- `track_awaitable` marked `("is_awaitable", "builtins_not_awaitable")`.

The contract is in [Markers](../usage/markers.md). The observations above for 4.4.0 stand for 4.4.0 and earlier.
django-graphex's page for the integration is
[graphql-core-speedups](https://eamigo86.github.io/django-graphex/usage/graphql-core-speedups/).

### Measured with the markers (0.3.0)

These are the Apple M3 Max figures from the PR #271 branch, at django-graphex's default page size: the large query
returned 100 of the 5,000 persons. The Linux measurement of django-graphex at `24f9081` (the code released as 4.6.1) with the page size raised to 5,000
(1.92–2.35× large) is [here](../v0.3/results.md#per-framework).

`graphql-core-speedups` 0.3.0 with django-graphex from the markers branch (commit `f70e895`, the PR #271 that shipped in 4.5.0; not the 4.5.0 package),
through the real `GraphQLView` with `middleware=[]`, a model schema in in-memory SQLite, timed with and without
`FastExecutor`, interleaved ([0.3.0 results](../v0.3/results.md)). Custom resolvers are called natively, so
the whole model schema is native, `execute_field` 2002 → 1:

| Workload | Without | With | Speed-up |
|----------|--------:|-----:|---------:|
| Large (5,000 persons) | 8.470 ms | 5.082 ms | 1.667× |
| Small | 1.321 ms | 1.270 ms | 1.040× |
| Mixed | 8.449 ms | 5.044 ms | 1.675× |

The gain is small compared with the library's because the ORM and the view dominate: the native path saves 3.388 ms of an 8.470 ms request (40.0 %). See [Why each case gains, or not](../v0.3/results.md#why-each-case-gains-or-not). django-graphex's own
playground benchmark (CPython 3.14.0, GC enabled, 11 recorded rounds; django-graphex `e458452`) gives 1.11× on its large
query with `middleware=[]` (29.543 ms → 26.627 ms; `execute_field` 1143 → 1) and 1.03× on its small one.
**With the playground's 3 middleware entries there is no native path at all**: middleware disables it
(`failing conditions: ['no middleware']`), large 1.02× and small 0.99×, `execute_field` 1143 → 1143. Those
middleware cost more than the library saves: the plain large arm is 43.750 ms with them and 29.543 ms without
(about 14.2 ms, 32 %), against 2.916 ms saved by `FastExecutor`.
