# graphql-core-speedups

An optional Rust ([PyO3](https://pyo3.rs)) accelerator for
[graphql-core](https://github.com/graphql-python/graphql-core) execution. Plug it in with one argument;
the results are graphql-core's own.

```python
from graphql import execute_sync
from graphql_core_speedups import FastExecutor

result = execute_sync(schema, document, root_value, executor_class=FastExecutor)
```

!!! note "Status: 0.3.0 is the current release"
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

**0.3.0.** Measured with and without `FastExecutor` in every framework
([0.3.0 results](v0.3/results.md)); Linux x86-64, three GitHub-hosted runs, CPython 3.12.16, graphql-core 3.3.2.
Each cell is the range over the three runs; a range marked * includes a reading with an arm whose IQR is
above 10 %. The machines, the commands and the native flag are in [per framework](v0.3/results.md#per-framework):

| Framework | Entry point | Large | Small | Mixed |
|-----------|-------------|------:|------:|------:|
| graphql-core | `execute_sync` / `execute` (async) | 18.60–23.35× / 12.05–14.44× | 3.93–4.26× / 2.67–3.16× | 9.21–10.49× / 7.38–8.34× |
| Ariadne | `graphql_sync` / `graphql` (async) | 17.78–21.17× / 12.30–14.41× | 1.060–1.072× / 1.056–1.071× | 8.69–9.56× / 7.37–8.01× |
| Strawberry, as shipped | `execute_sync` / `execute` (async) | 0.969–0.998× / 0.973–0.997× (no native path) | 0.991–0.995× / 0.993–0.994× | 0.978–0.996× / 0.978–1.000× |
| Strawberry, markers applied by the harness: potential, not Strawberry's current behaviour | `execute_sync` / `execute` (async) | 16.13–17.92×* / 16.31–18.05× | 1.049–1.054× / 1.039–1.045× | 5.35–5.98× / 5.32–5.96× |
| django-graphex 4.5.0 (PyPI), page size raised to 5,000 | `GraphQLView` | 1.754–1.877× | 1.036–1.041× | 1.754–1.903× |
| FastAPI | `def` / `async def` | 11.35–13.72×* / 8.85–10.32× | 1.021–1.037× / 0.992–1.025×* | not measured |
| Litestar | sync / async | 14.08–16.99× / 10.58–11.94× | 1.020–1.026× / 1.024–1.031× | not measured |
| Django | sync view / async view | 11.18–11.96× / 8.80–9.57× | 1.045–1.047× / 1.035–1.049× | not measured |

**django-graphex page size.** The harness raises django-graphex's `DEFAULT_PAGE_SIZE` from 100 to 5,000 so the
list returns all 5,000 persons, the same load as the other frameworks. A deployment with the default returns
100 rows per page; at the default, an earlier batch
([results](v0.3/results.md#earlier-batch-default-page-size)) read 1.564–1.660× on large.

Small queries in web frameworks gain little because parsing and validation dominate. Strawberry gains nothing as
shipped (up to 3 % slower on large, within the 5 % gate). django-graphex gains only 1.754–1.877× on large:
the ORM and the view are the rest of the request. The Apple M3 Max table, and the django-graphex 4.4.0,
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
