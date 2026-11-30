# Installation

=== "pip"

    ```bash
    pip install graphql-core-speedups
    ```

=== "uv"

    ```bash
    uv add graphql-core-speedups
    ```

The package requires Python 3.10 or newer and depends on `graphql-core>=3.3.1,<3.4`. The
accelerator hooks graphql-core internals, so only the releases tested in CI use the native path: **3.3.1** and
**3.3.2**. On any other release in the range it warns once (`RuntimeWarning`) and behaves exactly like
graphql-core's `IncrementalExecutor`.

To use the native path on an untested release anyway, set the environment variable
`GRAPHQL_CORE_SPEEDUPS_ALLOW_UNTESTED=1` before importing the package. If an internal that the accelerator
imports has moved, the fallback stays: the variable cannot override a broken import.

## Wheels

Release wheels are built with the stable ABI (`abi3`), so each wheel serves a range of CPython releases: `cp310-abi3` for 3.10 and 3.11, and `cp312-abi3`, which pip prefers on 3.12 and newer. Both are built for every platform:

| Platform | Wheel |
|----------|-------|
| Linux | x86-64 and aarch64 |
| macOS | universal2 |
| Windows | x86-64 |

An sdist is published too. Installing from it (or on a platform without a wheel) compiles the extension, so
it needs a [Rust toolchain](https://rustup.rs).

## Check the install

```python
# _native is the private compiled module: import it only to check the install.
from graphql_core_speedups import FastExecutor, _native

print(_native.__version__)
```

If the compiled extension cannot be imported, `FastExecutor` warns once and behaves exactly like
graphql-core's `IncrementalExecutor`. See [How it works](usage/how-it-works.md#fallback).
