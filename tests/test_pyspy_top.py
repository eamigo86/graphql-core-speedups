"""Tests for the py-spy collapsed-stack summarizer."""

from bench.pyspy_top import summarize


def test_summarize_counts_self_and_inclusive() -> None:
    """Strips line numbers, dedupes recursion per stack, and keeps native frames."""
    s = summarize(
        [
            "main (/x/app.py:1);rec (/x/site-packages/graphql/a.py:10);"
            "rec (/x/site-packages/graphql/a.py:12) 3",
            "main (/x/app.py:2);rec (/x/site-packages/graphql/a.py:11) 2",
            "main (/x/app.py:1);<native> (libfoo.so) 5",
        ]
    )
    assert s.total == 10
    assert dict(s.self_samples) == {
        "rec (graphql/a.py)": 5,
        "<native> (libfoo.so)": 5,
    }
    assert dict(s.inclusive) == {
        "main (app.py)": 10,
        "rec (graphql/a.py)": 5,
        "<native> (libfoo.so)": 5,
    }
    assert dict(s.owner) == {"rec (graphql/a.py)": 5, "main (app.py)": 5}


def test_summarize_buckets_unresolved_frames_and_filters_stacks() -> None:
    """Hex-only frames share one bucket per module; ``within`` keeps matching stacks only."""
    s = summarize(
        [
            "main (/x/app.py:1);f (/x/graphql/a.py:3);0x12ffff8d1f0c40 (?) 4",
            "main (/x/app.py:1);f (/x/graphql/a.py:3);0xffff8d6b9d2c (ld-linux-aarch64.so.1) 1",
            "setup (/x/app.py:9) 5",
        ],
        within="f",
    )
    assert s.total == 5
    assert dict(s.self_samples) == {
        "[unresolved native] (?)": 4,
        "[unresolved native] (ld-linux-aarch64.so.1)": 1,
    }
    assert dict(s.owner) == {"f (graphql/a.py)": 5}
