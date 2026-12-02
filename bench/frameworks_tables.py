# ruff: noqa: RUF001, RUF002
# (the tables print the en dash and the multiplication sign of the results page)
"""Print the per-framework tables of the results page from a recorded Linux batch.

Reads the ``run-<id>/`` directories of one batch of the ``frameworks`` job of
``.github/workflows/bench.yml`` (one ``<framework>.json`` per framework, plus
``graphex-profile.json`` and ``machine.txt``) and prints Markdown: the large, small and mixed
tables (each cell is the range over the runs), the per-run large medians, the ORM and
django-graphex layer arithmetic, and the profile of one django-graphex large request. Every
figure in ``docs/v0.3/results.md`` under "Per framework" is printed here, so none is typed by
hand. From the repo root::

    uv run python -m bench.frameworks_tables bench/results/v0.3/linux/frameworks-graphex-24f9081
"""

from __future__ import annotations

import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_BRACKET = "(b) POTENTIAL, NOT STRAWBERRY'S BEHAVIOUR (markers applied by the harness): "
_B = "(b) markers applied by the harness: "
_A = "(a) as shipped: "
_GX = "GraphQLView (RequestFactory)"

# (framework label, file, sync variant, async variant or None, sync label, async label)
_PAIRS: list[tuple[str, str, str, str | None, str, str]] = [
    (
        "graphql-core",
        "graphql-core",
        "execute_sync",
        "execute (async)",
        "`execute_sync`",
        "`execute` (async)",
    ),
    (
        "Ariadne",
        "ariadne",
        "graphql_sync",
        "graphql (async)",
        "`graphql_sync`",
        "`graphql` (async)",
    ),
    (
        "Litestar",
        "litestar",
        "sync + sync_to_thread",
        "async + graphql",
        "sync + `sync_to_thread`",
        "async",
    ),
    (
        "FastAPI",
        "fastapi",
        "def + graphql_sync",
        "async def + graphql",
        "`def` + `graphql_sync`",
        "`async def`",
    ),
    (
        "Django in memory",
        "django",
        "sync view + graphql_sync",
        "async view + graphql",
        "sync view",
        "async view",
    ),
    (
        "Django + ORM (control)",
        "django-orm",
        "sync view + graphql_sync",
        "async view + graphql",
        "sync view",
        "async view",
    ),
    (
        "Strawberry (a) as shipped",
        "strawberry",
        _A + "execute_sync",
        _A + "execute (async)",
        "`execute_sync`",
        "`execute` (async)",
    ),
    (
        "Strawberry (b) markers applied by the harness",
        "strawberry",
        _B + "execute_sync",
        _B + "execute (async)",
        "`execute_sync`",
        "`execute` (async)",
    ),
    ("django-graphex", "django-graphex", _GX, None, "`GraphQLView`", ""),
]
_ORDER = [*sorted({p[1] for p in _PAIRS}), "graphex-profile"]


@dataclass(frozen=True)
class Run:
    """One run of the batch: its id, CPU and the parsed JSON of every file.

    Attributes:
        run_id: The workflow run id, from the directory name.
        cpu: The runner's CPU model, from ``machine.txt``.
        files: Parsed JSON per file stem (``graphql-core``, ``graphex-profile``, ...).
    """

    run_id: str
    cpu: str
    files: dict[str, Any]

    def row(self, fw: str, variant: str, workload: str) -> dict[str, Any]:
        """Return the benchmark row of a framework variant and workload.

        Args:
            fw: File stem of the framework.
            variant: Variant name, with the Strawberry (b) prefix already shortened.
            workload: ``large``, ``small`` or ``mixed``.

        Returns:
            The row dict as recorded by ``bench/frameworks_perf.py``.

        Raises:
            KeyError: If the run has no such row.
        """
        for r in self.files[fw]["rows"]:
            if r["workload"] == workload and r["variant"].replace(_BRACKET, _B) == variant:
                return dict(r)
        raise KeyError((self.run_id, fw, variant, workload))


def load(batch: Path) -> list[Run]:
    """Load every ``run-*`` directory of a batch, sorted by run id.

    Args:
        batch: Directory holding the ``run-<id>/`` directories.

    Returns:
        One ``Run`` per directory.
    """
    runs = []
    for d in sorted(batch.glob("run-*")):
        machine = (d / "machine.txt").read_text().splitlines()
        cpu = next(ln.split(":", 1)[1].strip() for ln in machine if ln.startswith("Model name"))
        files = {s: json.loads((d / f"{s}.json").read_text()) for s in _ORDER}
        runs.append(Run(d.name.removeprefix("run-"), cpu, files))
    return runs


