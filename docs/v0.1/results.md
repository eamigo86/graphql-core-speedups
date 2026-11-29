# v0.1 — Results

**Every v0.1 gate and every spike criterion passes.**

| Criterion | Target | Measured | Verdict |
|-----------|--------|----------|---------|
| Large response (issue #189, 5,000 persons) | ≥ 3× | **13.72×** | PASS |
| Small query (17 fields) | no regression (± 5 %) | **4.32× faster** | PASS |
| **Fallback overhead** (introspection, every field has a resolver) | ≤ 5 % slower | **0.6 % slower** (0.99×) | PASS |
| Mixed schema (custom resolvers on some fields) | no regression (± 5 %) | **1.50× faster** | PASS |
| graphql-core 3.3.2 `tests/execution` | 100 % with `FastExecutor` as default | **738/738**, 0 differences | PASS |
| Hypothesis differential, `ci` profile | no counterexample | **2000 passing**, 0 failing | PASS |
| Introspection of 10,000 types (nice to have) | ≥ 5× | 0.99× | MISS (v0.3) |

The two gates the spike added are the fallback overhead gate (above) and framework reach. On framework
reach, Ariadne gets the native path, while Strawberry and django-graphex do not yet. Both pass an
`is_awaitable` hook, which v0.1 does not support ([Framework reach](#framework-reach)).

Errors are now completed natively. There is no abort-and-replay any more, and no attribute is read twice
([Native errors](#native-errors)).

## Quick path: reproduce every number

```bash
uv sync                                       # release profile (lto = "fat")
uv run python -m bench.compare                # → bench/results/v0.1/compare-3.3.2.json
uv run python -m bench.overhead               # → bench/results/v0.1/overhead-introspection.txt
uv run python -m bench.headroom --out bench/results/v0.1/headroom-large.txt
sh tests/upstream/run.sh                      # → docs/v0.1/upstream/summary.txt (exit 1 on any difference)
HYPOTHESIS_PROFILE=ci uv run pytest -q tests/test_differential.py --hypothesis-show-statistics
                                              # → bench/results/v0.1/hypothesis-ci.txt (saved output)
```

Each framework runs in its own environment. The commands are in the `bench/frameworks.py` docstring, and
the outputs go to `bench/results/v0.1/frameworks/`.

**Setup.** The setup is the same as in the spike:

- Apple M3 Max, CPython 3.12.11, graphql-core **3.3.2**, GC enabled.
- 1 warm-up and 11 measured samples; medians are reported.
- Plain and `FastExecutor` are timed **interleaved** in one process (`measure_interleaved`).
- Every case is checked for identical `formatted` results before it is timed.

## Results

| Case | Plain median | FastExecutor median | Speed-up | Plain IQR % | Fast IQR % |
|------|-------------:|--------------------:|---------:|------------:|-----------:|
| large | 161.884 ms | 11.796 ms | 13.72× | 1.1 | 2.7 |
| small | 50.781 µs | 11.750 µs | 4.32× | 0.9 | 1.1 |
| introspection | 1326.400 ms | 1334.368 ms | 0.99× | 1.0 | 0.2 |
| mixed | 156.409 ms | 104.167 ms | 1.50× | 0.8 | 1.0 |

Source: `bench/results/v0.1/compare-3.3.2.json`.

### Compared with the spike prototype

The spike measured large at 15.67× and small at 4.63×. To separate code from session drift, the spike
commit (`1ad0de4`, via `git archive`, `uv sync`, `bench.compare --only large --only small`) and v0.1 were
run back to back in this session: spike, v0.1, then spike again.

| Run | large | small, fast median | small speed-up |
|-----|------:|-------------------:|---------------:|
| spike `1ad0de4` | 13.83× | 10.837 µs | 4.59× |
| v0.1 | 13.36× | 11.911 µs | 4.30× |
| spike `1ad0de4` again | 13.71× | 10.900 µs | 4.60× |

Sources: `bench/results/v0.1/spike-ab/{1-spike-1ad0de4,2-v0.1,3-spike-1ad0de4}.json`.

- **Large.** Most of the drop from 15.67× is session drift: the spike code itself measures 13.7–13.8× today.
  v0.1 is within about 3 %, which is inside the fast IQR (2.8–4.0 %).
- **Small.** v0.1 is about 1 µs (≈ 9 %) slower per execution than the prototype, and still 4.30× faster
  than plain graphql-core. v0.1 adds setup per execution and per plan root:
  - the eligibility and has-plan lookups
  - the override check
  - root wrappers completed by graphql-core before the object hook
  - the extra `Plan.complete` arguments

  Which of these costs the 1 µs was **not profiled**.

### How close to the floor (`bench/results/v0.1/headroom-large.txt`)

| Variant | Median | GC share |
|---------|-------:|---------:|
| `execute_sync` | 163.142 ms | 3.6 % |
| `FastExecutor` | 12.908 ms | 36.5 % |
| hand-written floor | 7.829 ms | 63.6 % |

`FastExecutor` takes 1.65× the hand-written floor (the spike measured 1.61×). What is left is mostly building the
response's Python objects. The JSON-bytes output mode (RFC §6.4, v0.3) would remove that.

## Fallback overhead

**Before (spike):** fallback-only work was 1.75× slower, because every `complete_value` call went through a
Python override and a plan lookup.

**v0.1:**

1. **No plan, no override.** Once per `(schema, operation)`, a static walk decides whether any field site
   can have a native plan. It caches the answer.
   - If no site can, or the executor cannot use the native path at all (async, middleware, a custom field
     resolver), an exact `FastExecutor` turns into `_FallbackExecutor`. That subclass uses graphql-core's own
     methods.
   - Sub-executors are `copy(self)`, so they keep the class.
2. **Hook at object/list completion.** The hook moved from `complete_value` (1,151,427 calls per
   introspection) to `complete_object_value` and `complete_list_value` (230,268 calls). Leaves and non-null
   re-entries never pay it.

| Executor | Median | IQR % | vs plain | Extra per hooked call |
|----------|-------:|------:|---------:|----------------------:|
| plain | 1366.952 ms | 0.4 | 1.00× | 0 ns |
| pass-through `complete_value` override (reference) | 1631.315 ms | 0.6 | 1.19× | — (230 ns per `complete_value`) |
| `FastExecutor` | 1362.600 ms | 0.7 | 1.00× | −19 ns |
| `FastExecutor` subclass (never swapped, hook forced) | 1752.499 ms | 0.6 | 1.28× | 1674 ns |

Source: `bench/results/v0.1/overhead-introspection.txt`.

**Limits:**

- **User subclasses keep the hook.** A user subclass of `FastExecutor` is never swapped, so its own
  overrides are never bypassed. It therefore pays the hook on fallback-only operations: up to 1.28× here.
- **One plan keeps the hook for the whole operation.** An operation with at least one plan pays the hook
  on every object and list completion. The mixed case shows the net effect.
- **Lists of leaves do not keep the hook.** A list of leaves is a plan root, but it does not keep the hook
  on its own. Otherwise introspection's enum lists (for example `__Directive.locations`) would make every
  object pay. The ceiling is marked with a `ponytail:` comment in `executor.py`.

## Mixed schema

`bench/mixed.py` is the large query on a schema where `Person.name` and `Pet.name` have a custom resolver.

- **Completed by graphql-core:** every person and every pet. `tests/test_bench_cases.py` checks that
  exactly `1 + n·11` fields reach graphql-core's `execute_field`.
- **Completed natively:** `address`, `job`, `partner` and `school`, which is 20,000 native subtrees per
  execution, each entered from graphql-core.

Net result: **1.50× faster**. The RFC risk "FFI cost per Python callback" is real: one custom leaf per
object gives up most of the 13.7×. It does not cause a regression, though.

## Native errors

**Before (spike):** any anomaly made the walk return ABORT, and graphql-core recomputed the whole value. The
results were correct, but attributes were read again on error paths.

**v0.1:** the hot path stays native. Every cold path calls the executor's own graphql-core methods, with the
value already read:

| Situation | Handled by |
|-----------|------------|
| leaf off its fast path | `complete_leaf_value` |
| exception as value, null in a non-null slot, non-list iterable | `complete_value` |
| exception while reading or completing a field / list item | `handle_field_error` (nulls the slot or propagates) |
| non-dict `Mapping`, callable attribute | native (`source.get`, `value(info)`) |

- **Lazy objects.** `ResolveInfo` and `Path` objects are built only on those paths. `Path` equality is
  structural, so graphql-core's `CollectedErrors` sees the same positions.
- **Identical to graphql-core.** Messages, paths, locations, ordering and null propagation are therefore
  graphql-core's.
- **Remaining abort.** The only abort left is a root list that is not an exact list or tuple. It is decided
  before anything is read.
- **Error propagation directive.** Operations with `@experimental_disableErrorPropagation` (graphql-core
  3.3.2's name for it) run natively; graphql-core reads it only from the operation node.
- **Wider eligibility:**
  - custom scalars and enums that override `coerce_output_value` are native leaves
  - an empty `MiddlewareManager` no longer blocks
  - a class that overrides a method the native path skips gets no native path

**Evidence:**

- **Hypothesis `ci`, 2000 examples** (`bench/results/v0.1/hypothesis-ci.txt`):
  - Data, errors and JSON key order must be identical.
  - The **log of every attribute read, `Mapping.get` and resolver call** must be identical too. That log
    check failed on the abort-and-replay code (before `187a6db`), which proves the double reads.
  - Events: native-complete 61.52 %, native-no-propagation 35.41 %, native-with-errors 16.81 %,
    native-no-propagation-with-errors 12.37 %, native-error-propagated 3.91 %, fallback-only 21.37 %.
  - The drawn root value is always a valid object. An invalid root only ever exercises graphql-core.
- **Upstream suite** (`docs/v0.1/upstream/summary.txt`): 738/738 for both runs, 0 differences. There were
  26 native completions in 14 tests and 0 aborts.
- **Known difference:** exception `__context__` chaining. Native boundaries are not inside an `except`
  block. Error objects, messages, paths and locations are identical.

## Framework reach

| Framework | Plain field `resolve` | Executor eligible | Native path | `execute_field` calls, plain → fast |
|-----------|-----------------------|-------------------|-------------|-------------------------------------|
| Ariadne 1.1.1 | `None` | yes | **yes** | 7 → 1 |
| Strawberry 0.341.3 | `_get_basic_result` | no: `is_awaitable` is `optimized_is_awaitable` | no | 7 → 7 |
| django-graphex 4.4.0 | model fields: private `_default_resolver` closures | no: `is_awaitable` is `track_awaitable` | no | 21 → 21 |
| graphene 3.4.3 | `partial(dict_or_attr_resolver)` | — | no: requires graphql-core `<3.3` | — |

Sources: `bench/results/v0.1/frameworks/*.txt`. Results were identical in every run.

**Strawberry.**

- `_get_basic_result` is used only for basic fields: no resolver, no extensions, no permission classes
  (those become an extension).
- It returns `getattr(source, python_name)`, with no default. A missing attribute is an error, not `None`.
  Callables are returned as-is, and there is no `Mapping` branch.
- It can be recognized safely (closure cell `field`, `default_resolver is getattr`), but that would be
  dead code today. Strawberry always passes `is_awaitable=optimized_is_awaitable`, even from
  `execute_sync`, and v0.1 only runs natively when execution is synchronous with graphql-core's sentinel.
- Also needed for real Strawberry schemas:
  - native `is_type_of` (Strawberry sets it on every type that implements an interface)
  - a combined executor class, because Strawberry overrides `build_resolve_info`

  It is not implemented in v0.1.

**django-graphex.** Two things block it, both in django-graphex:

- every model field kind gets a private resolver closure (`_to_graphql_field.<locals>._default_resolver`);
- the view passes `is_awaitable=track_awaitable`.

Changes in django-graphex would unblock the plain scalar model fields. They are proposed as a follow-up;
that repository was not modified.

## Not in v0.1

- **Async execution and `is_awaitable` hooks.** Both would unblock Strawberry and django-graphex. This is
  RFC v0.2 scope.
- **Native custom-resolver callbacks** (RFC §6.3 step 3). Custom-resolver fields stay in graphql-core.
- **Abstract types and `is_type_of`.** Interfaces and unions are completed natively only after graphql-core
  has resolved the runtime type.
- **JSON-bytes output, introspection fast path.** Both are v0.3.
- **Platform matrix.** All numbers come from one machine. Re-measure on Linux x86-64 and CPython 3.13/3.14
  before publishing a claim. CI tests on 3.12 and 3.14, but it does not benchmark.

## RFC corrections (applied)

Approved by Ernesto and applied to `docs/rfc/0001-graphql-core-accelerator.md`.

| § | Was | Now |
|---|--------------|----------|
| 6.1 | `ExecutionContext`, `execution_context_class`, an override of `complete_value(return_type, field_nodes, …)` keyed by `field_nodes` | graphql-core 3.3 has `Executor` / `executor_class`. The accelerator is `FastExecutor(IncrementalExecutor)`, which hooks `complete_object_value` and `complete_list_value`. `field_nodes` is now `field_details_list`, an unhashable list |
| 13 | #143 cited for "stay pure Python" | **Citation kept.** #143 is titled after uvloop, but its description, by the maintainer, asks that GraphQL-core stay usable as pure Python without compiled dependencies; the spike's claim that the citation was wrong was mistaken. §13 now says what the issue says |
| 1, 4, 6.1 | graphene listed as a target | graphene 3.4.3 requires graphql-core `<3.3`, so it is out of scope until it supports 3.3 |
| 5 | four criteria | add "fallback-only workload ≤ 5 % slower" (gate) and the mixed-schema row |
| 6.3 | step 3: custom resolvers called from Rust; step 4: errors built as `GraphQLError` in Rust | step 3 is not in v0.1 (custom-resolver fields stay in graphql-core). Step 4: errors are delegated to graphql-core's own `complete_value` / `complete_leaf_value` / `handle_field_error` with the value already read |
| 9 | v0.2 "async resolvers handed back to Python" | also cover non-sentinel `is_awaitable` hooks, which Strawberry and django-graphex pass even for synchronous execution; that is what framework reach needs |
| 12 Q1 | open | answered: `complete_value` worked as the entry point; v0.1 hooks object/list completion to keep fallback-only work free |
| 12 Q2 | open | answered (see [Framework reach](#framework-reach)): permission classes and extensions always replace the basic resolver, so they never reach native; basic fields are recognizable but blocked by `is_awaitable` |

## Next steps

1. Before the first release (Ernesto only):
   - the final PyPI name and the license
   - the GitHub `pypi` environment with a required reviewer
   - the trusted publisher on pypi.org
   - approval of the first publish
2. v0.2:
   - accept `is_awaitable` hooks and awaitables (unblocks Strawberry and django-graphex)
   - native `is_type_of`
   - trim per-execution setup (the small query is ≈ 1 µs slower than the prototype)
