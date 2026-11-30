# Integrations

`FastExecutor` plugs into any library built on graphql-core 3.3.1 or 3.3.2 (the tested releases). Each page below gives the install
steps and the entry point for one library, and says what you get today. Every snippet was run against
the released package (`graphql-core-speedups` 0.1.0) and the real library; the pages state what was
observed.

## The rule: the native path needs synchronous execution

`FastExecutor` decides once per execution whether to use the native path. It does so only when graphql-core
runs **synchronously** (`execute_sync` or `graphql_sync`), with no middleware, the default field resolver,
no abort signal and a static document, and only when the executor class does not override a method the
native path skips ([Any other framework executor](#any-other-framework-executor)). See
[How it works](../usage/how-it-works.md#what-runs-natively).

That has two consequences:

- **Async execution never reaches the native path.** `await graphql(...)`, ASGI apps, async views and
  async routers can use `FastExecutor`, and they return the same results, but they run graphql-core's own
  code.
- **A library can block the native path.** A library that passes its own `is_awaitable` hook (Strawberry,
  django-graphex) or puts a private resolver on every field is not eligible today.

## Overview

| Library | Entry point | Native path today | Web frameworks |
|---------|-------------|-------------------|----------------|
| [graphql-core](graphql-core.md) 3.3.1, 3.3.2 | `executor_class=FastExecutor` | **yes**, with `execute_sync` / `graphql_sync` | [Django, FastAPI, Litestar](web-frameworks.md) |
| [django-graphex](django-graphex.md) 4.4.0 | `GraphQLView.as_view(executor_class=FastExecutor)` | no | Django only |
| [Strawberry](strawberry.md) 0.341.3 | `execution_context_class=Fast`, a `FastExecutor` combined with Strawberry's context | no | [Django, FastAPI, Litestar](web-frameworks.md) |
| [Ariadne](ariadne.md) 1.1.1 | `graphql_sync(..., execution_context_class=FastExecutor)` | **yes**, with `graphql_sync`; no with the async `graphql()` and the ASGI `GraphQL` app | [Django, FastAPI, Litestar](web-frameworks.md) |
| [Graphene](graphene.md) 3.4.3 | none | not compatible: needs graphql-core `<3.3` | none |

"Native path" means the observed outcome: `FastExecutor` kept the native path and graphql-core's
`execute_field` ran once instead of once per field. Results were identical to plain execution in every case.

!!! info "What counts as a speed-up"
    The native path is where the benchmark gains come from ([v0.1 results](../v0.1/results.md)). A "no"
    above means identical results at graphql-core's own speed. Figures are in
    [Benchmarks](../benchmarks.md), and the benchmark schema is in
    [Schema and data](../benchmarks/schema.md).

## Check that the native path is active

`FastExecutor` has no public status flag. This subclass reports, for each execution, whether the executor
kept the native path. An executor that cannot use it is turned into a class whose name starts with
`_Fallback`:

```python
from graphql_core_speedups import FastExecutor


class CheckedExecutor(FastExecutor):
    """FastExecutor that reports, per execution, whether it kept the native path."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Executors that cannot use the native path are swapped to a class named _Fallback...
        print("native path:", not type(self).__name__.startswith("_Fallback"))
```

Pass `CheckedExecutor` where you would pass `FastExecutor`. Observed with graphql-core 3.3.2 and
`graphql-core-speedups` 0.1.0:

| Execution | Printed |
|-----------|---------|
| `graphql_sync`, plain fields | `native path: True` |
| `graphql_sync`, a custom resolver on every field | `native path: False` |
| `graphql_sync` with middleware | `native path: False` |
| django-graphex `GraphQLView` | `native path: False` |

!!! note "Only an eligible operation prints `True`"
    The name check also reads `False` when the operation is eligible but has no field that can run natively,
    because such an executor falls back too. That is the right answer: nothing runs in Rust.

## Any other framework executor

A library with its own executor or execution context can be combined with `FastExecutor`:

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