def rng(values: Sequence[float], fmt: str = "{:.2f}") -> str:
    """Format the min-max range of values, collapsing it when both ends print the same.

    Args:
        values: The readings, one per run.
        fmt: Format of each end.

    Returns:
        ``lo–hi`` with an en dash, or one number.
    """
    lo, hi = fmt.format(min(values)), fmt.format(max(values))
    return lo if lo == hi else f"{lo}–{hi}"


def _ms_fmt(values: Sequence[float]) -> str:
    """Pick the number of decimals for medians in ms from their size."""
    top = max(values)
    return "{:.3f}" if top < 10 else "{:.1f}"


def _cells(runs: list[Run], fw: str, variant: str, workload: str) -> dict[str, str]:
    """Format the cells of one variant and workload as ranges over the runs.

    Args:
        runs: The runs of the batch.
        fw: File stem of the framework.
        variant: Variant name.
        workload: ``large``, ``small`` or ``mixed``.

    Returns:
        Strings for ``without``, ``with``, ``speedup``, ``control``, ``iqr``, ``ef`` and
        ``identical``. The speed-up carries ``*`` when an arm's IQR is above 10 %.
    """
    rows = [r.row(fw, variant, workload) for r in runs]
    wo = [r["without"]["median_s"] * 1e3 for r in rows]
    wi = [r["with"]["median_s"] * 1e3 for r in rows]
    iq_wo = [r["without"]["iqr_pct"] for r in rows]
    iq_wi = [r["with"]["iqr_pct"] for r in rows]
    noisy = "*" if max(iq_wo + iq_wi) > 10 else ""
    ef = sorted({f"{r['execute_field_without']:,} → {r['execute_field_with']:,}" for r in rows})
    fmt = _ms_fmt(wo)
    return {
        "without": rng(wo, fmt),
        "with": rng(wi, fmt),
        "speedup": rng([r["speedup"] for r in rows]) + "×" + noisy,
        "control": rng([r["control"] for r in rows], "{:.3f}") + "×",
        "iqr": f"{rng(iq_wo, '{:.1f}')} / {rng(iq_wi, '{:.1f}')}",
        "ef": ", ".join(ef),
        "identical": "yes" if all(r["identical"] for r in rows) else "NO",
    }


def large_table(runs: list[Run]) -> list[str]:
    """Build the large-workload table, one row per entry point.

    Args:
        runs: The runs of the batch.

    Returns:
        Markdown lines.
    """
    out = [
        "| Framework | Variant (entry point) | Without (ms) | With FastExecutor (ms) | Speed-up | "
        "Control | IQR % without / with | `execute_field` without → with | Identical |",
        "|---|---|--:|--:|--:|--:|--:|--:|:-:|",
    ]
    for name, fw, sync, asyn, sync_label, async_label in _PAIRS:
        first = name
        for key, label in ((sync, sync_label), (asyn, async_label)):
            if key is None:
                continue
            c = _cells(runs, fw, key, "large")
            out.append(
                f"| {first} | {label} | {c['without']} | {c['with']} | {c['speedup']} | "
                f"{c['control']} | {c['iqr']} | {c['ef']} | {c['identical']} |"
            )
            first = ""
    return out


def pair_table(runs: list[Run], workload: str) -> list[str]:
    """Build the small or mixed table, with sync and async in one cell as ``sync / async``.

    Args:
        runs: The runs of the batch.
        workload: ``small`` or ``mixed``.

    Returns:
        Markdown lines. Frameworks that do not measure the workload are left out.
    """
    out = [
        "| Framework | Variant | Without (ms) | With (ms) | Speed-up | `execute_field` |",
        "|---|---|--:|--:|--:|--:|",
    ]
    for name, fw, sync, asyn, sync_label, async_label in _PAIRS:
        if workload == "mixed" and fw in {"litestar", "fastapi", "django", "django-orm"}:
            continue
        cs = [_cells(runs, fw, k, workload) for k in (sync, asyn) if k is not None]
        cells = [" / ".join(c[col] for c in cs) for col in ("without", "with", "speedup")]
        ef = " / ".join(dict.fromkeys(c["ef"] for c in cs))
        label = f"{sync_label} / {async_label}" if asyn else sync_label
        out.append(f"| {name} | {label} | {cells[0]} | {cells[1]} | {cells[2]} | {ef} |")
    return out


