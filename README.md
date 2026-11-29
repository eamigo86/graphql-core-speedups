# graphql-core-speedups

An optional Rust (PyO3) accelerator for [graphql-core](https://github.com/graphql-python/graphql-core)
execution. Plug it in with one argument; results are graphql-core's own.

> **Status: v0.1.** Synchronous execution only, pinned to graphql-core **3.3.2**. The package name is a
> working name. Measured results: [docs/v0.1/results.md](docs/v0.1/results.md). Design:
> [RFC 0001](docs/rfc/0001-graphql-core-accelerator.md).

## Usage

```python
from graphql import execute_sync, graphql_sync
from graphql_core_speedups import FastExecutor

result = execute_sync(schema, document, root_value, executor_class=FastExecutor)
result = graphql_sync(schema, source, root_value, executor_class=FastExecutor)
```

`FastExecutor` is a graphql-core `IncrementalExecutor`. If the compiled extension cannot be imported, it
warns once and behaves exactly like `IncrementalExecutor`.

## What runs natively

A field's value is completed in Rust when its whole subtree is plain:

- every field uses graphql-core's default resolver (`resolve` is `None` or `default_field_resolver`) and
  takes no arguments;
- object types have no `is_type_of`; objects under interfaces and unions qualify once graphql-core has
  resolved their runtime type;
- leaves are any scalar or enum. `String`, `Int`, `Float`, `Boolean`, `ID` and plain enums have native
  fast paths; other values go through graphql-core's own `complete_leaf_value`.

The execution must be synchronous with no middleware, the default field resolver and no abort signal,
and the document must have no directives on fields or fragments (operation-level directives such as
`@experimental_disableErrorPropagation` are fine). Everything else runs in graphql-core unchanged. When an
operation cannot use the native path at all, the executor switches to graphql-core's own methods, so it
costs nothing.

Errors are completed natively too: on every error path the native walk hands the value it already read
to graphql-core's own methods, so messages, paths, locations, ordering and null propagation are
graphql-core's, and no attribute is read twice.

## Correctness

- graphql-core 3.3.2's own `tests/execution` suite runs with `FastExecutor` as the default executor
  (`sh tests/upstream/run.sh`).
- A Hypothesis differential test (`tests/test_differential.py`) draws schemas, data and queries and
  requires identical data, errors, key order, and logs of attribute reads and resolver calls.

## Frameworks

Ariadne leaves `resolve=None` on plain fields, so its schemas qualify. Strawberry and django-graphex do not
reach the native path yet, and graphene does not support graphql-core 3.3; see
[docs/v0.1/results.md](docs/v0.1/results.md#framework-reach).

## Development

```bash
uv sync                                    # builds the extension (release profile)
uv run pytest -q
HYPOTHESIS_PROFILE=ci uv run pytest -q tests/test_differential.py
sh tests/upstream/run.sh
uv run python -m bench.compare             # interleaved plain-vs-fast timings and verdicts
```
