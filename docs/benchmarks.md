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