def _med(run: Run, fw: str, variant: str) -> tuple[float, float, dict[str, Any]]:
    """Return the large medians without and with ``FastExecutor`` in ms, and the row."""
    r = run.row(fw, variant, "large")
    return r["without"]["median_s"] * 1e3, r["with"]["median_s"] * 1e3, r


def per_run_table(runs: list[Run]) -> list[str]:
    """Build the per-run large table (medians in ms, without → with).

    Args:
        runs: The runs of the batch.

    Returns:
        Markdown lines.
    """
    out = [
        "| Run | CPU | django-graphex without → with (speed-up, with-arm IQR) | "
        "Django + ORM (sync view) | Django in memory (sync view) | graphql-core `execute_sync` |",
        "|---|---|--:|--:|--:|--:|",
    ]
    for run in runs:
        gx_wo, gx_wi, gx = _med(run, "django-graphex", _GX)
        cells = [
            f"{gx_wo:.1f} → {gx_wi:.1f} ({gx['speedup']:.2f}×, IQR {gx['with']['iqr_pct']:.1f} %)"
        ]
        for fw, variant in (
            ("django-orm", "sync view + graphql_sync"),
            ("django", "sync view + graphql_sync"),
            ("graphql-core", "execute_sync"),
        ):
            a, b, r = _med(run, fw, variant)
            cells.append(f"{a:.1f} → {b:.1f} ({r['speedup']:.2f}×)")
        out.append(f"| {run.run_id} | {' '.join(run.cpu.split()[:3])} | {' | '.join(cells)} |")
    return out


def arithmetic(runs: list[Run]) -> list[str]:
    """Print the ORM load, django-graphex layer, time saved and the Amdahl ceiling.

    All of it is arithmetic on measured medians (sync views): the ORM load is Django + ORM minus
    Django in memory, the layer is django-graphex minus Django + ORM, and the ceiling is the
    without-arm total divided by what stays with zero execute time (``orm``, ``json`` and
    ``other`` of the profile's with-arm).

    Args:
        runs: The runs of the batch.

    Returns:
        Markdown bullet lines.
    """
    sync = "sync view + graphql_sync"
    orm_wo, orm_wi, layer_wo, layer_wi, save_gx, save_orm = [], [], [], [], [], []
    ceil, orm_share, inflation = [], [], []
    for run in runs:
        gx_wo, gx_wi, _ = _med(run, "django-graphex", _GX)
        o_wo, o_wi, _ = _med(run, "django-orm", sync)
        m_wo, m_wi, _ = _med(run, "django", sync)
        orm_wo.append(o_wo - m_wo)
        orm_wi.append(o_wi - m_wi)
        layer_wo.append(gx_wo - o_wo)
        layer_wi.append(gx_wi - o_wi)
        save_gx.append(gx_wo - gx_wi)
        save_orm.append(o_wo - o_wi)
        arms = run.files["graphex-profile"]["arms"]
        keep = sum(arms["with"]["phases"][p]["ms"] for p in ("orm", "json", "other"))
        ceil.append(arms["without"]["plain_ms"] / keep)
        orm_share.append(arms["with"]["phases"]["orm"]["pct"])
        inflation += [arms["without"]["inflation"], arms["with"]["inflation"]]
    rows = [r["rows"] for run in runs for r in run.files.values() if "rows" in r]
    flat = [row for rs in rows for row in rs]
    return [
        f"- ORM load of 5,000 persons (Django + ORM minus Django in memory, sync view): "
        f"{rng(orm_wo, '{:.1f}')} ms without, {rng(orm_wi, '{:.1f}')} ms with.",
        f"- django-graphex layer (django-graphex minus Django + ORM, sync view): "
        f"{rng(layer_wo, '{:.1f}')} ms without, {rng(layer_wi, '{:.1f}')} ms with.",
        f"- `FastExecutor` saves {rng(save_gx, '{:.1f}')} ms of django-graphex's request and "
        f"{rng(save_orm, '{:.1f}')} ms of Django + ORM's (sync view).",
        f"- `orm` share of django-graphex's request with `FastExecutor`: "
        f"{rng(orm_share, '{:.1f}')} %.",
        f"- Ceiling, arithmetic on the profile (without total / (orm + json + other) with "
        f"`FastExecutor`): {rng(ceil, '{:.2f}')}×.",
        f"- Timer inflation of the profile (instrumented over uninstrumented): "
        f"{rng(inflation, '{:.3f}')}×.",
        f"- Every control arm ({len(flat)} readings over {len(runs)} runs): "
        f"{rng([r['control'] for r in flat], '{:.3f}')}×; identical responses in "
        f"{sum(1 for r in flat if r['identical'])} of {len(flat)}.",
    ]


