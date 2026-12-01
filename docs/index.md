# graphql-core-speedups

An optional Rust ([PyO3](https://pyo3.rs)) accelerator for
[graphql-core](https://github.com/graphql-python/graphql-core) execution. Plug it in with one argument;
the results are graphql-core's own.

```python
from graphql import execute_sync
from graphql_core_speedups import FastExecutor

result = execute_sync(schema, document, root_value, executor_class=FastExecutor)
```

!!! note "Status: 0.3.1 is the current release"
    Tested with graphql-core **3.3.1** and **3.3.2**. 0.1.0 was synchronous only and native per
    whole object. Since 0.3.0 the library handles mixed objects, native async execution, framework
    [markers](usage/markers.md) and `is_type_of`, and calls custom resolvers from the native walk. See the
    [Changelog](changelog.md). The first table below is the v0.1 one; the second is 0.3.0. See [Limitations](usage/limitations.md) for what is not covered.

## What to expect

How much faster depends on how much of the response uses graphql-core's default resolver. Each custom
resolver hands control back to Python.

| Workload | Faster than plain graphql-core |
|----------|-------------------------------:|
| Large response from [graphql-core#189](https://github.com/graphql-python/graphql-core/issues/189): 5,000 persons, every field on the default resolver, non-null types, dataclass objects | 13.4–14.5× |
| Small query on the same schema (one person, 17 fields) | 4.3–4.4× |
| The large query with a custom resolver on `Person.name` and `Pet.name` | about 1.5× |
| Operations that cannot use the native path (introspection: every field has a resolver) | no faster, at most 1.5 % slower |

**0.3.1.** Measured with and without `FastExecutor` in every framework
([0.3.1 results](v0.3/results.md#per-framework)); Linux x86-64, three GitHub-hosted runs of one batch (graphql-core-speedups 0.3.1,
django-graphex 4.6.0), CPython 3.12.16, graphql-core 3.3.2.
Each cell is the range over the three runs; a range marked * includes a reading with an arm whose IQR is
above 10 %. The machines, the commands and the native flag are in [per framework](v0.3/results.md#per-framework):

| Framework | Data | Entry point | Large | Small | Mixed |
|-----------|------|-------------|------:|------:|------:|
| graphql-core | in memory | `execute_sync` / `execute` (async) | 30.35–33.20× / 17.55–18.40× | 3.89–4.11× / 2.64–3.10× | 11.75–11.97× / 9.43–9.58× |
| Ariadne | in memory | `graphql_sync` / `graphql` (async) | 24.86–29.04× / 15.64–16.14× | 1.058–1.063× / 1.055–1.068× | 10.41–10.95× / 8.48–8.91× |
| Strawberry, as shipped | in memory | `execute_sync` / `execute` (async) | 0.994–1.005× / 0.993–0.994× (no native path) | 0.998–1.007× / 0.993–1.002× | 0.998–1.003× / 0.992–1.000× |
| Strawberry, markers applied by the harness: potential, not Strawberry's current behaviour | in memory | `execute_sync` / `execute` (async) | 15.13–17.73× / 14.48–17.57× | 1.036–1.053× / 1.043–1.048× | 5.46–5.94× / 5.43–5.91× |
| FastAPI | in memory | `def` / `async def` | 14.29–16.49×* / 10.58–12.19× | 1.012–1.024× / 0.985–1.055×* | not measured |
| Litestar | in memory | sync / async | 20.62–22.78× / 14.02–14.31× | 1.020–1.023× / 1.027–1.037× | not measured |
| Django | in memory | sync view / async view | 12.91–13.67× / 9.55–10.76× | 1.044–1.046× / 1.030–1.045× | not measured |
| Django + ORM (control) | ORM | sync view / async view | 2.43–2.57× / 2.45–2.61× | 1.029–1.033× / 1.026–1.047× | not measured |
| django-graphex 4.6.0 (PyPI), page size raised to 5,000 | ORM | `GraphQLView` | 2.14–2.33× | 1.039–1.046× | 2.12–2.32× |

Data: "in memory" is no ORM; "ORM" is loaded from in-memory SQLite on every request.

**django-graphex page size.** The harness raises django-graphex's `DEFAULT_PAGE_SIZE` from 100 to 5,000 so the
list returns all 5,000 persons, the same load as the other frameworks. A deployment with the default returns
100 rows per page; at the default, an earlier batch
([results](v0.3/results.md#earlier-batch-default-page-size)) read 1.564–1.660× on large.

Small queries in web frameworks gain little because parsing and validation dominate. Strawberry gains nothing as
shipped (0.992–1.007×, within noise). Django gains 9.55–13.67× on large with in-memory data but the Django + ORM
control only 2.43–2.61×: loading 5,000 persons through the ORM costs 154.9–205.6 ms without `FastExecutor` and
151.1–197.9 ms with it, which `FastExecutor` does not touch. django-graphex gains 2.14–2.33× on large, bounded by the same ORM load: with `FastExecutor`,
about two thirds of its request is the ORM
([profile](v0.3/results.md#where-django-graphexs-request-goes)). The Apple M3 Max table, and the django-graphex 4.4.0,
PR #271 and PR #273 rows, are on the [results page](v0.3/results.md#per-framework). The reason for each row is in
[Why each case gains, or not](v0.3/results.md#why-each-case-gains-or-not).

!!! warning "Where the v0.1 numbers come from"
    The ranges span the v0.1 runs on one Apple M3 Max with CPython 3.12.11, each interleaved with plain
    graphql-core in the same process. On Linux x86-64 (three GitHub-hosted runners, CPython 3.12.16) the
    same cases gave 14.7–18.0× (large), 4.3–4.6× (small) and about 1.5× (mixed); shared runners are too
    noisy to judge the fallback overhead. Other CPython versions have not been measured. See
    [v0.1 results](v0.1/results.md#linux-x86-64-github-hosted-runners).

## Where next

- [Installation](installation.md) and the [Quick Start](quickstart.md) get you running in a minute.
- [Why an accelerator?](why.md) explains the problem and what this does and does not do.
- [Integrations](integrations/index.md) has install and usage steps for graphql-core, django-graphex,
  Strawberry, Ariadne and Graphene, and for Django, FastAPI and Litestar.
