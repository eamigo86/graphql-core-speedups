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

**0.3.0.** Timed with and without `FastExecutor` in every framework; the full table, the
commands and the limits are in [0.3.0 results](v0.3/results.md):

| Entry point | Large (5,000 persons) | Small (one person) |
|-------------|----------------------:|-------------------:|
| graphql-core `execute_sync` / `execute` (async) | 17.275× / 12.448× | 3.954× / 1.919× |
| Ariadne `graphql_sync` / `graphql` (async) | 17.004× / 11.878× | 1.054× / 1.055× |
| FastAPI, Litestar, Django (sync and async handlers) | 8.331–14.415× | 1.015–1.045× |
| Strawberry, as shipped | 0.994× / 0.998× (no native path) | 0.998× / 1.014× |
| django-graphex 4.4.0 (PyPI) | 0.995× (no native path) | 0.968× |
| django-graphex with markers (PR #271, shipped in 4.5.0; measured on the PR branch) | 1.667× | 1.040× |
| django-graphex with middleware scoping (PR #273, shipped in 4.5.0; measured at the PR's commit), playground | 1.103× | 1.000× |

Small queries in web frameworks gain little because parsing and validation dominate. django-graphex gains little
even with markers (the ORM and the view dominate). Its "PR" rows were measured on those PR branches, not on the
4.5.0 package that ships them. The reason for each row is in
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
