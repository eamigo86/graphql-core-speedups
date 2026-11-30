# graphql-core-speedups

An optional Rust (PyO3) accelerator for [graphql-core](https://github.com/graphql-python/graphql-core)
execution. Plug it in with one argument; results are graphql-core's own.

> **Status: v0.1.0 is released; this branch is 0.2.0 (unreleased).** Tested with graphql-core **3.3.1** and
> **3.3.2**. The released 0.1.x is synchronous only and native per whole object; 0.2.0 adds mixed objects,
> native async execution, framework markers and `is_type_of` (see [Changelog](docs/changelog.md)). Measured
> results: [docs/v0.1/results.md](docs/v0.1/results.md). Design: [RFC 0001](docs/rfc/0001-graphql-core-accelerator.md).
>
> Documentation: <https://eamigo86.github.io/graphql-core-speedups/>

## What to expect

How much faster depends on how much of the response uses graphql-core's default resolver. Each custom
resolver hands control back to Python.

| Workload | Faster than plain graphql-core |
|----------|-------------------------------:|
| Large response from [graphql-core#189](https://github.com/graphql-python/graphql-core/issues/189): 5,000 persons, every field on the default resolver, non-null types, dataclass objects | 13.4–14.5× |
| Small query on the same schema (one person, 17 fields) | 4.3–4.4× |
| The large query with a custom resolver on `Person.name` and `Pet.name` | about 1.5× |
| Operations that cannot use the native path (introspection: every field has a resolver) | no faster, at most 1.5 % slower |

The figures in this table are the released v0.1 ones. For 0.2.0 (unreleased) see
[docs/benchmarks.md](docs/benchmarks.md#020-unreleased).

- **Ranges, one machine.** The ranges span the v0.1 runs: three of the large and small cases, two of the
  others, each interleaved with plain graphql-core in the same process. All of them ran on one Apple M3 Max
  with CPython 3.12.11. On Linux x86-64 (three GitHub-hosted runners, CPython 3.12.16) the same cases gave
  14.7–18.0× (large), 4.3–4.6× (small) and about 1.5× (mixed); see the results page.
- **Not 15×.** The spike prototype once measured 15.67× on the large response. The same prototype code
  measures 13.7–13.8× in a later session, so that figure was session variance.
- **Mixed schemas.** Custom resolvers on just two fields (`Person.name`, `Pet.name`) already bring the large
  case from about 14× down to 1.5×. A schema with resolvers on most fields gains little, but it is not
  slower.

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

**0.2.0 (unreleased).** An object is completed in Rust when at least one selected field is natively
readable: it takes no arguments and uses graphql-core's default resolver (`resolve` is `None` or
`default_field_resolver`), or its resolver carries a [marker](docs/usage/markers.md) saying it is a plain
attribute read. Every other field of the object (custom resolver, arguments, abstract type) is handed to
graphql-core's own `execute_field`. An object whose selected fields are all delegated stays in graphql-core.

- `is_type_of` is called natively, once per object.
- Async execution is native: the executor accepts graphql-core's own `is_awaitable` (`execute()`, ASGI apps,
  `async def` routes), the `execute_sync` sentinel and hooks marked
  `("is_awaitable", "builtins_not_awaitable")`, and completes awaitables like graphql-core.
- Marked resolvers: `("attr", name, "dict_or_getattr_none")` and `("attr", name, "getattr_strict")`, read
  natively. See [Markers](docs/usage/markers.md).
- Leaves are any scalar or enum. `String`, `Int`, `Float`, `Boolean`, `ID` and plain enums have native
  fast paths; other values go through graphql-core's own `complete_leaf_value`.

**0.1.x (released).** An object was native only when all its fields used the default resolver with no
arguments and it had no `is_type_of`, and only synchronous execution was native.

In both versions the native path is off for the whole execution with middleware, a custom default field
resolver, an abort signal, an unsupported `is_awaitable` hook, or a document with directives on fields or
fragments (operation-level directives such as `@experimental_disableErrorPropagation` are fine). Everything
else runs in graphql-core unchanged. When an operation cannot use the native path at all, the executor
switches to graphql-core's own object and list completion. That keeps the cost within the 5 % gate:
0.6–1.5 % slower on introspection across the v0.1 runs.

Errors are completed natively too: on every error path the native walk hands the value it already read
to graphql-core's own methods, so messages, paths, locations, ordering and null propagation are
graphql-core's, and no attribute is read twice.

## Correctness

- **Hypothesis differential test** (`tests/test_differential.py`): this is the main evidence for the
  native path. It draws schemas, data and queries, and requires identical data, errors, key order, and
  logs of attribute reads and resolver calls.
- **graphql-core's own `tests/execution` suite** runs with `FastExecutor` as the default executor
  (`sh tests/upstream/run.sh`) for every tested release: 3.3.2 passes 738/738 and 3.3.1 688/688, no
  differences. Most of those tests use custom resolvers: 0.1.x reached the native path 26 times in 3.3.2,
  0.2.0 (unreleased) 124 times (3.3.2) and 123 times (3.3.1). The suite mainly shows that everything else
  behaves exactly as graphql-core.
- **Known difference:** exception `__context__` chaining. Native error boundaries are not inside an
  `except` block. Error objects, messages, paths and locations are identical.

## Subclasses and frameworks

A framework that needs its own executor class can be combined with `FastExecutor`:

```python
class Executor(FastExecutor, FrameworkExecutor): ...
```

When an operation cannot use the native path, such a subclass also switches to graphql-core's own object
and list completion, and keeps its other overrides. A subclass that overrides `complete_object_value` or
`complete_list_value` itself keeps `FastExecutor`'s hook, because its override must see every call. It
pays for that on operations that cannot use the native path: 1.26× on introspection for the hook alone,
before the cost of its own override.

- **Ariadne** leaves `resolve=None` on plain fields, so its schemas qualify: native with `graphql_sync` in
  0.1.0, and with the async `graphql()` and the ASGI app in 0.2.0 (unreleased).
- **Strawberry** does not reach the native path (its `is_awaitable` hook and basic-field resolvers are
  unmarked), in 0.1.0 or 0.2.0. Combined as above, it is no slower than Strawberry alone (0.1.0 gate: 1.01×,
  1,000 people with 3 friends each).
- **django-graphex** 4.4.0 does not reach the native path: it has no markers yet. A separate
  django-graphex pull request adds them.
- **graphene** does not support graphql-core 3.3.

Details: [Integrations](docs/integrations/index.md) and
[docs/v0.1/results.md](docs/v0.1/results.md#framework-reach).

## Development

```bash
uv sync                                    # builds the extension (release profile)
uv run pytest -q
HYPOTHESIS_PROFILE=ci uv run pytest -q tests/test_differential.py
sh tests/upstream/run.sh
uv run python -m bench.compare             # interleaved plain-vs-fast timings and verdicts
```

## License

[MIT](LICENSE).
