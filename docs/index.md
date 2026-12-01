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

| Framework | Data | Entry point | Large | Small | Mixed |
|-----------|------|-------------|------:|------:|------:|
| graphql-core | in memory | `execute_sync` / `execute` (async) | 20.86–22.40× / 10.81–14.25× | 3.93–4.39× / 2.71–3.07× | 7.86–11.09× / 6.50–8.52× |
| Ariadne | in memory | `graphql_sync` / `graphql` (async) | 18.06–20.21×* / 9.98–14.23× | 1.064–1.067× / 1.067–1.072× | 8.80–9.78× / 6.64–8.27× |
| Strawberry, as shipped | in memory | `execute_sync` / `execute` (async) | 1.005–1.014× / 0.998–1.006× (no native path) | 0.997–0.999× / 0.990–0.996× | 1.001–1.006× / 0.991–1.001× |
| Strawberry, markers applied by the harness: potential, not Strawberry's current behaviour | in memory | `execute_sync` / `execute` (async) | 14.55–18.69×* / 15.54–18.35×* | 1.048–1.063× / 1.039–1.054× | 5.46–5.92× / 5.48–5.87× |
| FastAPI | in memory | `def` / `async def` | 11.92–12.82×* / 8.91–10.04× | 0.966–1.021× / 1.004–1.033×* | not measured |
| Litestar | in memory | sync / async | 14.95–16.37× / 10.36–11.44× | 1.012–1.020× / 1.025–1.037× | not measured |
| Django | in memory | sync view / async view | 10.99–11.48× / 8.22–9.10× | 1.044–1.053× / 1.030–1.032× | not measured |
| Django + ORM (control) | ORM | sync view / async view | 2.28–2.49×* / 1.97–2.41×* | 1.026–1.034× / 1.004–1.036× | not measured |
| django-graphex 4.5.0 (PyPI), page size raised to 5,000 | ORM | `GraphQLView` | 1.72–2.00× | 1.035–1.043× | 1.745–1.960×* |

Data: "in memory" is no ORM; "ORM" is loaded from in-memory SQLite on every request.

**django-graphex page size.** The harness raises django-graphex's `DEFAULT_PAGE_SIZE` from 100 to 5,000 so the
list returns all 5,000 persons, the same load as the other frameworks. A deployment with the default returns
100 rows per page; at the default, an earlier batch
([results](v0.3/results.md#earlier-batch-default-page-size)) read 1.564–1.660× on large.

Small queries in web frameworks gain little because parsing and validation dominate. Strawberry gains nothing as
shipped (0.990–1.014×, within noise). Django gains 8.22–11.48× on large with in-memory data but the Django + ORM
control only 1.97–2.49×: loading 5,000 persons through the ORM costs 124.7–214.1 ms without `FastExecutor` and
119.0–205.2 ms with it, which `FastExecutor` does not touch. django-graphex gains 1.72–2.00× on large, bounded by the same ORM load: with `FastExecutor`,
about half of its request is the ORM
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
