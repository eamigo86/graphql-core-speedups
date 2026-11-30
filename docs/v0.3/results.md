# 0.3.0 — Results: real gain per framework

!!! warning "0.3.0 is unreleased"
    These figures are for the `feat/native-resolvers` branch (not tagged, not on PyPI). PyPI has only 0.1.0;
    its figures are in [v0.1 results](../v0.1/results.md).

**Every framework was timed with and without `FastExecutor`: large responses gain 8–17× where the native
path applies, small web queries gain 1.015–1.056×, and Strawberry and django-graphex 4.4.0 gain nothing
until they mark their resolvers.**

Speed-up = median without `FastExecutor` / median with it. "Native" is whether the native path ran
(on large, `execute_field` calls drop from 95,001 to 1 for graphql-core; the exact counts per row are in the recorded files).

| Framework | Entry point | Large | Small | Mixed | Native |
|-----------|-------------|------:|------:|------:|:------:|
| **graphql-core** 3.3.2 | `execute_sync` | 17.275× | 3.954× | 9.407× | yes |
| | `execute` (async) | 12.448× | 1.919× | 7.822× | yes |
| **Ariadne** 1.1.1 | `graphql_sync` | 17.004× | 1.054× | 8.696× | yes |
| | `graphql` (async) | 11.878× | 1.055× | 7.354× | yes |
| **Strawberry** 0.341.3, (a) as shipped | `execute_sync` | 0.994× | 0.998× | 0.997× | no |
| | `execute` (async) | 0.998× | 1.014× | 0.979× | no |
| Strawberry, (b) markers applied by the harness: **potential, not Strawberry's current behaviour** | `execute_sync` | 16.963× | 1.056× | 5.749× | yes |
| | `execute` (async) | 16.927× | 1.045× | 5.594× | yes |
| **django-graphex** 4.4.0 (PyPI) | `GraphQLView` | 0.995× | 0.968× | 1.001× | no |
| django-graphex with markers (branch `feat/speedups-markers`, django-graphex PR #271, **unreleased**) | `GraphQLView` | 1.667× | 1.040× | 1.675× | yes |
| **FastAPI** 0.165.0 | `def` + `graphql_sync` | 11.751× | 1.018× | not measured | yes |
| | `async def` + `graphql` | 9.527× | 1.030× | not measured | yes |
| **Litestar** 2.25.0 | sync + `sync_to_thread` | 14.415× | 1.015× | not measured | yes |
| | async + `graphql` | 10.784× | 1.035× | not measured | yes |
| **Django** 6.1.3 | sync view + `graphql_sync` | 10.281× | 1.042× | not measured | yes |
| | async view + `graphql` | 8.331× | 1.045× | not measured | yes |
| **Graphene** 3.4.3 | none | not compatible (requires graphql-core < 3.3) | | | not timed |

The web frameworks and django-graphex time the whole request (routing, JSON, and for django-graphex the ORM).
Per-row IQRs and the control arm are in the recorded files listed under [How it was measured](#how-it-was-measured).

## What the numbers say

- **Large responses gain about 8–17× where the native path applies**: from 8.331× (Django async view) to
  17.275× (`execute_sync`). Frameworks add routing and JSON around the same execution, so their gain is lower
  than the library's.
- **Small queries in web frameworks gain little, about 1.015–1.056×.** Parsing and validation dominate, and
  they stay in Python: Ariadne small is 615.218 µs without and 583.586 µs with. Only the bare library gains
  on small (3.954× sync, 1.919× async).
- **Async gains less than sync** in every framework: for example graphql-core 12.448× against 17.275×, Django
  8.331× against 10.281×.
- **Strawberry gains nothing as shipped** (0.979–1.014×, native: no). With the markers applied by the harness
  it reaches 16.963× (sync) and 16.927× (async) on large. Strawberry does not set those markers today.
- **django-graphex gains about 1.67× on a model schema with markers and `middleware=[]`** (large 1.667×,
  `execute_field` 2002 → 1), because the ORM and view work remain. Its own playground benchmark shows 1.10×
  large with `middleware=[]` (29.774 ms → 27.031 ms) and 1.01× small (**measured on the earlier commit
  `d62696c`; its re-run on the final code is pending**). With django-graphex 4.4.0 from PyPI
  there is no gain (0.995× large).
- **As shipped, with 3 middleware entries, there is no native path at all:** middleware disables it (playground, also measured on `d62696c`:
  `failing conditions: ['no middleware']`, large 0.98×, small 1.01×, `execute_field` 1143 → 1143).

## Library cases

`bench.compare --repeat 21`, plain graphql-core against `FastExecutor`, interleaved, recorded in
`bench/results/v0.3/compare-3.3.2.json` and `.txt`:

| Case | Plain median | Fast median | Speed-up | Plain IQR % | Fast IQR % |
|------|-------------:|------------:|---------:|------------:|-----------:|
| large | 154.639 ms | 10.517 ms | 14.70× | 2.4 | 5.8 |
| small | 48.573 µs | 12.045 µs | 4.03× | 1.6 | 1.9 |
| small-fresh (parsed on every call) | 126.033 µs | 92.371 µs | 1.36× | 1.3 | 2.4 |
| large-fresh (parsed on every call) | 155.981 ms | 10.428 ms | 14.96× | 2.2 | 7.6 |
| fallback (introspection) | 1220.326 ms | 830.044 ms | 1.47× | 1.2 | 1.7 |
| mixed | 151.869 ms | 34.948 ms | 4.35× | 1.7 | 58.5 |
| mixed-marked | 152.849 ms | 8.262 ms | 18.50× | 3.3 | 2.9 |

- **`mixed` is noisy**: its fast IQR is 58.5 % in this run, so do not quote 4.35× as a stable figure; the
  earlier runs of the case are in the [changelog](../changelog.md). The framework harness measured the same
  workload with IQRs of 0.9–5.5 % (graphql-core, Ariadne, Strawberry (a) and (b), django-graphex): see the
  summary table, where `execute_sync` mixed is 9.407×.
- **Structural plan reuse is now verified.** Plans are reused across freshly parsed documents only when the
  documents' ASTs are equal; the check costs a little per request. `small-fresh` is 1.36× here (1.51× before
  that verification) and `small` is 4.03×. See [Limitations](../usage/limitations.md#plans-are-shared-by-documents-with-the-same-text).
- **Introspection** (`fallback`) now runs in the native walk and is 1.47×; the recorded `introspection`
  criterion (target 5× or better) is a MISS, as in 0.1.x.
- `large` here (14.70×) and `execute_sync` large in the framework harness (17.275×) are two separate
  measurements of the same case, taken by different scripts; the cause of the gap was not investigated. Do not
  mix them.

## How it was measured

- **Harness:** `bench/frameworks_perf.py`. Per workload it first checks that the results with and without
  `FastExecutor` are identical (formatted data and errors, or the decoded HTTP bodies), and exits non-zero
  otherwise. It then times both interleaved in one process, with the case data frozen by `gc.freeze()`,
  `--repeat 21`, and a **control arm** (the `FastExecutor` call against itself), which should read 1.000×; the
  recorded controls are 0.977–1.038×.
- **One process per framework**, each in its own `uv` environment. Async variants share one event loop for the
  whole process. Web frameworks go through their test clients; django-graphex through the real `GraphQLView`
  with `RequestFactory`, `middleware=[]` and in-memory SQLite. `large` is 5,000 persons, `small` one person
  (17 fields), `mixed` has a custom resolver on `Person.name` and `Pet.name`.
- **Machine and versions:** Apple M3 Max (16 cpus), Darwin 27.2.0, CPython 3.12.11 (the playground:
  CPython 3.14.0, Django 6.0.8), graphql-core 3.3.2, graphql-core-speedups 0.3.0 (commit `a08549b`, working
  tree, native extension loaded; the playground: `d62696c`), ariadne 1.1.1, strawberry-graphql 0.341.3, django-graphex 4.4.0, Django 6.1.3,
  FastAPI 0.165.0 (Starlette 1.10.0, httpx 0.29.0, pydantic 2.14.4), Litestar 2.25.0. Run on 2026-11-30, 10:04–10:25 UTC.
- **Files:** `bench/results/v0.3/compare-3.3.2.{json,txt}`, `bench/results/v0.3/frameworks-perf/*.{json,txt}`
  and `django-graphex-playground.txt`.
- **Commands** (repo root; the script and log of the run live outside the repository):

```bash
uv sync -q && uv run python -m bench.compare --repeat 21 --out bench/results/v0.3/compare-3.3.2.json \
    > bench/results/v0.3/compare-3.3.2.txt 2>&1

RUN="uv run --no-cache --no-project -q --python 3.12 --with $PWD"
GX="django-graphex @ git+file:///Users/eamigo/Documents/Work/django-graphex@feat/speedups-markers"
$RUN python -I bench/frameworks_perf.py --only graphql-core
$RUN --with ariadne python -I bench/frameworks_perf.py --only ariadne
$RUN --with strawberry-graphql python -I bench/frameworks_perf.py --only strawberry
$RUN --with django-graphex python -I bench/frameworks_perf.py --only django-graphex
$RUN --with "$GX" python -I bench/frameworks_perf.py --only django-graphex-markers
$RUN python -I bench/frameworks_perf.py --only graphene
$RUN --with fastapi --with httpx python -I bench/frameworks_perf.py --only fastapi
$RUN --with litestar --with httpx python -I bench/frameworks_perf.py --only litestar
$RUN --with django python -I bench/frameworks_perf.py --only django

# django-graphex's own playground benchmark, from a throwaway worktree of its markers branch
git -C /Users/eamigo/Documents/Work/django-graphex worktree add --detach \
    /Users/eamigo/Documents/Work/django-graphex-worktrees/perf feat/speedups-markers
cd /Users/eamigo/Documents/Work/django-graphex-worktrees/perf
SPEEDUPS=/Users/eamigo/Documents/Work/graphql-core-speedups
uv run --frozen --with $SPEEDUPS python examples/playground/manage.py makemigrations blog
BENCH_SPEEDUPS_SOURCE="feat/native-resolvers d62696c (working tree)" BENCH_SPEEDUPS_LABEL=native-resolvers \
    uv run --frozen --with $SPEEDUPS python benchmarks/fastexecutor_playground.py \
    > $SPEEDUPS/bench/results/v0.3/frameworks-perf/django-graphex-playground.txt 2>&1
git -C /Users/eamigo/Documents/Work/django-graphex worktree remove --force \
    /Users/eamigo/Documents/Work/django-graphex-worktrees/perf
```

## Limits

- **One machine.** Linux is not re-measured for 0.3.0 (not measured). The 0.1.1 Linux baseline is in
  [v0.1 results](../v0.1/results.md#linux-x86-64-github-hosted-runners). Other CPython versions are not
  measured, except the playground on 3.14.0.
- **Machine load.** The laptop was not idle: the load average was 5.52 / 5.11 / 4.88 at the start and
  4.67 / 4.16 / 4.28 at the end, from unrelated system processes. The interleaving and the control arm
  absorb most of it, but absolute medians are not reproducible to the last digit; IQRs are recorded in the files.
- **Strawberry (b) is a simulation.** The harness sets the markers on 72 basic-field closures and on
  `optimized_is_awaitable`; Strawberry does not, and nothing is promised from its maintainers.
- **The django-graphex markers are unreleased.** They live in django-graphex PR #271 (branch
  `feat/speedups-markers`, commit `f70e895`), not in 4.4.0.
- **Graphene** is not compatible and was not timed.
- **The playground figures are from an earlier commit.** `django-graphex-playground.txt` was recorded on
  `d62696c`, before the final measurement; its re-run is pending (the playground script's diagnosis used a
  private function that moved). Every other figure on this page is from `a08549b`.
- The playground uses 11 recorded rounds with the garbage collector enabled, not the 21 rounds and
  `gc.freeze()` of the harness.
