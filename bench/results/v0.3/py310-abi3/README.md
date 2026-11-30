# abi3 floor: 3.10 or 3.12

Apple M3 Max, Darwin 27.2.0, CPython 3.12.11, graphql-core 3.3.2, `python -m bench.compare --repeat 21`,
arms run one after the other. Base commit `9030ea3` plus the feature-gated pyo3 `abi3-py310` / `abi3-py312`
change in this branch.

- `wheel-cp312-abi3.*` and `wheel-cp310-abi3.*`: the two release wheels (`maturin build --release`, with and
  without `--no-default-features --features abi3-py312`) installed in separate 3.12 venvs. This is the controlled pair.
- `venv-before-abi3-py312.*` and `venv-after-abi3-py310.*`: the same change measured as `uv run` editable builds
  before and after lowering the floor.

Conclusion: `large`, `small`, `small-fresh` and `large-fresh` are within noise. The `introspection` case (the
fallback path) is slower with `abi3-py310` in every pair, by 4 to 9 % (fast median 888 to 920 ms with
`abi3-py312`, 953 to 990 ms with `abi3-py310`, IQR 0.7 to 1.9 %) while plain graphql-core is unchanged. `mixed` and
`mixed-marked` have IQRs of 17 to 250 % and decide nothing. So the floor is not lowered for everyone: two wheels
per platform, `cp310-abi3` for 3.10 and 3.11 and `cp312-abi3` for 3.12 and newer. The cause (tuple-based calls in
place of vectorcall) is the expected one, but it was not profiled here.