def summary_table(runs: list[Run]) -> list[str]:
    """Build the short table of the README and the home page: speed-ups only, sync / async paired.

    Args:
        runs: The runs of the batch.

    Returns:
        Markdown lines. A workload a framework does not measure reads ``not measured``.
    """
    out = [
        "| Framework | Entry point | Large | Small | Mixed |",
        "|---|---|--:|--:|--:|",
    ]
    for name, fw, sync, asyn, sync_label, async_label in _PAIRS:
        keys = [k for k in (sync, asyn) if k is not None]
        cols = []
        for workload in ("large", "small", "mixed"):
            if workload == "mixed" and fw in {"litestar", "fastapi", "django", "django-orm"}:
                cols.append("not measured")
            else:
                cols.append(" / ".join(_cells(runs, fw, k, workload)["speedup"] for k in keys))
        label = f"{sync_label} / {async_label}" if asyn else sync_label
        out.append(f"| {name} | {label} | {cols[0]} | {cols[1]} | {cols[2]} |")
    return out


def profile_table(runs: list[Run]) -> list[str]:
    """Build the profile table of one django-graphex large request.

    Args:
        runs: The runs of the batch.

    Returns:
        Markdown lines: ms and share per phase, ranges over the runs.
    """
    arms = [r.files["graphex-profile"]["arms"] for r in runs]
    out = [
        "| Phase | Without FastExecutor (ms) | Without (%) | With FastExecutor (ms) | With (%) |",
        "|---|--:|--:|--:|--:|",
    ]
    for ph in ("orm", "parse+validate", "execute", "json", "other"):
        names = ("parse", "validate") if ph == "parse+validate" else (ph,)
        cols = []
        for arm in ("without", "with"):
            ms = [sum(a[arm]["phases"][n]["ms"] for n in names) for a in arms]
            pct = [sum(a[arm]["phases"][n]["pct"] for n in names) for a in arms]
            calls = sum(a[arm]["phases"][n]["calls"] for a in arms for n in names)
            if ph == "parse+validate" and calls == 0:
                cols += ["0 calls", ""]
            else:
                cols += [rng(ms, "{:.1f}"), rng(pct, "{:.1f}")]
        out.append(f"| `{ph}` | {cols[0]} | {cols[1]} | {cols[2]} | {cols[3]} |")
    tot = [rng([a[arm]["plain_ms"] for a in arms], "{:.1f}") for arm in ("without", "with")]
    out.append(f"| **total, timers off** | {tot[0]} | | {tot[1]} | |")
    return out


def report(batch: Path) -> str:
    """Render every table of the batch as one Markdown text.

    Args:
        batch: Directory holding the ``run-<id>/`` directories.

    Returns:
        The text printed by ``main``.
    """
    runs = load(batch)
    parts: list[tuple[str, list[str]]] = [
        ("Summary (README and home page)", summary_table(runs)),
        ("Large workload (5,000 persons)", large_table(runs)),
        ("Small workload (one person, 17 fields)", pair_table(runs, "small")),
        ("Mixed workload (large with a custom resolver on name)", pair_table(runs, "mixed")),
        ("Per run, large (medians in ms)", per_run_table(runs)),
        ("ORM load and django-graphex layer", arithmetic(runs)),
        ("Profile of one django-graphex large request", profile_table(runs)),
    ]
    text = [f"Runs: {', '.join(f'{r.run_id} ({r.cpu})' for r in runs)}"]
    for title, lines in parts:
        text += ["", f"### {title}", "", *lines]
    return "\n".join(text)


def main(argv: Sequence[str] | None = None) -> None:
    """Print the report for the batch directory given as the first argument."""
    args = sys.argv[1:] if argv is None else list(argv)
    if len(args) != 1:
        sys.exit("usage: python -m bench.frameworks_tables BATCH_DIR")
    print(report(Path(args[0])))


if __name__ == "__main__":
    main()
