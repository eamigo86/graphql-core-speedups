# Spike 01 — Baseline and profile of plain graphql-core

**Answer first.** On the issue #189 workload (5,000 persons, all default resolvers), graphql-core 3.3.2
spends almost all of its time on per-field bookkeeping, not on resolving or serializing values.

- A hand-written Python function builds the identical response **26.90× faster** than `execute_sync`
  (5.794 ms vs 155.850 ms).
- GC accounts for 2.6 % of `execute_sync` time.
- Leaf serialization accounts for about 3 % of samples.

The headroom the RFC needs (≥ 3×) exists. It is only reachable if the native code walks whole subtrees
itself. Speeding up leaves alone cannot reach it.

## Quick path: reproduce every number

```bash
uv sync
uv run python -m bench.run --label 3.3.2                       # timings → bench/results/3.3.2.json
uv run --with "graphql-core @ git+https://github.com/graphql-python/graphql-core@cc9f4a4d618b851fe75b1a265d8ccf1b23d1812f" \
  python -m bench.run --label main-cc9f4a4                     # → bench/results/main-cc9f4a4.json
uv run python -m bench.headroom                                # → bench/results/headroom-large.txt
uv run python -m bench.profile_large --runs 1                  # → docs/spike/profile/cprofile-large.txt
bench/pyspy_docker.sh                                          # → docs/spike/profile/pyspy-large.{raw,svg} + pyspy-large-top.txt
```

## Setup

| Item | Value |
|------|-------|
| Machine | Apple M3 Max, 16 cores, 128 GiB (137,438,953,472 bytes), macOS 27.2.1, on AC power |
| Interpreter | CPython 3.12.11 (uv-managed, Clang 20.1.4), GC enabled during timing |
| Baseline | graphql-core **3.3.2** from PyPI (latest release, 2026-11-06), pinned `==3.3.2` |
| Informational | graphql-core `main@cc9f4a4` (2026-11-26). Includes perf PRs #303–#324, which landed after 3.3.2 |
| Method | `execute_sync` on a pre-parsed, pre-validated document. 1 warm-up sample discarded, 11 measured, median reported. Calls per sample calibrated to at least 0.2 s (2.0 s for introspection, see below). Each case's result is checked for exact data before timing |

Recorded per run in each JSON file under `environment`.

### Benchmarks

| Case | File | Shape |
|------|------|-------|
| large | `bench/large_response.py` | Issue #189 query: 5,000 `Person` with `address`, `job`, `partner`, 1 pet, `school`. 19 fields per person. All non-null; dataclass objects; default resolvers |
| small | `bench/small_query.py` | Same schema, one `person`, 17 fields |
| introspection | `bench/introspection.py` | `get_introspection_query()` over a generated schema of 10,000 object types (5 fields each, one with an argument) |

## Results

| Case | 3.3.2 median | min | IQR % | main@cc9f4a4 median | min | IQR % |
|------|-------------:|----:|------:|--------------------:|----:|------:|
| large | 159.751 ms | 156.173 ms | 2.3 | 158.618 ms | 149.101 ms | 1.6 |
| small | 49.161 µs | 48.477 µs | 1.5 | 48.904 µs | 47.108 µs | 2.5 |
| introspection | 1268.262 ms | 1238.167 ms | 2.3 | 1250.577 ms | 1226.181 ms | 0.9 |

Sources: `bench/results/3.3.2.json`, `bench/results/main-cc9f4a4.json`.

- **main vs 3.3.2.** The two differ by at most 1.4 %, which is within run-to-run drift. On these workloads,
  the RFC risk "pure-Python optimizations close the gap" has not shown up.
- **Run-to-run drift.** The large case measured 159.751 ms in `bench.run` and 155.850 ms in `bench.headroom`,
  a 2.4 % gap. The small-query ±5 % criterion can be resolved, but the margin is tight. Step 4 should alternate
  baseline and accelerated runs in one session.
- **Introspection sampling.** Single introspection calls alternate between about 1.05 s and 1.45 s. Every slow
  call contains exactly one full (gen 2) GC pass over the 10,000-type schema (checked with `gc.callbacks`).
  Each sample therefore spans 2 calls, which brings the IQR down to 2.3 %.

### Targets these baselines imply (RFC §5)

| Criterion | Pass | Kill |
|-----------|------|------|
| large ≥ 3× | ≤ 53.25 ms (159.751 ÷ 3) | > 79.88 ms (< 2×) |
| small ± 5 % | 46.70–51.62 µs | > 54.08 µs (> 10 % slower) |
| introspection ≥ 5× | ≤ 253.65 ms | — (nice to have) |

## Where the time goes (large case)

### Call counts per execution (cProfile, `--runs 1`)

| Function (graphql-core 3.3.2) | Calls | Self time share |
|-------------------------------|------:|----------------:|
| `Executor.complete_value` | 210,002 | 18.79 % |
| `Executor.execute_field` | 95,001 | 15.57 % |
| `builtins.isinstance` | 940,036 | 9.84 % |
| `Executor.execute_fields` | 30,001 | 8.36 % |
| `Executor.build_resolve_info` | 95,001 | 4.63 % |
| `default_field_resolver` | 95,001 | 4.41 % |
| `is_non_null_type` | 210,002 | 3.42 % |
| `tuple.__new__` (namedtuples) | 200,039 | 3.01 % |
| `Executor.complete_leaf_value` | 70,000 | 2.22 % |
| `Executor.complete_object_value` | 30,000 | 0.87 % |

