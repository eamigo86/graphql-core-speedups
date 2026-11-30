# Release process

1. Make sure the version in the package matches the tag you are about to create.
2. Tag and push: `git tag vX.Y.Z && git push origin vX.Y.Z`.
3. The **Release** workflow builds two abi3 wheels per platform, `cp310-abi3` and `cp312-abi3` (Linux x86-64 and aarch64, macOS universal2, Windows
   x86-64), and the sdist, and smoke-tests all of them except the cross-compiled Linux aarch64 wheel.
4. The `publish` job waits for a maintainer to approve the `pypi` environment, then uploads to PyPI with
   Trusted Publishing (OIDC): no API token is stored anywhere.
5. After the publish succeeds, the `deploy-docs` job publishes this site to GitHub Pages.

!!! note "Tag and version must match"
    The publish job checks that the sdist for the tag's version exists in the build, and fails otherwise.

`workflow_dispatch` builds and smoke-tests everything without publishing or deploying.

## Supporting a new graphql-core release

When graphql-core publishes a release inside the `<3.4` range (or a new minor, after widening the range):

1. Run the checks against it without touching the lock. The version being tested is printed first:
   ```bash
   V=3.3.3
   uv run --with graphql-core==$V python -c "import graphql; print(graphql.__version__)"
   uv run --with graphql-core==$V pytest -q
   GRAPHQL_CORE_VERSION=$V sh tests/upstream/run.sh
   ```
   `HYPOTHESIS_PROFILE=ci` runs the differential test at its CI size. The upstream script clones the
   release tag and requires 0 differences.
2. If everything passes, add the version to `TESTED_GRAPHQL_CORE` in
   `python/graphql_core_speedups/executor.py` and to both `core` matrices in `.github/workflows/ci.yml`.
3. Release as above. A release that is not in the set still installs, but warns and runs as plain graphql-core.

The weekly **Compat (graphql-core main)** workflow runs the same checks against graphql-core `main` with
`GRAPHQL_CORE_SPEEDUPS_ALLOW_UNTESTED=1`. It never blocks a pull request: read it as an early warning.

## Documentation-only changes

Between releases, publish documentation changes merged into `main` with the **Docs** workflow: Actions →
Docs → Run workflow, on `main`. It builds the site with `--strict` and deploys it to GitHub Pages. It does
not build or publish the package.
