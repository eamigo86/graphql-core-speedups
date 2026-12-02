# Integrations

`FastExecutor` plugs into any library built on graphql-core 3.3.1 or 3.3.2 (the tested releases). Each page below gives the install
steps and the entry point for one library, and says what you get today. Every snippet was run against
the real library; the pages state what was observed, and with which version of `graphql-core-speedups`.

!!! info "Two versions of the same observations"
    - **0.1.x.** Observed with `graphql-core-speedups` 0.1.0. Only
      synchronous execution was native, and only when every field of an object was plain.
    - **0.2.0.** Observed on a build from the `feat/framework-reach` branch (never published on its own;
      shipped in 0.3.0). Async execution is native, and objects with some custom-resolver fields are native too.
    - **0.3.0.** Measured with timings, for every
      framework: [0.3.0 results](../v0.3/results.md). Custom resolvers are called from the native walk, so
      a field with a resolver no longer ends the native path for its object.

    Where the versions differ, the tables show them.

## The rule: what the native path needs

`FastExecutor` decides once per execution whether to use the native path. It does so when graphql-core runs
with no middleware, the default field resolver, no abort signal and a static document, when the executor
class does not override a method the native path skips ([Any other framework executor](#any-other-framework-executor)),
and when `is_awaitable` is graphql-core's sync sentinel, graphql-core's own, or a [marked hook](../usage/markers.md#is_awaitable-hooks)
(0.2.0). See [How it works](../usage/how-it-works.md#what-runs-natively).

That has two consequences:

- **Async execution is native in 0.2.0.** `await graphql(...)`, ASGI apps, async views and
  `async def` routes use graphql-core's own `is_awaitable`, so they take the native path. In 0.1.x they
  returned the same results but ran graphql-core's own code.
- **A library can still block the native path.** A library that passes its own `is_awaitable` hook without a
  marker (Strawberry, django-graphex 4.4.0 and earlier) is not eligible. An object is native when at least one
  of its fields is natively readable (default resolver, or a [marked](../usage/markers.md) attribute resolver);
  a library that puts an unmarked private resolver on every field leaves no field to read natively.

## Overview

| Library | Entry point | Native path, 0.1.x (released) | Native path, 0.2.0 | Measured, 0.3.1 (Linux, range over three runs) | Web frameworks |
|---------|-------------|-------------------------------|---------------------------------|------------------------------|----------------|
| [graphql-core](graphql-core.md) 3.3.1, 3.3.2 | `executor_class=FastExecutor` | **yes**, `execute_sync` / `graphql_sync` only | **yes**, sync and async (`graphql`, `execute`) | native; large 27.30–34.21× sync, 16.15–18.77× async | [Django, FastAPI, Litestar](web-frameworks.md) |
| [django-graphex](django-graphex.md) 4.6.0 | `GraphQLView.as_view(executor_class=FastExecutor)` | no | no: 4.4.0 and earlier have no markers; 4.5.0 adds them (PR #271) | `24f9081` (the code released as 4.6.1), from GitHub, page size raised to 5,000: native (`execute_field` 100,002 → 1), 1.92–2.35× large; about two thirds of its request with `FastExecutor` is the ORM ([why](../v0.3/results.md#where-django-graphexs-request-goes)). 4.4.0 (M3 Max): no native path, 0.995× large | Django only |
| [Strawberry](strawberry.md) 0.341.3 | `execution_context_class=Fast`, a `FastExecutor` combined with Strawberry's context | no | no: its hook and basic-field resolvers are unmarked | no native path as shipped: 0.98–1.00× large (sync and async), within noise | [Django, FastAPI, Litestar](web-frameworks.md) |
| [Ariadne](ariadne.md) 1.1.1 | `graphql_sync(..., execution_context_class=FastExecutor)` | **yes**, `graphql_sync` only | **yes**, `graphql_sync`, the async `graphql()` and the ASGI `GraphQL` app | native; large 24.86–29.04× sync, 15.64–16.14× async | [Django, FastAPI, Litestar](web-frameworks.md) |
| [Graphene](graphene.md) 3.4.3 | none | not compatible: needs graphql-core `<3.3` | not compatible | not compatible; not timed | none |

"Native path" means the observed outcome: `FastExecutor` kept the native path and graphql-core's
`execute_field` ran once instead of once per field. Results were identical to plain execution in every case,
in both versions. The 0.3.1 column is a timed measurement on Linux x86-64 (three GitHub-hosted runs of one batch with graphql-core-speedups 0.3.1, range over the runs;
django-graphex paged by 5,000 persons instead of its default 100); its figures are in
[0.3.0 results](../v0.3/results.md#per-framework), with the M3 Max table.

!!! info "What counts as a speed-up"
    The native path is where the benchmark gains come from ([v0.1 results](../v0.1/results.md)). A "no"
    above means identical results at graphql-core's own speed. Figures for 0.3.0 are in
    [0.3.0 results](../v0.3/results.md); the others in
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

Pass `CheckedExecutor` where you would pass `FastExecutor`. Observed with graphql-core 3.3.2, with
`graphql-core-speedups` 0.1.0 and with 0.2.0; the two agree on every row:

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
