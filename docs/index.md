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
django-graphex at `24f9081`, the code released as 4.6.1, installed from GitHub), CPython 3.12.16, graphql-core 3.3.2.
Each cell is the range over the three runs; a range marked * includes a reading with an arm whose IQR is
above 10 %. The machines, the commands and the native flag are in [per framework](v0.3/results.md#per-framework):

| Framework | Entry point | Large | Small | Mixed |
|---|---|--:|--:|--:|
| graphql-core | `execute_sync` / `execute` (async) | 27.30–34.21× / 16.15–18.77× | 3.96–4.18× / 2.69–3.15× | 11.84–12.77× / 9.53–9.94× |
| Ariadne | `graphql_sync` / `graphql` (async) | 27.35–30.24× / 15.86–16.88× | 1.06× / 1.05–1.06× | 9.60–10.51× / 7.95–8.86× |
| Litestar | sync + `sync_to_thread` / async | 20.47–23.03× / 13.80–14.58× | 1.02× / 1.03× | not measured |
| FastAPI | `def` + `graphql_sync` / `async def` | 11.80–16.86×* / 9.71–11.67× | 1.02–1.07× / 0.96–1.08×* | not measured |
| Django in memory | sync view / async view | 13.28–14.82×* / 10.29–11.08× | 1.05× / 1.03–1.04× | not measured |
| Django + ORM (control) | sync view / async view | 2.36–2.49× / 2.27–2.54× | 1.03× / 1.03× | not measured |
| Strawberry (a) as shipped | `execute_sync` / `execute` (async) | 0.98–1.00× / 0.98–1.00× | 0.99–1.01× / 0.99× | 1.00–1.02× / 0.96–0.99× |
| Strawberry (b) markers applied by the harness | `execute_sync` / `execute` (async) | 14.49–16.86× / 14.66–15.69×* | 1.04–1.05× / 1.04–1.05× | 5.28–5.57× / 5.29–5.72× |
| django-graphex | `GraphQLView` | 1.92–2.35×* | 1.05× | 1.99–2.33×* |

Django + ORM and django-graphex load the root from in-memory SQLite on every request; every other row reads a
Python object in memory.

**django-graphex page size.** The harness raises django-graphex's `DEFAULT_PAGE_SIZE` from 100 to 5,000 so the
list returns all 5,000 persons, the same load as the other frameworks. A deployment with the default returns
100 rows per page; at the default, an earlier batch
([results](v0.3/results.md#earlier-batch-default-page-size)) read 1.564–1.660× on large.

Small queries in web frameworks gain little because parsing and validation dominate. Strawberry gains nothing as
shipped (0.96–1.02× across large, small and mixed, within noise). Django gains 10.29–14.82× on large with in-memory data but the Django + ORM
control only 2.27–2.54×: loading 5,000 persons through the ORM costs 161.7–202.6 ms without `FastExecutor` and
155.7–200.2 ms with it, which `FastExecutor` does not touch. django-graphex gains 1.92–2.35× on large, bounded by the same ORM load: with `FastExecutor`,
about two thirds of its request is the ORM (63.7–66.2 %)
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
