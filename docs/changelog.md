# Changelog

## 0.1.1

- graphql-core is now required as `>=3.3.1,<3.4` instead of exactly `3.3.2`. CI tests 3.3.1 and 3.3.2 on
  every change, and graphql-core `main` every week without blocking.
- On a graphql-core release outside the tested ones, or when a graphql-core internal has moved,
  importing the package warns once (`RuntimeWarning`) and `FastExecutor` behaves exactly like
  `IncrementalExecutor`. Set `GRAPHQL_CORE_SPEEDUPS_ALLOW_UNTESTED=1` to use the native path on an untested
  release.
- graphql-core 3.3.0 is not supported: its plain executor and scalars differ from 3.3.1 and 3.3.2.

## 0.1.0

First release.

- `FastExecutor`: a graphql-core 3.3.2 `IncrementalExecutor` that completes plain subtrees natively in Rust.
- Synchronous execution only. Errors are completed natively and match graphql-core's.
- Measured on one machine (Apple M3 Max, CPython 3.12.11): 13.4–14.5× on the graphql-core#189 response,
  4.3–4.4× on a small query, about 1.5× with custom resolvers on two fields, and at most 1.5 % slower when
  the native path cannot be used.
- graphql-core's own `tests/execution` suite passes with `FastExecutor` as the default executor: 738/738.
- abi3 wheels for CPython 3.12 and newer on Linux (x86-64, aarch64), macOS (universal2) and Windows
  (x86-64), plus an sdist.

See [v0.1 results](v0.1/results.md) for the figures and [Limitations](usage/limitations.md) for what is not
covered.
