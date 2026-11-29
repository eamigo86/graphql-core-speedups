"""Smoke test for the compiled extension."""

from importlib.metadata import version

from graphql_core_speedups import _native


def test_native_extension_reports_package_version() -> None:
    """The compiled module loads and reports the installed distribution version."""
    assert _native.__version__ == version("graphql-core-speedups")
