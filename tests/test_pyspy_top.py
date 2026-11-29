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
