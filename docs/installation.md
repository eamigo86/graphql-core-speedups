# Installation

=== "pip"

    ```bash
    pip install graphql-core-speedups
    ```

=== "uv"

    ```bash
    uv add graphql-core-speedups
    ```

The package requires Python 3.12 or newer and depends on the exact release `graphql-core==3.3.2`: the
accelerator hooks graphql-core internals, so it is pinned, not ranged.

## Wheels

Release wheels are built with the stable ABI (`abi3`), so one wheel serves every CPython from 3.12:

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
