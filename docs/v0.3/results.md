# 0.3.0 — Results: real gain per framework

These figures are for 0.3.0. The Linux per-framework tables below come from one batch of 0.3.1 with django-graphex at `24f9081`, the code released as 4.6.1 ([per framework](#per-framework)). The 0.1.0 figures are in [v0.1 results](../v0.1/results.md).

**Every framework was timed with and without `FastExecutor`: large responses gain 8–17× on the M3 Max
(9.71–34.21× on Linux with in-memory data, [per framework](#per-framework)) where the native path applies, small web queries gain
1.015–1.056×, Strawberry and django-graphex 4.4.0 gained nothing as shipped, and even with markers django-graphex
gains only 1.03–1.67× on the M3 Max at its default page size (1.92–2.35× on large on Linux with django-graphex at `24f9081`, the code released as 4.6.1, and the page size
raised to 5,000; about two thirds of its request with `FastExecutor` is the ORM, see [below](#where-django-graphexs-request-goes)), because the ORM and the view dominate. With the middleware scoping of django-graphex PR #273
(shipped in 4.5.0, measured at the PR's commit), its playground gains 1.103× from `FastExecutor`; the larger
part of the gain there, 1.431×, is django-graphex's own and needs no library.**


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
| django-graphex with markers (branch `feat/speedups-markers`, django-graphex PR #271, **shipped in 4.5.0; measured on the PR branch**) | `GraphQLView` | 1.667× | 1.040× | 1.675× | yes |
| django-graphex with middleware scoping (django-graphex PR #273, **shipped in 4.5.0; measured at the PR's commit**), playground as configured | `GraphQLView` | 1.103× | 1.000× | not measured | yes |
| **FastAPI** 0.165.0 | `def` + `graphql_sync` | 11.751× | 1.018× | not measured | yes |
| | `async def` + `graphql` | 9.527× | 1.030× | not measured | yes |
| **Litestar** 2.25.0 | sync + `sync_to_thread` | 14.415× | 1.015× | not measured | yes |
| | async + `graphql` | 10.784× | 1.035× | not measured | yes |
| **Django** 6.1.3 | sync view + `graphql_sync` | 10.281× | 1.042× | not measured | yes |
| | async view + `graphql` | 8.331× | 1.045× | not measured | yes |
| **Graphene** 3.4.3 | none | not compatible (requires graphql-core < 3.3) | | | not timed |

This table is the earlier single-machine measurement (Apple M3 Max). Its django-graphex rows ran at django-graphex's
default page size, so the large query returned 100 of the 5,000 persons (`execute_field` 2,002 → 1 with the
native path). The Linux table [below](#per-framework) pages django-graphex by 5,000.

The web frameworks and django-graphex time the whole request (routing, JSON, and for django-graphex the ORM).
Per-row IQRs and the control arm are in the recorded files listed under [How it was measured](#how-it-was-measured).

## Why each case gains, or not

**`FastExecutor` only replaces execution: resolving and completing fields after the query is parsed and
validated.** Parsing, validation, HTTP routing, JSON encoding, ORM queries and view code are untouched. So the
speed-up of a request is `total / (total − time saved in execution)`, and it is capped by the share of the
request that execution takes. Two things decide the result for each case: whether the native path ran
(`execute_field` calls drop to 1; the conditions are in
[How it works](../usage/how-it-works.md) and [Limitations](../usage/limitations.md)), and how large that
share is. "Saved" below is the plain median minus the fast median, computed from the recorded files; "share"
is saved divided by the plain median (a lower bound on the execution share, since the native walk still
spends some time).

| Case | Saved, large (share) | Saved, small (share) | Why |
|------|---------------------:|---------------------:|-----|
| graphql-core `execute_sync` | 141.472 ms (94.2 %) | 34.691 µs (74.7 %) | Execution is the whole call; the document is parsed and validated outside the timing. |
| graphql-core `execute` (async) | 154.987 ms (92.0 %) | 41.201 µs (47.9 %) | Same, through a shared event loop. |
| Ariadne `graphql_sync` | 142.094 ms (94.1 %) | 31.632 µs (5.1 %) | Large is execution; small is parse and validate on every call. |
| Ariadne `graphql` (async) | 153.741 ms (91.6 %) | 33.960 µs (5.2 %) | Same. |
| Strawberry (a) `execute_sync` | −1.033 ms (−0.6 %) | −1.416 µs (−0.2 %) | No native path: unmarked hook and resolvers. |
| Strawberry (a) `execute` (async) | −0.388 ms (−0.2 %) | 9.367 µs (1.3 %) | Same. |
| Strawberry (b) `execute_sync` | 154.903 ms (94.1 %) | 34.715 µs (5.3 %) | Native once marked; small is parse and validate. |
| Strawberry (b) `execute` (async) | 155.849 ms (94.1 %) | 29.951 µs (4.3 %) | Same. |
| django-graphex 4.4.0 | −0.040 ms (−0.5 %) | −44.086 µs (−3.3 %) | No native path: unmarked hook and resolvers. |
| django-graphex, markers (PR #271) | 3.388 ms (40.0 %) | 50.726 µs (3.8 %) | Native, but the ORM and the view are most of the request. |
| django-graphex, middleware scoping (PR #273), playground | 2.954 ms (9.3 %) | 0.000 ms (0.0 %) | Native with the playground's real middleware; the ORM, the view and 28.767 ms of the request stay. |
| FastAPI `def` | 144.544 ms (91.5 %) | 25.093 µs (1.8 %) | Native; routing, parse, validation and JSON surround it. |
| FastAPI `async def` | 159.722 ms (89.5 %) | 38.010 µs (3.0 %) | Same. |
| Litestar sync | 144.104 ms (93.1 %) | 14.403 µs (1.5 %) | Same. |
| Litestar async | 157.673 ms (90.7 %) | 30.113 µs (3.4 %) | Same. |
| Django sync view | 142.490 ms (90.3 %) | 27.224 µs (4.0 %) | Same. |
| Django async view | 156.245 ms (88.0 %) | 38.447 µs (4.3 %) | Same. |
| Graphene | not timed | not timed | Needs graphql-core < 3.3; `FastExecutor` needs 3.3. |

The django-graphex rows ran at its default page size (100 of the 5,000 persons).

### graphql-core

- **Verdict:** gains most. `execute_sync` 17.275× large, 3.954× small; `execute` 12.448× large, 1.919× small;
  `mixed` 9.407× and 7.822×.
- **Cause:** the harness runs `execute_sync` (or `execute`) on a document that was parsed and validated once,
  so the timed work is execution only. On large, `execute_field` drops from 95,001 to 1: the whole response is
  completed in the native walk. Nothing else is in the call.
- **Async gains less than sync** on large (12.448× against 17.275×) although it saves more time (154.987 ms
  against 141.472 ms). The fast async arm is 13.538 ms against 8.693 ms for the sync arm, so 4.845 ms of
  async-only cost stays in both arms. The recorded files show the effect but no profile of it, so the cause is
  not established: it is measured, not profiled. On small, the harness runs each async call through
  `RUNNER.run(...)` on a shared event loop, and the async call is 44.835 µs against 11.745 µs fast; that fixed
  cost is likely the loop round trip (an inference, not profiled).
- **`mixed`:** a custom resolver on `Person.name` and `Pet.name` is still called from Python on every object.
  The native walk calls it (0.3.0) instead of handing the field to graphql-core, which keeps the gain high, but
  the fast arm grows from 8.693 ms (large) to 15.902 ms, so 9.407× instead of 17.275×.

### Ariadne

- **Verdict:** same as the library on large (17.004× sync, 11.878× async, `execute_field` 95,001 → 1), almost
  nothing on small (1.054×, 1.055×).
- **Cause:** Ariadne's schema leaves `resolve=None` on plain fields, so the native path applies. Small is
  615.218 µs plain and 583.586 µs fast, and 31.632 µs is saved: about what the bare library saves on the same
  query (34.691 µs). The remaining ~584 µs is parsing, validation and Ariadne's own wrapping, which
  `FastExecutor` does not touch (the bare-library figure is from a document parsed once, so this is an
  inference from two separate measurements).
- `mixed` 8.696× sync and 7.354× async: the same effect as in graphql-core.

### Strawberry

- **(a) As shipped: no gain** (0.994× sync, 0.998× async large; 0.979–1.014× across all rows). `native: no`,
  `execute_field` 95,001 → 95,001: the native path is never taken. Strawberry's `is_awaitable` hook is
  unmarked and its basic-field resolvers are closures without a [marker](../usage/markers.md); either one
  keeps the operation in graphql-core ([Limitations](../usage/limitations.md)). The combined class falls back
  to graphql-core's own completion, so the two arms do the same work and differ by noise
  (control arm 0.991–1.016×).
- **(b) With markers applied by the harness: 16.963× sync, 16.927× async large**, `execute_field` 95,001 → 1.
  This is a simulation, not Strawberry's behaviour: the harness marks 72 basic-field closures
  (`getattr_strict`) and `optimized_is_awaitable`. It shows what marking would give: about the library's
  ratio, because on large execution is 94.1 % of the request. Small is 1.056× and 1.045×: parsing and
  validation stay in Python.
- **Async matches sync in (b)** (16.927× against 16.963×), unlike the other frameworks. This is measured and not
  profiled.
- **`mixed` (b) 5.749× and 5.594×,** lower than graphql-core's 9.407× because the fast arm keeps the custom
  resolver calls in Python: 31.425 ms against 15.902 ms for the bare library. Why Strawberry's resolver calls
  cost more than graphql-core's was not profiled.

### django-graphex

- **4.4.0 from PyPI: no gain** (0.995× large, 0.968× small, 1.001× `mixed`; `execute_field` 2002 → 2002,
  `native: False`). In this harness the view runs with `middleware=[]`, so middleware is not the cause. The
  causes are the two documented in [django-graphex](../integrations/django-graphex.md#what-reaches-the-native-path):
  the view's `is_awaitable` hook (`track_awaitable`) and the model-field resolver closures carry no marker.
  The harness records `native: False` but not which condition failed.
- **With the markers of django-graphex PR #271 (shipped in 4.5.0; measured on the PR branch) and `middleware=[]`: 1.667× large,
  1.040× small, 1.675× `mixed`** (`execute_field` 2002 → 1). The native path runs, but saves only 3.388 ms of
  an 8.470 ms request, 40.0 %. The remaining 5.082 ms is the ORM queries, `RequestFactory`, the view and the
  JSON response, which `FastExecutor` does not touch (not profiled separately). Small saves 50.726 µs of
  1.321 ms, 3.8 %. The large response has 2002 `execute_field` calls where the bare library has 95,001, so
  there is far less execution to remove. The cause: django-graphex pages lists by 100 by default
  (`DEFAULT_PAGE_SIZE = 100`), so `{ people { results {...} } }` returned 100 of the 5,000 persons.
  **With the page size raised to 5,000 (Linux batch, django-graphex at `24f9081`)** the view returns all 5,000 persons, `execute_field`
  goes 100,002 → 1, and django-graphex gains 1.92–2.35× on large; `FastExecutor` saves 251.6–384.4 ms of the
  request, and the ORM and django-graphex's own layer are the rest. With `FastExecutor`, about two thirds of the
  request is the ORM, and django-graphex's own layer is 61.5–98.3 ms over a Django + ORM control
  ([split](#where-django-graphexs-request-goes)).
  there is far less execution to remove (inference from the counts).
- **In django-graphex's own playground, as 4.4.0 shipped it (without PR #273): no native path.**
  The three middleware entries disable it:
  `failing conditions: ['no middleware']`, `_fast=False`, `execute_field` 1143 → 1143, large 43.750 → 43.091 ms
  (1.02×), small 0.428 → 0.431 ms (0.99×).
- **Playground with markers and `middleware=[]`: 1.11× large, 1.03× small.** `failing conditions: none`,
  `execute_field` 1143 → 1, large 29.543 → 26.627 ms (2.916 ms saved of 29.543 ms, 9.9 %), small 0.398 →
  0.387 ms (11 µs saved, 2.8 %). The playground adds ORM queries, pagination and nested list resolvers; the
  diagnosis reports 9 of 20 selected fields as plain reads; the other 11 are not, and are called from the
  native walk (`execute_field` 1143 → 1).
  **The 3 middleware entries cost more than the library saves:** the plain large arm is 43.750 ms with them
  and 29.543 ms without (about 14.2 ms, 32 % of the request), against 2.916 ms saved by `FastExecutor`. Both
  configurations ran in the same benchmark run, one after the other, not interleaved with each other.
- **With the middleware scoping of django-graphex PR #273 (shipped in 4.5.0; measured at the PR's commit), the playground opens
  the native path with its real middleware settings.** The HTTP view runs each bundled middleware only on
  documents it can act on (introspection for `__schema` and `__type`, authentication for a private field name,
  directives for a registered custom directive), so an anonymous document runs with no middleware.
  Diagnosis on the scoped view: `_fast=True`, `failing conditions: none`. Large, plain / `FastExecutor`:
  31.721 / 28.767 ms; small: 0.459 / 0.459 ms.
    - **Attribution.** Scoping alone is 1.431× on large (45.391 → 31.721 ms): django-graphex's own change, and
      every django-graphex user gets it, with no library needed. `FastExecutor` adds **1.103×** on large
      (2.954 ms of 31.721 ms, 9.3 %) and **1.000×** on small. Scoping plus `FastExecutor` against the view
      before scoping is 1.578× (45.391 → 28.767 ms). None of the 1.431× belongs to this library.
    - **Where the middleware cost went.** With all three on, the large query takes 46.793 ms against 32.992 ms
      with none (+13.800 ms). With all three on but django-graphex's per-field coroutine observer off, 35.127 ms
      (+2.135 ms): the observer is 11.665 ms of the 13.800 ms (84.5 %), the middleware themselves the rest.
      Small: +0.039 ms with all three, +0.003 ms without the observer.
    - **Source.** `django-graphex-middleware-scoping.txt` (django-graphex's recorded
      `benchmarks/results/middleware-cost/playground.txt`, commit `196f7d0`). Its `middleware=[]` arms
      (31.873 / 29.270 ms large) are close to the scoped arms, so scoping leaves little middleware cost on
      anonymous documents.
- **Verdict:** for django-graphex 4.4.0 as measured (without PR #273), the library's gain is not
  significant: only a synthetic model schema at its largest size reaches 1.67×, and the playground gains about
  1.10×. With PR #273 the playground still gains about 1.10× from `FastExecutor` (1.103× large, 1.000×
  small); the bigger gain, 1.431×, comes from django-graphex's scoping.

### FastAPI, Litestar, Django

- **Large gains 8.331–14.415×, small 1.015–1.045×.** All three call `graphql_sync` or `graphql` on a native
  schema: `execute_field` 95,001 → 1 on large. Their routing, request validation, JSON encoding and test
  client run around it and do not change: after the speed-up a large request still takes 13.445 ms (FastAPI
  `def`) to 21.313 ms (Django async view), against 8.693 ms for the bare `execute_sync`.
- **Small saves 1.5–4.3 % of the request:** 14.403–38.447 µs saved on requests of 0.649–1.417 ms. Every small
  request parses and validates the query, and that time stays.
- **Async gains less than sync on large:** FastAPI 9.527× against 11.751×, Litestar 10.784× against 14.415×,
  Django 8.331× against 10.281×. The async arm saves more time (for example 159.722 ms against 144.544 ms for
  FastAPI) but its fast arm is slower (18.732 ms against 13.445 ms). Not profiled.

### Graphene

Not compatible and not timed. Graphene 3.4.3 requires graphql-core < 3.3, and `FastExecutor` subclasses the
`IncrementalExecutor` of graphql-core 3.3 (`TESTED_GRAPHQL_CORE` is 3.3.1 and 3.3.2). graphql-core 3.2 has no
such class ([Graphene](../integrations/graphene.md)).

### The `mixed` column

`mixed` puts a custom resolver on `Person.name` and `Pet.name`. Each call stays in Python, so every row with
the native path gains less on `mixed` than on large: graphql-core 9.407× (large 17.275×), Ariadne 8.696×
(17.004×), Strawberry (b) 5.749× (16.963×). The time saved is similar (133.279–149.239 ms); what changes is the
fast arm, which grows by the cost of the resolver calls. django-graphex `mixed` equals its large figure
(1.675× against 1.667×) because the ORM and the view dominate both. The web frameworks were not timed on
`mixed`.

### How to read the rule

- **Gain is large** when the request is mostly execution of default or marked fields: the library calls and
  Ariadne or Strawberry (b) on large (about 94 % saved).
- **Gain is small** when something else dominates: parsing and validation on small queries (every framework,
  1.015–1.056×), the ORM and the view in django-graphex (1.03–1.67×).
- **No gain** when the native path is not taken: Strawberry (a), django-graphex 4.4.0, and django-graphex
  with middleware that is not scoped away (4.4.0, without PR #273).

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

## Linux x86-64 (GitHub-hosted runners)

Three manual runs of `.github/workflows/bench.yml` on `main` at `80b0238` (the 0.3.0 code, with Python 3.10+
support and the cp312-abi3 build: `MATURIN_PEP517_ARGS` selects `abi3-py312`, as shown in each run's log),
CPython 3.12.16, graphql-core 3.3.2, `bench.compare` with its default settings. Each run got a different shared
4-vCPU runner. Speed-ups marked * have an arm whose IQR is above 10 %:

| Run | CPU | large | small | small-fresh | large-fresh | mixed | mixed-marked | fallback |
|-----|-----|------:|------:|------------:|------------:|------:|-------------:|---------:|
| 46486341318 | AMD EPYC 9V45 | 11.98×* | 4.46× | 1.37× | 15.43× | 9.92× | 3.01×* | 1.66×* |
| 46486352790 | AMD EPYC 9V45 | 13.67× | 4.42× | 1.40× | 10.41×* | 2.46×* | 19.60×* | 1.37× |
| 46486363745 | AMD EPYC 7763 | 17.34× | 3.86× | 1.34× | 13.46× | 9.45×* | 17.67×* | 1.16×* |

Sources: `bench/results/v0.3/linux/run-*/compare.json` and `machine.txt` (plus `overhead-introspection.txt`
and `headroom-large.txt` from the same runs).

- **Same shape as on the M3 Max.** Large 12.0–17.3× (14.70× there), small 3.86–4.46× (4.03×), small-fresh
  1.34–1.40× (1.36×), large-fresh 10.4–15.4× (14.96×). The 0.1.1 Linux baseline had large 14.7–18.0× and
  small 4.3–4.6× on the same kind of runners
  ([v0.1 results](../v0.1/results.md#linux-x86-64-github-hosted-runners)).
- **`mixed` gains about 9.9× where it is readable** (run 46486341318, IQRs at most 2.7 %), against about
  1.5× in the 0.1.1 baseline: custom-resolver fields are no longer an all-or-nothing fallback (0.2.0) and
  are called from the native walk (0.3.0). The other runs' `mixed` and every `mixed-marked` reading are too
  noisy to quote.
- **The fallback is still hard to judge on these runners.** Run 46486352790 is the only clean reading
  (1.37×, IQRs at most 2.6 %); the others are bimodal, as in 0.1.1. The `introspection` target (5×) is a
  MISS, as on the M3 Max.
- **Shared runners.** Absolute medians differ by up to 2× between runners (`small` plain 54 µs on the EPYC
  9V45 runners, 109 µs on the EPYC 7763 one); only the speed-ups within one run compare. The small-query
  change of `80b0238` (the document's identity key built once per execution) cannot be resolved from these
  runs; it is measured on its own below.
- **The identity-key change (`80b0238`, PR #15), A/B on one runner.** Three runs of the benchmark workflow's
  `ab` job ([46709759450](https://github.com/eamigo86/graphql-core-speedups/actions/runs/46709759450),
  [46709777807](https://github.com/eamigo86/graphql-core-speedups/actions/runs/46709777807),
  [46709802511](https://github.com/eamigo86/graphql-core-speedups/actions/runs/46709802511); AMD EPYC 9V45,
  9V74 and 7763) built the accelerator at its parent `9030ea3` and at `84a3b60` (both the cp312-abi3 build) and
  timed them in one process each, interleaved on one runner, twice in reversed order. Every pair answered
  identically; control arms read 0.938–1.060×. With the change, `FastExecutor` ran 1.022–1.031× faster on
  `bench.compare`'s `small` (one document reused) and 1.000–1.018× on `small-fresh` (parsed on every call);
  end to end it is not measurable (Django + ORM small 0.985–1.007×, graphql-core small 0.995–1.025×). The
  large cases moved by 1.01–1.38× between runs, which is runner drift rather than this change. Sources:
  `bench/results/v0.3/linux/ab-small-reuse/run-*/`.

### Per framework

**With `FastExecutor`, a large in-memory response gains 9.71–34.21× depending on the framework and entry
point; the same request through the ORM gains 2.27–2.54× (Django + ORM) and 1.92–2.35× (django-graphex); Strawberry
as shipped gains nothing.** Small queries gain 0.96–1.08× in the web frameworks and 2.69–4.18× in the bare
library. The tables below are one batch, printed by `bench/frameworks_tables.py` from the recorded files.

Three manual runs of the `frameworks` job of `.github/workflows/bench.yml` on `main` at `6b61e3f` (clean tree;
accelerator 0.3.1 built as the cp312-abi3 wheel)
([46831608546](https://github.com/eamigo86/graphql-core-speedups/actions/runs/46831608546),
[46831619120](https://github.com/eamigo86/graphql-core-speedups/actions/runs/46831619120),
[46831629661](https://github.com/eamigo86/graphql-core-speedups/actions/runs/46831629661)). Each run timed every
framework one after the other on one shared 4-vCPU GitHub-hosted runner: an AMD EPYC 9V74 in the first two runs
and an AMD EPYC 7763 in the third. This batch is the source of every Linux per-framework figure on this page and
in the README. The setup:

- CPython 3.12.16 and graphql-core 3.3.2.
- Accelerator 0.3.1, built once as the cp312-abi3 wheel.
- `bench/frameworks_perf.py` at `6b61e3f` with a clean tree: repeat 21, 5,000 persons.
- Django 6.1.3, Ariadne 1.1.1, Litestar 2.25.0, FastAPI 0.165.0 and Strawberry 0.343.3 (the M3 Max table above
  ran Strawberry 0.341.3).
- django-graphex at `24f9081` (the code released as 4.6.1), installed from GitHub: its `main` after PRs #282 and
  #283, with package metadata still reading 4.6.0. It runs through the harness's model schema with
  `middleware=[]` and its page size raised to 5,000 ([note](#graphex-page-size)).
- A **Django + ORM control** (`django-orm`): the same Django views as the Django case, but the root is loaded
  from the database on every request, with the same models and the same 5,000 persons as django-graphex
  (one queryset with `select_related` for four relations and a `Prefetch` for the
  pets). Every Django case uses one shared-cache in-memory SQLite.

This batch supersedes the previous one (django-graphex 4.6.0 from PyPI, harness at `62220e9`), which is kept
in `bench/results/v0.3/linux/frameworks-031/`; see [the superseded batches](#earlier-batch-django-graphex-460-from-pypi).
**This batch is not an A/B of django-graphex PRs #282 and #283.** It ran on different runners from the previous
one, so the differences between the two batches mix the code with the machines. The effect of #282 alone was
measured separately on one runner: about 3 % on the request and about 6 % on the ORM.

#### How to read the tables

- **Without / With (ms)**: the median of interleaved timings, in one process, of plain graphql-core (without)
  and `FastExecutor` (with). Every case first checks that both give the same response.
- **Speed-up**: without / with. A `*` marks a range that includes a reading with an arm whose IQR is above 10 %.
- **Control**: the `FastExecutor` arm timed against itself. It is the noise floor and should read about 1.000×.
- **IQR % without / with**: the spread of the timings (interquartile range over the median) of each arm. Above
  10 % the arm is noisy and its speed-up is less reliable.
- **`execute_field` without → with**: how many times graphql-core's Python `execute_field` ran. `→ 1` means the
  native walk completed the whole response; an unchanged count means the native path was not taken.
- **Identical**: the responses with and without `FastExecutor` were byte-identical.
- **Each cell is the minimum–maximum over three runs on different shared 4-vCPU runners.** Absolute
  milliseconds differ between runners (the third run's CPU is slower), so only speed-ups within one run compare;
  the per-run table shows that.
- **"Data"**: Django + ORM and django-graphex load the root from the database on every request; every other
  row reads a Python object in memory.

#### Strawberry rows

- **(a) As shipped: no gain and no loss** (about 1.00×; `execute_field` 95,001 → 95,001). The native path is
  never taken. Strawberry's `is_awaitable` hook is unmarked and its basic-field resolvers are closures without a
  [marker](../usage/markers.md); either one keeps the operation in graphql-core
  ([Limitations](../usage/limitations.md)). The combined class falls back to graphql-core's own completion, so
  the two arms do the same work and differ by noise (the control column).
- **(b) Markers applied by the harness: a potential, not Strawberry's behaviour.** The harness marks the
  basic-field closures and `optimized_is_awaitable`, which Strawberry does not do. The row shows what Strawberry
  would get if it marked its plain reads. Nobody using Strawberry today gets it.

#### Large workload (5,000 persons)

| Framework | Variant (entry point) | Without (ms) | With FastExecutor (ms) | Speed-up | Control | IQR % without / with | `execute_field` without → with | Identical |
|---|---|--:|--:|--:|--:|--:|--:|:-:|
| graphql-core | `execute_sync` | 243.9–337.1 | 7.9–9.9 | 27.30–34.21× | 0.996–1.003× | 0.6–0.8 / 1.2–4.1 | 95,001 → 1 | yes |
|  | `execute` (async) | 272.1–374.3 | 14.8–20.0 | 16.15–18.77× | 1.000–1.011× | 0.7–1.4 / 1.0–4.0 | 95,001 → 1 | yes |
| Ariadne | `graphql_sync` | 248.0–350.7 | 9.0–11.6 | 27.35–30.24× | 0.998–1.009× | 0.9–1.1 / 0.8–4.6 | 95,001 → 1 | yes |
|  | `graphql` (async) | 272.6–391.9 | 16.7–23.2 | 15.86–16.88× | 0.996–0.998× | 0.7–0.8 / 1.7–4.0 | 95,001 → 1 | yes |
| Litestar | sync + `sync_to_thread` | 249.3–348.6 | 12.2–15.1 | 20.47–23.03× | 0.996–1.004× | 0.6–1.7 / 1.5–2.7 | 95,001 → 1 | yes |
|  | async | 276.3–381.7 | 19.6–26.2 | 13.80–14.58× | 0.980–1.001× | 0.8–1.3 / 0.6–4.6 | 95,001 → 1 | yes |
| FastAPI | `def` + `graphql_sync` | 261.0–356.0 | 17.3–22.4 | 11.80–16.86×* | 0.993–1.007× | 0.7–1.3 / 2.0–10.8 | 95,001 → 1 | yes |
|  | `async def` | 285.0–396.4 | 25.7–34.0 | 9.71–11.67× | 0.985–0.999× | 0.7–1.0 / 1.9–5.9 | 95,001 → 1 | yes |
| Django in memory | sync view | 258.6–356.9 | 19.4–24.1 | 13.28–14.82×* | 1.002–1.006× | 0.6–1.5 / 0.9–17.0 | 95,001 → 1 | yes |
|  | async view | 282.7–400.8 | 27.2–36.2 | 10.29–11.08× | 0.997–1.015× | 0.8–1.0 / 1.0–7.9 | 95,001 → 1 | yes |
| Django + ORM (control) | sync view | 420.7–559.5 | 175.1–224.3 | 2.36–2.49× | 0.992–1.005× | 1.2–2.1 / 4.4–5.1 | 95,001 → 1 | yes |
|  | async view | 443.7–600.0 | 183.9–236.1 | 2.27–2.54× | 0.988–1.007× | 2.3–4.9 / 3.3–7.6 | 95,001 → 1 | yes |
| Strawberry (a) as shipped | `execute_sync` | 259.7–375.7 | 259.7–381.5 | 0.98–1.00× | 0.996–1.001× | 0.7–1.1 / 0.7–1.0 | 95,001 → 95,001 | yes |
|  | `execute` (async) | 260.6–376.3 | 260.7–384.5 | 0.98–1.00× | 1.002–1.003× | 1.1–1.2 / 0.7–0.8 | 95,001 → 95,001 | yes |
| Strawberry (b) markers applied by the harness | `execute_sync` | 261.2–369.2 | 15.9–21.9 | 14.49–16.86× | 1.000–1.011× | 0.6–0.8 / 0.8–6.1 | 95,001 → 1 | yes |
|  | `execute` (async) | 262.4–374.8 | 16.7–24.1 | 14.66–15.69×* | 0.999–1.055× | 0.8–1.3 / 6.8–12.3 | 95,001 → 1 | yes |
| django-graphex | `GraphQLView` | 493.4–670.3 | 241.7–285.8 | 1.92–2.35×* | 0.985–0.999× | 2.5–4.7 / 5.3–12.7 | 100,002 → 1 | yes |

#### Small workload (one person, 17 fields)

Sync / async in one cell. Parsing and validation stay in Python, so the web frameworks gain little.

| Framework | Variant | Without (ms) | With (ms) | Speed-up | `execute_field` |
|---|---|--:|--:|--:|--:|
| graphql-core | `execute_sync` / `execute` (async) | 0.070–0.108 / 0.084–0.139 | 0.017–0.027 / 0.027–0.052 | 3.96–4.18× / 2.69–3.15× | 17 → 1 |
| Ariadne | `graphql_sync` / `graphql` (async) | 0.951–1.354 / 0.992–1.397 | 0.897–1.278 / 0.938–1.315 | 1.06× / 1.05–1.06× | 17 → 1 |
| Litestar | sync + `sync_to_thread` / async | 1.775–2.350 / 1.696–2.264 | 1.735–2.300 / 1.644–2.207 | 1.02× / 1.03× | 17 → 1 |
| FastAPI | `def` + `graphql_sync` / `async def` | 2.326–3.415 / 2.097–3.082 | 2.271–3.198 / 2.022–2.996 | 1.02–1.07× / 0.96–1.08×* | 17 → 1 |
| Django in memory | sync view / async view | 1.148–1.558 / 1.454–1.984 | 1.095–1.488 / 1.397–1.927 | 1.05× / 1.03–1.04× | 17 → 1 |
| Django + ORM (control) | sync view / async view | 1.806–2.374 / 2.125–2.910 | 1.747–2.299 / 2.060–2.837 | 1.03× / 1.03× | 17 → 1 |
| Strawberry (a) as shipped | `execute_sync` / `execute` (async) | 1.012–1.435 / 1.045–1.447 | 1.017–1.426 / 1.051–1.456 | 0.99–1.01× / 0.99× | 17 → 17 |
| Strawberry (b) markers applied by the harness | `execute_sync` / `execute` (async) | 1.017–1.430 / 1.053–1.459 | 0.966–1.356 / 1.008–1.394 | 1.04–1.05× / 1.04–1.05× | 17 → 1 |
| django-graphex | `GraphQLView` | 2.133–2.775 | 2.037–2.630 | 1.05× | 21 → 1 |

#### Mixed workload (large with a custom resolver on `name`)

A custom resolver on `Person.name` and `Pet.name` is called from Python on every object. Only the frameworks
that measure it are listed.

| Framework | Variant | Without (ms) | With (ms) | Speed-up | `execute_field` |
|---|---|--:|--:|--:|--:|
| graphql-core | `execute_sync` / `execute` (async) | 242.5–336.8 / 270.0–369.0 | 20.3–26.4 / 27.8–37.4 | 11.84–12.77× / 9.53–9.94× | 95,001 → 1 |
| Ariadne | `graphql_sync` / `graphql` (async) | 246.6–349.6 / 271.3–392.1 | 23.9–33.3 / 31.5–44.3 | 9.60–10.51× / 7.95–8.86× | 95,001 → 1 |
| Strawberry (a) as shipped | `execute_sync` / `execute` (async) | 284.7–419.7 / 279.6–413.9 | 280.2–421.7 / 283.6–432.7 | 1.00–1.02× / 0.96–0.99× | 95,001 → 95,001 |
| Strawberry (b) markers applied by the harness | `execute_sync` / `execute` (async) | 283.8–422.4 / 281.3–417.0 | 53.4–75.9 / 52.6–72.9 | 5.28–5.57× / 5.29–5.72× | 95,001 → 1 |
| django-graphex | `GraphQLView` | 502.1–676.0 | 247.6–290.4 | 1.99–2.33×* | 100,002 → 1 |

#### Per run, large

Medians in ms, without → with `FastExecutor`, per run (the first two on an AMD EPYC 9V74, the third on an AMD
EPYC 7763):

| Run | CPU | django-graphex without → with (speed-up, with-arm IQR) | Django + ORM (sync view) | Django in memory (sync view) | graphql-core `execute_sync` |
|---|---|--:|--:|--:|--:|
| 46831608546 | AMD EPYC 9V74 | 493.4 → 241.7 (2.04×, IQR 9.7 %) | 420.7 → 178.0 (2.36×) | 258.9 → 19.4 (13.37×) | 246.2 → 9.0 (27.30×) |
| 46831619120 | AMD EPYC 9V74 | 526.1 → 273.5 (1.92×, IQR 12.7 %) | 424.5 → 175.1 (2.42×) | 258.6 → 19.5 (13.28×) | 243.9 → 7.9 (30.73×) |
| 46831629661 | AMD EPYC 7763 | 670.3 → 285.8 (2.35×, IQR 5.3 %) | 559.5 → 224.3 (2.49×) | 356.9 → 24.1 (14.82×) | 337.1 → 9.9 (34.21×) |

<a id="graphex-page-size"></a>
**django-graphex page size.** The harness raises django-graphex's `DEFAULT_PAGE_SIZE` from 100 to 5,000 so
that the list returns all 5,000 persons, the same load as the other frameworks. A deployment with the default
returns 100 rows per page. At the default, an earlier batch (see
[Earlier batch, default page size](#earlier-batch-default-page-size)) read 1.564–1.660× on large. To let the
default resolver read the pets as a list, the harness's Pet relation is named `pet_set`, so the django-graphex
query reads `petSet { results { name type } }` instead of `pets { ... }` (the same work, only the field name).

Sources: `bench/results/v0.3/linux/frameworks-graphex-24f9081/run-*/` (one `.txt` and one `.json` per framework,
plus `graphex-profile.{txt,json}` and `machine.txt`), and `bench/results/v0.3/linux/run-*/` for the
`bench.compare` files of the same three runs. Reprint every table with:

```bash
uv run python -m bench.frameworks_tables bench/results/v0.3/linux/frameworks-graphex-24f9081
```

#### Why the ORM rows gain 2–2.5× and not 10–34×

`FastExecutor` only speeds up execution: walking the result and completing fields. Loading 5,000 persons with
their relations through Django's ORM (SQL, model instantiation, prefetch) costs the same with and without it.
That fixed cost stays in the denominator (Amdahl's law): Django + ORM's large request (sync view) goes from
420.7–559.5 ms to 175.1–224.3 ms instead of to the 19.4–24.1 ms of the same view with in-memory data.

- ORM load of 5,000 persons (Django + ORM minus Django in memory, sync view): 161.7–202.6 ms without, 155.7–200.2 ms with.

django-graphex is bounded the same way: with `FastExecutor` the `orm` phase is 63.7–66.2 % of its request
([profile](#where-django-graphexs-request-goes)). As arithmetic on measured figures, even with zero execute time
the speed-up could not exceed the without total divided by what remains (`orm`, `json` and `other` with
`FastExecutor`): 2.82–3.35×, against 1.92–2.35× measured.

#### Verdicts

- **Same verdicts as on the M3 Max.** Large responses gain 9.71–34.21× in graphql-core, Ariadne, FastAPI,
  Litestar and Django with in-memory data, and small queries in the web frameworks 0.96–1.08×, because parsing
  and validation stay in Python.
- **django-graphex reaches the native path** with `middleware=[]`: `execute_field` drops from 100,002 to 1 on
  large. It gains 1.92–2.35× large, 1.05× small and 1.99–2.33× mixed.
- **Graphene** is not compatible with graphql-core 3.3 and is not timed.

### Where django-graphex's request goes

The per-run medians are in the [table above](#per-run-large). From the sync views, per run:

- django-graphex layer (django-graphex minus Django + ORM, sync view): 72.7–110.7 ms without, 61.5–98.3 ms with.
- `FastExecutor` saves 251.6–384.4 ms of django-graphex's request and 242.6–335.3 ms of Django + ORM's (sync view).

The control posts through Django's test `Client` and django-graphex through `RequestFactory`, so the layer is
indicative, not exact. `execute_field` goes 100,002 → 1 for django-graphex and 95,001 → 1 for the Django cases.

**Profile of one django-graphex large request** (`bench/graphex_profile.py`, 5,000 persons, repeat 11 after one
warm-up, same three runs). Ranges over the three runs; the percentage is the share of the instrumented total.

| Phase | Without FastExecutor (ms) | Without (%) | With FastExecutor (ms) | With (%) |
|---|--:|--:|--:|--:|
| `orm` | 150.4–186.0 | 27.6–32.1 | 148.0–182.9 | 63.7–66.2 |
| `parse+validate` | 0 calls |  | 0 calls |  |
| `execute` | 321.9–470.9 | 65.6–69.9 | 60.7–81.8 | 25.4–28.5 |
| `json` | 12.2–15.0 | 2.2–2.6 | 10.9–14.1 | 4.7–5.0 |
| `other` | 2.6–4.5 | 0.5–0.8 | 2.6–3.8 | 1.1–1.6 |
| **total, timers off** | 486.3–671.5 | | 223.5–285.2 | |

- **Method.** One django-graphex `large` request is split into phases that exclude each other, using
  `perf_counter_ns` stack timers: `orm` is the QuerySet evaluation (`_fetch_all`, `count`, `exists`: SQL, model
  instantiation, prefetch); `parse` and `validate` are graphql-core's; `execute` is graphql-core or the
  accelerator, including django-graphex's resolvers, minus the ORM work they trigger; `json` is `json.dumps` in
  the view; `other` is the remainder. `parse` and `validate` read 0 calls because django-graphex caches the
  parsed and validated document.
- **Resolvers are not timed separately.** Wrapping django-graphex's unmarked resolvers changed its own work (the
  `orm` phase went from 4 queryset evaluations per request to 10,004, about +70 ms in both arms), so the
  django-graphex layer is read from the `django-orm` control instead.
- **Timer inflation** (instrumented over uninstrumented median, interleaved) is 0.991–1.035×, and the
  `execute_field` counts are unchanged by the timers.
- **`orm` is 4 queryset evaluations per request.** Locally (not on Linux), Django's query capture showed 2 SQL
  statements: the people with their four relations joined, and the pets through a window query.

Reading (inference, not measured directly): with `FastExecutor`, about two thirds of django-graphex's request is
the ORM (148.0–182.9 ms), comparable to the control's 155.7–200.2 ms ORM load. What remains of `execute`
(60.7–81.8 ms) is more than the 19.4–24.1 ms of the in-memory Django request, so part of it is probably
django-graphex's still unmarked list resolvers (`petSet` and its `results`) rather than the native walk. The next
levers are therefore those resolvers, then the ORM's model instantiation; a faster JSON encoder or JSON-bytes
output would save at most the 10.9–14.1 ms of `json`.

### Earlier batch: django-graphex 4.6.0 from PyPI

Superseded, kept. Runs 46721406451, 46721425510 and 46721445289 of the same job on `main` at `62220e9` (tag
`v0.3.1`) with input `graphex_spec=django-graphex==4.6.0` (an AMD EPYC 7763 in the first two runs, an AMD EPYC
9V74 in the third), recorded in `bench/results/v0.3/linux/frameworks-031/`. It read graphql-core `execute_sync`
30.35–33.20× large, Django + ORM (sync view) 2.43–2.57× and django-graphex 4.6.0 2.14–2.33× (the ORM load
154.9–205.6 ms without and 151.1–197.9 ms with `FastExecutor`). These readings are history: the tables above
are the figures of this page. Reprint that batch with the same script and its directory.

### Earlier batch, default page size

An earlier batch (runs 46541179745, 46541190745 and 46541201571, harness commit `3d149b1`, recorded in
`bench/results/v0.3/linux/frameworks/`) timed django-graphex at its default page size: the large query returned
100 of the 5,000 persons (`execute_field` 2,002 → 1), and django-graphex read 1.564–1.660× large, 1.034–1.041×
small and 1.564–1.638× mixed. It is a different batch, with different machines, and its other rows are not
used here; the table above comes from one batch only. The 34adb72 batch (accelerator 0.3.0 code with
django-graphex 4.5.0) is superseded by the batches above and kept in `bench/results/v0.3/linux/frameworks-orm/`.

## How it was measured

- **Harness:** `bench/frameworks_perf.py`. Per workload it first checks that the results with and without
  `FastExecutor` are identical (formatted data and errors, or the decoded HTTP bodies), and exits non-zero
  otherwise. It then times both interleaved in one process, with the case data frozen by `gc.freeze()`,
  `--repeat 21`, and a **control arm** (the `FastExecutor` call against itself), which should read 1.000×; the
  recorded controls are 0.967–1.056× in the Linux batch (129 readings, all with identical responses).
- **One process per framework**, each in its own `uv` environment. Async variants share one event loop for the
  whole process. Web frameworks go through their test clients; django-graphex through the real `GraphQLView`
  with `RequestFactory`, `middleware=[]` and in-memory SQLite. `large` is 5,000 persons, `small` one person
  (17 fields), `mixed` has a custom resolver on `Person.name` and `Pet.name`.
- **Machine and versions:** Apple M3 Max (16 cpus), Darwin 27.2.0, CPython 3.12.11 (the playground:
  CPython 3.14.0, Django 6.0.8), graphql-core 3.3.2, graphql-core-speedups 0.3.0 (commit `a08549b`, working
  tree, native extension loaded; the playground: `01bd727`, the same library code, with django-graphex `e458452`), ariadne 1.1.1, strawberry-graphql 0.341.3, django-graphex 4.4.0, Django 6.1.3,
  FastAPI 0.165.0 (Starlette 1.10.0, httpx 0.29.0, pydantic 2.14.4), Litestar 2.25.0. Run on 2026-11-30, 10:04–10:25 UTC.
- **Files:** `bench/results/v0.3/compare-3.3.2.{json,txt}`, `bench/results/v0.3/frameworks-perf/*.{json,txt}`
  `django-graphex-playground.txt` and `django-graphex-middleware-scoping.txt` (below).
- **Middleware-scoping run:** django-graphex's own `benchmarks/results/middleware-cost/playground.txt` at its
  commit `196f7d0`, copied verbatim. django-graphex git `5d272f3` (PR #273), Python 3.14.0, Django 6.0.8,
  graphql-core 3.3.2, graphql-core-speedups 0.3.0, GC enabled, 1 warm-up + 21 interleaved rounds, medians. It
  was recorded by django-graphex's benchmark, not by `bench/frameworks_perf.py`, and is not rerun here.
- **Linux per-framework runs:** the `frameworks` job of `.github/workflows/bench.yml`, dispatched by hand three
  times on `main` at `6b61e3f` (clean tree) with input `graphex_spec` set to django-graphex at commit
  `24f9081e91f5c4c9fa91dd585f41f468763d90d9`, installed from GitHub (runs 46831608546, 46831619120, 46831629661;
  the superseded batch of 4.6.0 from PyPI is described [above](#earlier-batch-django-graphex-460-from-pypi)). It builds the wheel once (`uv build --wheel` with `MATURIN_PEP517_ARGS` selecting
  `abi3-py312`) and runs each framework as `uv run --no-project --python 3.12 --with dist/*.whl [--with
  <framework>] python -I bench/frameworks_perf.py --only <name> --out-dir bench-out`, including `--only
  django-orm`. It then runs the django-graphex profile:
  `uv run --no-project -q --python 3.12 --with dist/*.whl --with "$GRAPHEX_SPEC" python -I bench/graphex_profile.py --out-dir bench-out`.
  The artifacts were downloaded unchanged into `bench/results/v0.3/linux/frameworks-graphex-24f9081/run-<id>/` (and the `bench-linux` artifacts of the same runs into `bench/results/v0.3/linux/run-<id>/`). The harness
  configures django-graphex with `DJANGO_GRAPHEX={"DEFAULT_PAGE_SIZE": <number of persons>}` (5,000).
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
BENCH_SPEEDUPS_SOURCE="feat/native-resolvers 01bd727 (working tree)" BENCH_SPEEDUPS_LABEL=native-resolvers \
    uv run --frozen --with $SPEEDUPS python benchmarks/fastexecutor_playground.py \
    > $SPEEDUPS/bench/results/v0.3/frameworks-perf/django-graphex-playground.txt 2>&1
git -C /Users/eamigo/Documents/Work/django-graphex worktree remove --force \
    /Users/eamigo/Documents/Work/django-graphex-worktrees/perf
```

## Limits

- **One machine for the M3 Max framework table.** The library cases and the per-framework table are also
  measured on Linux x86-64 (GitHub-hosted runners, see [above](#linux-x86-64-github-hosted-runners)). Other CPython versions are not measured, except the playground on 3.14.0, and Python 3.10 and 3.11
  are tested but not benchmarked.
- **Machine load.** The laptop was not idle: the load average was 5.52 / 5.11 / 4.88 at the start and
  4.67 / 4.16 / 4.28 at the end, from unrelated system processes. The interleaving and the control arm
  absorb most of it, but absolute medians are not reproducible to the last digit; IQRs are recorded in the files.
- **Strawberry (b) is a simulation.** The harness sets the markers on 72 basic-field closures and on
  `optimized_is_awaitable`; Strawberry does not, and nothing is promised from its maintainers.
- **The PR #271 and PR #273 figures were not measured on a released package.** The markers (PR #271, branch
  `feat/speedups-markers`, commit `f70e895`) and the middleware scoping (PR #273) shipped in 4.5.0, but every
  marker and scoping figure comes from the PR branches; the 4.4.0 rows are 4.4.0 from PyPI. The Linux
  django-graphex row is the code released as 4.6.1 (commit `24f9081`), installed from GitHub, not from PyPI.
- **django-graphex PR #273 figures are from one playground** on one machine, GC
  enabled, not the harness.
- **Graphene** is not compatible and was not timed.
- **The playground ran on `01bd727`,** which has the same library code as `a08549b` plus documentation, with
  django-graphex at `e458452` (its benchmark's diagnosis made tolerant of speedups internals).
- The playground uses 11 recorded rounds with the garbage collector enabled, not the 21 rounds and
  `gc.freeze()` of the harness.