Source: `docs/spike/profile/cprofile-large.txt`. cProfile inflates the run to 0.612 s against about 0.156 s
unprofiled, so read this table for **counts**. Use py-spy below for **proportions**.

- **Why 210,002 `complete_value` calls.** There are 95,001 field values plus 10,000 list items, which is
  105,001 values. 3.3.2 re-enters `complete_value` once more for each non-null wrapper. This schema is
  non-null throughout, so every value costs two calls.
- **Why the counts differ from #189.** Issue #189 reports 145,001 calls on 3.2.3. Its counts imply 27 fields
  per person, while its printed query (reproduced here) has 19.

### Proportions (py-spy `--native`, linux/arm64 container, stacks inside `Case.execute`, 2,305 samples)

"Owner" counts a sample against the innermost Python frame, so the C code a function calls directly is
included in its share.

| Frame | Owner % | What it is |
|-------|--------:|------------|
| `Executor.execute_field` | 15.79 | Per-field dispatch |
| `Executor.execute_fields` | 15.62 | Per-object loop over fields |
| `Executor.complete_value` | 9.67 | Type dispatch (non-null → list → leaf/object) |
| `Executor.build_resolve_info` | 8.63 | One `ResolveInfo` per field |
| `<lambda> (<string>)` | 7.03 | namedtuple `__new__` (`ResolveInfo`, `Path`) |
| `default_field_resolver` | 6.85 | Mapping check + `getattr` |
| `to_nodes` | 4.43 | Field-node bookkeeping |
| `GraphQLSchema.get_field` | 4.30 | Field definition lookup |
| `Executor.complete_leaf_value` | 1.87 | Leaf serialization |
| `coerce_id_from_number` | 1.13 | `ID` from `int` |

Source: `docs/spike/profile/pyspy-large-top.txt`. Flamegraph: `docs/spike/profile/pyspy-large.svg`.

- **Inclusive time.** Root `complete_value` covers 100.00 % of samples and `complete_object_value` covers
  97.83 %.
- **Per-field bookkeeping.** `execute_field`, `execute_fields`, `build_resolve_info`, the namedtuple
  `__new__`, `default_field_resolver`, `to_nodes` and `get_field` add up to 62.65 % of the owner column.
  Per-value type dispatch in `complete_value` adds another 9.67 %.
- **Leaf work.** `complete_leaf_value` and `coerce_id_from_number` add up to 3.00 %.

**Native frames could not be resolved.** 30.24 % of samples end in a frame py-spy could not symbolize.
The addresses carry non-canonical high bits, consistent with arm64 pointer authentication. Native profiling
is unavailable on macOS, so it ran in the container. The owner column folds those samples into their Python
caller, so the breakdown above remains complete at the Python level.

### Headroom (`bench/headroom.py`)

| Variant | Median | Min | IQR % | GC share | Full GC passes / 20 calls |
|---------|-------:|----:|------:|---------:|--------------------------:|
| `execute_sync` | 155.850 ms | 147.369 ms | 2.7 | 2.6 % | 7 |
| hand-written floor | 5.794 ms | 4.814 ms | 13.9 | 47.9 % | 5 |

`execute_sync` is **26.90×** slower than the floor, comparing medians. The floor builds the identical `data`
dict with comprehensions; the script asserts the two results are equal. The floor is not a valid executor: it
does no type checks, error handling or null propagation. It is the cost of building the Python objects of the
response, which any completer returning dicts still pays.

## Answers this baseline gives the RFC

| Question | Answer | Evidence |
|----------|--------|----------|
| §12 Q1: is overriding `complete_value` enough? | **As an entry point, yes.** All execution sits beneath the root field's `complete_value`. The native completer must walk the whole subtree itself, though. If it hands each field back to Python, the 62.65 % of per-field bookkeeping stays | py-spy inclusive 100.00 %; owner rows above |
| Does Rust leaf serialization (§6.3 step 2) matter? | Barely: about 3 % of samples. The gain must come from §6.3 step 1 (native subtree walk, no `ResolveInfo`/`Path` per field) | owner table |
| Is GC the problem? | No: 2.6 % of `execute_sync` | headroom table |
| Can the spike prototype speed up introspection? | No. All 43 introspection fields have explicit resolvers (`graphql/type/introspection.py`), so the default-resolver path never applies. Expect about 1× in Step 4. That needs the RFC v0.3 introspection fast path | source grep |

## Risks raised for Step 2

- **Middleware and `field_resolver`.** Middleware wraps default resolvers too, so a plan may mark a field native
  only when the execution has no middleware and uses the default field resolver.
- **Unverified here: frameworks may hide the default resolver.** graphene and Strawberry may attach explicit
  resolvers to plain attribute fields. If so, the plan never sees a "default resolver" under those frameworks.
  Check this before claiming RFC goal "works under graphene, Strawberry…". (This was checked in Step 4 and
  confirmed; see [02-result](02-result.md#2-framework-reach-benchresultsframeworkstxt).)
- **RFC citation.** It cites #143 for "maintainers want to stay pure Python", but #143 is "Test and document use
  of GraphQL-core with uvloop". The citation needs fixing; the RFC is left unchanged here.

## Next step

Step 2 prototype, after review of this document. It intercepts `complete_value` for fully native subtrees,
walks them in Rust, and falls back to `super()` for everything else. graphql-core 3.3 has no `ExecutionContext`,
so the prototype is `FastExecutor`, a subclass of `IncrementalExecutor` passed with `executor_class=`.
