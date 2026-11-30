# Spike 02 — Result and recommendation

**Recommendation: GO**, continue to v0.1 (RFC §9) with two added gates. Every RFC §5 kill criterion
passes:

- large responses are **15.67×** faster
- the small query is **4.63×** faster instead of regressing
- graphql-core's execution suite passes **738/738**

The only miss is the nice-to-have introspection target. That miss reveals a cost the §5 criteria do not
measure: on work that never takes the native path, `FastExecutor` is **1.75× slower** than plain
graphql-core. In addition, graphene and Strawberry put an explicit resolver on every plain field, so their
users get no native path today. v0.1 must close both before any release (see [Next steps](#next-steps-toward-v01)).

## Quick path: reproduce every number

```bash
uv sync                                       # builds the extension with the release profile (lto = "fat")
uv run python -m bench.compare                # → bench/results/compare-3.3.2.json (table and verdicts)
uv run python -m bench.headroom --out bench/results/headroom-large-step4.txt
uv run python -m bench.overhead               # → bench/results/overhead-introspection.txt
sh tests/upstream/run.sh                      # → docs/spike/upstream/summary.txt
HYPOTHESIS_PROFILE=ci uv run pytest -q tests/test_differential.py
uv run --no-project -q --python 3.12 --with strawberry-graphql python -I bench/frameworks.py strawberry
                                              # (and graphene / ariadne; see the script docstring) → bench/results/frameworks.txt
```

**Setup.** The machine, interpreter and method are the same as in [01-baseline](01-baseline.md): Apple M3 Max,
CPython 3.12.11, graphql-core **3.3.2**, GC enabled, 1 warm-up and 11 measured samples, medians reported.
One difference: `bench.compare` times plain and `FastExecutor` **interleaved** (alternating samples, with the
order reversed every round) in one process, so drift cancels out of each ratio. Before timing, every case is
checked for identical `formatted` results from both executors.

## RFC §5 kill criteria

| Metric | Target | Kill if | Measured | Verdict |
|--------|--------|---------|----------|---------|
| Large response (issue #189, 5,000 persons) | ≥ 3× faster | < 2× | **15.67×** | **PASS** |
| Small query (17 fields) | no regression (± 5 %) | > 10 % slower | **4.63× faster** | **PASS** |
| graphql-core execution test suite | 100 % passing | semantics can't be matched without rewriting most of the executor | **738/738**, 0 differences from plain | **PASS** |
| Introspection, 10,000 types | ≥ 5× faster | — (nice to have) | **0.56×** (slower) | MISS |

The speed-up is the plain median divided by the `FastExecutor` median. Verdicts are computed by
`bench/compare.py` (`verdict()`, tested at every boundary in `tests/test_compare.py`). The suite result comes
from `docs/spike/upstream/summary.txt`.

## Results

| Case | Plain median | FastExecutor median | Speed-up | Plain IQR % | Fast IQR % |
|------|-------------:|--------------------:|---------:|------------:|-----------:|
| large | 159.061 ms | 10.152 ms | 15.67× | 1.8 | 4.4 |
| small | 49.528 µs | 10.687 µs | 4.63× | 2.8 | 1.7 |
| introspection | 1283.618 ms | 2278.322 ms | 0.56× | 1.4 | 1.2 |

Source: `bench/results/compare-3.3.2.json`.

### How close to the floor (`bench/results/headroom-large-step4.txt`)

| Variant | Median | GC share |
|---------|-------:|---------:|
| `execute_sync` | 160.414 ms | 2.8 % |
| `FastExecutor` | 10.496 ms | 28.7 % |
| hand-written floor | 6.501 ms | 50.5 % |

`FastExecutor` takes **1.61×** the hand-written floor on the large response. GC is now 28.7 % of its time,
because building the response's Python objects is most of what is left. That remaining cost is what the RFC's
JSON-bytes output mode (§6.4, v0.3) would remove.

## Correctness (Step 3)

- **graphql-core `tests/execution` at `v3.3.2`** (commit `1d505c1`), run with `FastExecutor` patched in as the
  default executor: 738 passed with plain graphql-core and 738 passed with `FastExecutor`, with 0 differences.
  The suite **barely exercises the native path**: 15 native completions in 7 of 738 tests. 580 executors were
  built and 161 were eligible. Most upstream tests use custom resolvers, arguments, middleware, directives or
  async, and those fall back. The suite therefore proves the fallback is transparent; it does not prove the
  native path is correct.
- **Native correctness rests on:**
  - The Hypothesis differential test, `tests/test_differential.py`. It draws random nullability for every field,
    list and item, plus random data that is about 20 % invalid or edge cases. `data` and `errors` must be
    identical, including JSON key order and the order of resolver callable invocations. No counterexample
    turned up in 300 examples (default) or 2000 (`ci` profile). Of the examples, ~48 % complete fully
    natively, ~42 % partially and ~5 % only by fallback (Hypothesis statistics).
  - The 53 targeted tests of Step 2 (`tests/test_fast_executor.py`). They include a spy that proves the
    benchmark queries never reach graphql-core's `complete_value`.
- **Design trade-off behind these results: abort-and-replay.** On any anomaly (error, null in a non-null
  field, callable attribute, non-dict `Mapping`, …), the native walk gives up and graphql-core recomputes
  that value. Error messages, paths, locations and null propagation are therefore graphql-core's own. On an
  error path, attributes read before the abort are read again, so a property with side effects runs twice.

## Findings the kill criteria do not capture

### 1. Fallback overhead (`bench/results/overhead-introspection.txt`)

Introspection fields all have explicit resolvers, so every `complete_value` call falls back. That is
1,151,427 calls per execution.

| Executor | Median | vs plain | Extra per `complete_value` call |
|----------|-------:|---------:|--------------------------------:|
| plain | 1348.511 ms | 1.00× | 0 ns |
| pass-through override (only calls `super()`) | 1780.754 ms | 1.32× | 375 ns |
| `FastExecutor` | 2357.490 ms | 1.75× | 876 ns |

- **Where the cost comes from.** Overriding `complete_value` in Python costs 375 ns per call even when the
  override does nothing. The plan lookup on every value adds the remaining 501 ns.
- **Who pays it.** Any workload dominated by custom resolvers pays this cost and gets nothing back.
- **Run note.** This run's `FastExecutor` samples have an IQR of 19.8 %. The ordering plain < pass-through <
  `FastExecutor` holds, but the exact ratio is less precise than the table suggests.

### 2. Framework reach (`bench/results/frameworks.txt`)

| Framework | graphql-core range | `resolve` on a plain attribute field | Native path today |
|-----------|--------------------|---------------------------------------|-------------------|
| graphene 3.4.3 | `>=3.1,<3.3`, so it cannot run on 3.3.2 | `partial(dict_or_attr_resolver, 'name', None)` | No |
| Strawberry 0.341.3 | `>=3.3.0,<3.4.0` | `GraphQLCoreConverter.from_resolver.<locals>._get_basic_result` | No |
| Ariadne 1.1.1 | `>=3.2.0,<3.4` | `None` | **Yes** |
| django-graphex | `>=3.3.1,<3.4` | `default_field_resolver`, passed explicitly by `_resolver_for` in `core/schema_compiler.py` (checked for root and plain-object fields; model fields not checked) | **Yes**, since the post-spike fix below |

- **Strawberry.** Its users would currently pay only finding 1's overhead. That expectation is inferred from
  the introspection measurement, not measured on a Strawberry schema.
- **graphene.** It is blocked until it supports graphql-core 3.3.
- **django-graphex, fixed after the measurements.** The plan builder now treats `resolve is
  default_field_resolver` exactly like `resolve=None`. That is the resolver graphql-core runs in both cases,
  so the semantics are identical. `tests/test_fast_executor.py::test_explicit_default_field_resolver_runs_natively`
  failed before the change: 36 values fell back to graphql-core. It passes after it, with 0 fallbacks and
  identical results. The upstream suite and the Hypothesis `ci` profile still pass. The benchmark numbers above
  are unaffected, because those schemas use `resolve=None`.

## Next steps toward v0.1

RFC §9 v0.1 scope: sync execution, default resolvers, built-in scalars and enums, nullable fields, errors,
and the graphql-core test suite green. Ordered by what blocks a release:

1. **Fallback overhead gate.** Add "fallback-only workload ≤ 5 % slower" to the kill criteria, using
   `bench.overhead` / the introspection case. Candidate fixes, not yet measured:
   - decide eligibility once per field site rather than once per value
   - hook at object/list completion instead of every value
   - skip the override when an operation has no native plan at all
2. **Default-equivalent resolvers.**
   - Done: `resolve is default_field_resolver` counts as default, which covers django-graphex's compiled
     fields.
   - Still open: check django-graphex's model fields with a real compiled schema.
   - Still open: investigate whether Strawberry's `_get_basic_result` can be recognized safely. This is RFC §12
     Q2; it needs Strawberry's permission and extension semantics checked.
3. **Native error handling** instead of abort-and-replay (the "errors" item of v0.1). It removes the double
   attribute reads on error paths. Keep Hypothesis as the gate.
4. **Mixed-schema benchmark.** Some fields with custom resolvers, to measure partial-native gains and the RFC
   risk "FFI cost per Python callback".
5. **Platform matrix.** All numbers come from one machine (M3 Max, CPython 3.12.11). Re-measure on Linux
   x86-64 and CPython 3.13/3.14 before publishing any claim.
6. **RFC corrections.**
   - §6.1 uses `ExecutionContext` / `execution_context_class`, which do not exist in graphql-core 3.3. The API
     is `Executor` / `executor_class`, and `field_nodes` (now `field_details_list`) is an unhashable list.
   - The #143 citation is wrong (it is the uvloop issue).
   - §1 and §4 list graphene as a target, but graphene does not support graphql-core 3.3.
