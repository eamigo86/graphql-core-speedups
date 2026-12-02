# ruff: noqa: RUF001
"""Check that the framework tables script reproduces known figures of the recorded batch."""

from pathlib import Path

from bench.frameworks_tables import report, rng

BATCH = Path(__file__).parents[1] / "bench/results/v0.3/linux/frameworks-graphex-24f9081"


def test_rng_collapses_equal_ends() -> None:
    """A range whose ends print the same is one number; otherwise an en dash joins them."""
    assert rng([1.001, 1.004]) == "1.00"
    assert rng([2.0, 1.5]) == "1.50–2.00"


def test_recorded_batch_tables() -> None:
    """The recorded batch prints the large django-graphex row and the ORM load range."""
    text = report(BATCH)
    assert (
        "| django-graphex | `GraphQLView` | 493.4–670.3 | 241.7–285.8 | 1.92–2.35×* "
        "| 0.985–0.999× | 2.5–4.7 / 5.3–12.7 | 100,002 → 1 | yes |" in text
    )
    assert "| graphql-core | `execute_sync` | 243.9–337.1 | 7.9–9.9 | 27.30–34.21× |" in text
    assert "161.7–202.6 ms without, 155.7–200.2 ms with." in text
    assert "| django-graphex | `GraphQLView` | 1.92–2.35×* | 1.05× | 1.99–2.33×* |" in text
