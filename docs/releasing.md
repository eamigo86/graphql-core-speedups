# Release process

1. Make sure the version in the package matches the tag you are about to create.
2. Tag and push: `git tag vX.Y.Z && git push origin vX.Y.Z`.
3. The **Release** workflow builds the abi3 wheels (Linux x86-64 and aarch64, macOS universal2, Windows
   x86-64) and the sdist, and smoke-tests all of them except the cross-compiled Linux aarch64 wheel.
4. The `publish` job waits for a maintainer to approve the `pypi` environment, then uploads to PyPI with
   Trusted Publishing (OIDC): no API token is stored anywhere.
5. After the publish succeeds, the `deploy-docs` job publishes this site to GitHub Pages.

!!! note "Tag and version must match"
    The publish job checks that the sdist for the tag's version exists in the build, and fails otherwise.

`workflow_dispatch` builds and smoke-tests everything without publishing or deploying.

## Documentation-only changes

Between releases, publish documentation changes merged into `main` with the **Docs** workflow: Actions →
Docs → Run workflow, on `main`. It builds the site with `--strict` and deploys it to GitHub Pages. It does
not build or publish the package.
