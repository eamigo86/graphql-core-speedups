"""Tests for the RFC 0001 section 5 verdict rules."""

import pytest

from bench.compare import verdict


@pytest.mark.parametrize(
    ("case", "speedup", "expected"),
    [
        ("large", 3.0, "PASS"),
        ("large", 2.99, "MISS"),
        ("large", 2.0, "MISS"),
        ("large", 1.99, "KILL"),
        ("small", 1 / 1.05, "PASS"),
        ("small", 1 / 1.05 - 1e-6, "MISS"),
        ("small", 1 / 1.10, "MISS"),
        ("small", 1 / 1.10 - 1e-6, "KILL"),
        ("small", 2.0, "PASS"),
        ("introspection", 5.0, "PASS"),
        ("introspection", 1.0, "MISS"),
        ("fallback", 1 / 1.05, "PASS"),
        ("fallback", 1 / 1.05 - 1e-6, "FAIL"),
        ("fallback", 1.0, "PASS"),
        ("mixed", 1 / 1.05, "PASS"),
        ("mixed", 1 / 1.05 - 1e-6, "MISS"),
        ("mixed", 1 / 1.10 - 1e-6, "KILL"),
    ],
)
def test_verdict_boundaries(case: str, speedup: float, expected: str) -> None:
    """Targets are inclusive, kill lines exclusive; blocking criteria FAIL instead of MISS."""
    assert verdict(case, speedup) == expected
