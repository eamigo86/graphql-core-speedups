# Contributing

The extension is built with [maturin](https://www.maturin.rs) and managed with [uv](https://docs.astral.sh/uv/).
You need a Rust toolchain and Python 3.10 or newer.

```bash
uv sync                                    # builds the extension (release profile)
# For benchmarks on 3.12+, build what pip installs there (the cp312-abi3 wheel):
# MATURIN_PEP517_ARGS="--no-default-features --features abi3-py312" uv sync --reinstall-package graphql-core-speedups
uv run pytest -q
HYPOTHESIS_PROFILE=ci uv run pytest -q tests/test_differential.py
sh tests/upstream/run.sh
uv run python -m bench.compare             # interleaved plain-vs-fast timings and verdicts
```

## Checks

CI runs these on every pull request:

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy
cargo clippy --workspace --all-targets -- -D warnings
cargo test -p graphql-core-speedups-core
```

Benchmarks do not run in CI: shared runners are too noisy. Every published figure comes from `bench/`
scripts run on a fixed machine.

## Documentation

The site is built with [Zensical](https://zensical.org) from `docs/` and `zensical.yml`.

```bash
uv run --group docs zensical serve -f zensical.yml          # live preview
uv run --group docs zensical build --clean -f zensical.yml  # build into site/
```
