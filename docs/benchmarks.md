# Benchmarks

Every published number comes from scripts in `bench/`, run on one fixed machine: Apple M3 Max, CPython
3.12.11, graphql-core 3.3.2. Plain graphql-core and `FastExecutor` are timed interleaved in one process, after
checking that they return identical results. Linux x86-64 and other CPython versions have not been measured.

| Workload | Faster than plain graphql-core |
|----------|-------------------------------:|
| Large response (issue #189, 5,000 persons) | 13.4–14.5× |
| Small query (one person, 17 fields) | 4.3–4.4× |
| Large query, custom resolver on `Person.name` and `Pet.name` | about 1.5× |
| Introspection (cannot use the native path) | no faster, at most 1.5 % slower |

Quote the range, not one figure: timings on this machine vary by several percent between sessions.

The full tables, the reproduction commands, the comparison with the spike prototype and the framework reach
are in [v0.1 results](v0.1/results.md).

## 0.3.0 (unreleased)

The final 0.3.0 measurement times every framework with and without `FastExecutor`, interleaved, with a
control arm. The summary table, the library cases, the commands and the limits are in
[0.3.0 results](v0.3/results.md); the recorded files are in `bench/results/v0.3/`. In short: large responses
gain 8.234–18.199× where the native path applies, small web queries 1.022–1.090×, and Strawberry and
django-graphex 4.4.0 gain nothing (0.982–1.009×) until they mark their resolvers.

`bench.compare --repeat 21` (`bench/results/v0.3/compare-3.3.2.json`), same machine, which was under load
from other processes:

| Workload | Faster than plain graphql-core |
|----------|-------------------------------:|
| Large response (issue #189, 5,000 persons) | 15.12× |
| Small query (one person, 17 fields) | 4.11× |
| Small query, parsed on every call (`small-fresh`) | 1.51× |
| Large response, parsed on every call (`large-fresh`) | 14.98× |
| Large query, custom resolver on `Person.name` and `Pet.name` (`mixed`) | 9.62× (fast IQR 122.4 %, not reliable) |
| The same resolvers marked as attribute reads (`mixed-marked`) | 18.92× |
| Introspection (now runs in the native walk) | 1.50× |

## 0.2.0 (unreleased)

`bench.compare --repeat 21` on this branch, recorded in `bench/results/v0.2/compare-3.3.2.json` (the same
machine, shared with other running work):

| Workload | Faster than plain graphql-core |
|----------|-------------------------------:|
| Large response (issue #189, 5,000 persons) | 15.27× |
| Small query (one person, 17 fields) | 4.19× |
| Large query, custom resolver on `Person.name` and `Pet.name` (`mixed`) | 6.95× (fast IQR 100.4 %, not reliable) |
| The same resolvers marked as attribute reads (`mixed-marked`) | 8.06× |
| Introspection (cannot use the native path) | 1.01× |

`mixed` was 1.47× with 0.1.0, because the custom resolver kept each `Person` and `Pet` in graphql-core; with
mixed objects only the resolver field is delegated. The 0.2.0 runs move: a second run
(`compare-3.3.2-rerun.json`) gave 14.82×, 4.16×, 6.62×, 8.06× and 1.01×, and earlier runs recorded in
`compare-3.3.2-f3f4.json` and `compare-3.3.2-mixed-rerun.json` gave 13.89× and 4.24× for large and small,
and 3.45× and 6.33× for `mixed`, 7.93× and 13.88× for `mixed-marked`. Quote ranges, not one figure. See the
[changelog](changelog.md#020-unreleased).

### Framework probes

`bench/frameworks.py` reports, per framework, whether its users get the native path, and why not
(`bench/results/v0.2/frameworks/`). 0.2.0 (unreleased) against the same probes of 0.1.0
(`bench/results/v0.1/frameworks/`): the `execute_field` counts are unchanged, because no probed framework
changed what it passes.

| Probe | `execute_field` calls without / with `FastExecutor`, 0.1.0 | 0.2.0 | Native path |
|-------|-----------------------------------------------------------:|------:|-------------|
| Strawberry, `Schema.execute_sync` | 7 / 7 | 7 / 7 | no: unmarked `optimized_is_awaitable` and `_get_basic_result` |
| Ariadne, `graphql_sync` | 7 / 1 | 7 / 1 | yes |
| django-graphex 4.4.0, `GraphQLView` | 21 / 21 | 21 / 21 | no: unmarked `track_awaitable` and resolver closures |

The Strawberry overhead gate (1,000 people with 3 friends each, own executor against the combined class) is
1.00× in 0.2.0 (0.1.0: 1.01×), target 0.95× or better: PASS. The probes run synchronously, so they do not
show the async change; the async observations are in [Integrations](integrations/index.md). The 0.3.0
(unreleased) outcomes, measured with timings, are in [0.3.0 results](v0.3/results.md): the only change from
this table is django-graphex with the unreleased markers PR, which is native (`execute_field` 2002 → 1).
