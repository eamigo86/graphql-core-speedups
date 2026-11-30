# graphql-core-speedups

An optional Rust ([PyO3](https://pyo3.rs)) accelerator for
[graphql-core](https://github.com/graphql-python/graphql-core) execution. Plug it in with one argument;
the results are graphql-core's own.

```python
from graphql import execute_sync
from graphql_core_speedups import FastExecutor

result = execute_sync(schema, document, root_value, executor_class=FastExecutor)
```

!!! note "Status: v0.1.0 released, 0.2.0 unreleased"
    Tested with graphql-core **3.3.1** and **3.3.2**. The released 0.1.x is synchronous only and native per
    whole object. The 0.2.0 branch (not on PyPI) adds mixed objects, native async execution, framework
    [markers](usage/markers.md) and `is_type_of`; see the [Changelog](changelog.md). The figures below are
    the measured v0.1 ones. See [Limitations](usage/limitations.md) for what is not covered.

## What to expect

How much faster depends on how much of the response uses graphql-core's default resolver. Each custom
resolver hands control back to Python.

| Workload | Faster than plain graphql-core |
|----------|-------------------------------:|
| Large response from [graphql-core#189](https://github.com/graphql-python/graphql-core/issues/189): 5,000 persons, every field on the default resolver, non-null types, dataclass objects | 13.4–14.5× |
| Small query on the same schema (one person, 17 fields) | 4.3–4.4× |
| The large query with a custom resolver on `Person.name` and `Pet.name` | about 1.5× |
| Operations that cannot use the native path (introspection: every field has a resolver) | no faster, at most 1.5 % slower |

!!! warning "One machine"
    The ranges span the v0.1 runs, each interleaved with plain graphql-core in the same process. All of
    them ran on one Apple M3 Max with CPython 3.12.11. Linux x86-64 and other CPython versions have not
    been measured yet. See [Benchmarks](benchmarks.md).

## Where next

- [Installation](installation.md) and the [Quick Start](quickstart.md) get you running in a minute.
- [Why an accelerator?](why.md) explains the problem and what this does and does not do.
- [Integrations](integrations/index.md) has install and usage steps for graphql-core, django-graphex,
  Strawberry, Ariadne and Graphene, and for Django, FastAPI and Litestar.
