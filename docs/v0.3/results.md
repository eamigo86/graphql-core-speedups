# 0.3.0 — Results: real gain per framework

These figures are for 0.3.0. The Linux per-framework tables below come from one batch of 0.3.1 with django-graphex 4.6.0 ([per framework](#per-framework)). The 0.1.0 figures are in [v0.1 results](../v0.1/results.md).

**Every framework was timed with and without `FastExecutor`: large responses gain 8–17× on the M3 Max
(9.55–33.20× on Linux with in-memory data, [per framework](#per-framework)) where the native path applies, small web queries gain
1.015–1.056×, Strawberry and django-graphex 4.4.0 gained nothing as shipped, and even with markers django-graphex
gains only 1.03–1.67× on the M3 Max at its default page size (2.14–2.33× on large on Linux with django-graphex 4.6.0 and the page size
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
  **With the page size raised to 5,000 (Linux batch, django-graphex 4.6.0)** the view returns all 5,000 persons, `execute_field`
  goes 100,002 → 1, and django-graphex gains 2.14–2.33× on large; `FastExecutor` saves 262.5–402.9 ms of the
  request, and the ORM and django-graphex's own layer are the rest. With `FastExecutor`, about two thirds of the
  request is the ORM, and django-graphex's own layer is 58.3–88.2 ms over a Django + ORM control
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

Three manual runs of the `frameworks` job of `.github/workflows/bench.yml` on `main` at `62220e9` (tag `v0.3.1`),
clean tree, with input `graphex_spec=django-graphex==4.6.0`
([46721406451](https://github.com/eamigo86/graphql-core-speedups/actions/runs/46721406451),
[46721425510](https://github.com/eamigo86/graphql-core-speedups/actions/runs/46721425510),
[46721445289](https://github.com/eamigo86/graphql-core-speedups/actions/runs/46721445289)). Each run timed every
framework one after the other on one shared 4-vCPU GitHub-hosted runner: an AMD EPYC 7763 in the first two runs
and an AMD EPYC 9V74 in the third. This batch is the source of every Linux per-framework figure on this page and
in the README. The setup:

- CPython 3.12.16 and graphql-core 3.3.2.
- The 0.3.1 code built once as the cp312-abi3 wheel.
- `bench/frameworks_perf.py` at `62220e9` with a clean tree: repeat 21, 5,000 persons.
- The same framework versions as the M3 Max table above.
- django-graphex is **4.6.0 from PyPI**, through the harness's model schema with `middleware=[]` and its page
  size raised to 5,000 ([note](#graphex-page-size)).
- A **Django + ORM control** (`django-orm`): the same Django views as the Django case, but the root is loaded
  from the database on every request, with the same models and the same 5,000 persons as django-graphex
  (one queryset with `select_related` for four relations and a `Prefetch` for the
  pets). Every Django case uses one shared-cache in-memory SQLite.

This batch supersedes the previous one (accelerator 0.3.0 code with django-graphex 4.5.0, harness commit
`34adb72`, recorded in `bench/results/v0.3/linux/frameworks-orm/`); that batch and the batches before it are kept
in `bench/results/v0.3/linux/` but no figure from them is used in the tables here. Two changes explain the
difference: accelerator 0.3.1 (PR #21: the Mapping check is remembered for every object type) raises the in-memory
large and mixed gains, and django-graphex 4.6.0 (PR #278: forward relations are marked) roughly halves its
`execute` phase. The one-runner A/B of both PRs is in
[PR #22](https://github.com/eamigo86/graphql-core-speedups/pull/22)
(`bench/results/v0.3/linux/ab-mapping-relations/`); it is not re-derived here.

Each cell is the range over the three runs. A range marked * includes a reading with an arm whose IQR is above
10 %. Every pair answered identically before timing, and every control arm read 0.977–1.042×.

| Framework | Data | Entry point | Large | Small | Mixed | Native |
|-----------|------|-------------|------:|------:|------:|:------:|
| **graphql-core** | in memory, no ORM | `execute_sync` | 30.35–33.20× | 3.89–4.11× | 11.75–11.97× | yes |
| | | `execute` (async) | 17.55–18.40× | 2.64–3.10× | 9.43–9.58× | yes |
| **Ariadne** | in memory, no ORM | `graphql_sync` | 24.86–29.04× | 1.058–1.063× | 10.41–10.95× | yes |
| | | `graphql` (async) | 15.64–16.14× | 1.055–1.068× | 8.48–8.91× | yes |
| **Strawberry**, (a) as shipped | in memory, no ORM | `execute_sync` | 0.994–1.005× | 0.998–1.007× | 0.998–1.003× | no |
| | | `execute` (async) | 0.993–0.994× | 0.993–1.002× | 0.992–1.000× | no |
| Strawberry, (b) markers applied by the harness: **potential, not Strawberry's current behaviour** | in memory, no ORM | `execute_sync` | 15.13–17.73× | 1.036–1.053× | 5.46–5.94× | yes |
| | | `execute` (async) | 14.48–17.57× | 1.043–1.048× | 5.43–5.91× | yes |
| **FastAPI** | in memory, no ORM | `def` + `graphql_sync` | 14.29–16.49×* | 1.012–1.024× | not measured | yes |
| | | `async def` + `graphql` | 10.58–12.19× | 0.985–1.055×* | not measured | yes |
| **Litestar** | in memory, no ORM | sync + `sync_to_thread` | 20.62–22.78× | 1.020–1.023× | not measured | yes |
| | | async + `graphql` | 14.02–14.31× | 1.027–1.037× | not measured | yes |
| **Django** | in memory, no ORM | sync view + `graphql_sync` | 12.91–13.67× | 1.044–1.046× | not measured | yes |
| | | async view + `graphql` | 9.55–10.76× | 1.030–1.045× | not measured | yes |
| **Django + ORM** (control) | ORM + in-memory SQLite | sync view + `graphql_sync` | 2.43–2.57× | 1.029–1.033× | not measured | yes |
| | | async view + `graphql` | 2.45–2.61× | 1.026–1.047× | not measured | yes |
| **django-graphex** 4.6.0 (PyPI), `middleware=[]`, page size raised to 5,000 ([note](#graphex-page-size)) | ORM + in-memory SQLite | `GraphQLView` | 2.14–2.33× | 1.039–1.046× | 2.12–2.32× | yes |

"Data" is where the root comes from: "in memory, no ORM" is a Python object; "ORM + in-memory SQLite" is
loaded from the database on every request.

<a id="graphex-page-size"></a>
**django-graphex page size.** The harness raises django-graphex's `DEFAULT_PAGE_SIZE` from 100 to 5,000 so
that the list returns all 5,000 persons, the same load as the other frameworks. A deployment with the default
returns 100 rows per page. At the default, an earlier batch (see
[Earlier batch, default page size](#earlier-batch-default-page-size)) read 1.564–1.660× on large. To let the
default resolver read the pets as a list, the harness's Pet relation is named `pet_set`, so the django-graphex
query reads `petSet { results { name type } }` instead of `pets { ... }` (the same work, only the field name).

Sources: `bench/results/v0.3/linux/frameworks-031/run-*/` (one `.txt` and one `.json` per framework, plus
`graphex-profile.{txt,json}` and `machine.txt`).

- **Same verdicts as on the M3 Max.** Large responses gain 9.55–33.20× in graphql-core, Ariadne, FastAPI,
  Litestar and Django with in-memory data. Small queries in Ariadne and the web frameworks gain 0.985–1.068×
  (FastAPI, 0.985–1.055×, is the lowest and noisiest), because parsing and validation stay in Python.
- **Strawberry as shipped is within noise**: 0.992–1.007× across large, small and mixed, because it does not
  reach the native path (`native` is no).
- **django-graphex 4.6.0 reaches the native path from PyPI**: `execute_field` drops from 100,002 to 1 on large.
  It gains 2.14–2.33× large and 1.039–1.046× small. The large median falls from 715.1, 705.7 and 492.1 ms to
  314.1, 302.8 and 229.6 ms.
- **Django + ORM gains 2.43–2.61× on large, django-graphex 2.14–2.33×: both are bounded by the ORM.** The same
  Django views gain 9.55–13.67× when the data is in memory (large medians in the next section).
- **Graphene** is not compatible with graphql-core 3.3 and is not timed.

### Where django-graphex's request goes

**Django + ORM against Django in memory.** Large medians per run (AMD EPYC 7763, AMD EPYC 7763, AMD EPYC 9V74),
without `FastExecutor` → with it, in ms:

| Case | Run 1 | Run 2 | Run 3 |
|------|------:|------:|------:|
| django-graphex | 715.1 → 314.1 | 705.7 → 302.8 | 492.1 → 229.6 |
| Django + ORM, sync view | 577.2 → 225.9 | 568.0 → 221.2 | 415.4 → 171.2 |
| Django + ORM, async view | 624.8 → 241.5 | 602.4 → 231.0 | 442.1 → 180.6 |
| Django in memory, sync view | 371.5 → 28.0 | 373.1 → 27.3 | 260.5 → 20.2 |
| Django in memory, async view | 410.6 → 39.6 | 410.0 → 38.1 | 290.4 → 30.4 |

`execute_field` goes 100,002 → 1 for django-graphex and 95,001 → 1 for the Django cases. From the sync views, per
run:

- **The ORM load of 5,000 persons** (Django + ORM minus Django in memory) is 154.9–205.6 ms without
  `FastExecutor` and 151.1–197.9 ms with it: the same with and without, because `FastExecutor` does not touch it.
  That is why Django's sync view gains 12.91–13.67× with in-memory data but 2.43–2.57× with the ORM.
- **django-graphex's own layer** (django-graphex minus Django + ORM) is 76.7–137.9 ms without `FastExecutor` and
  58.3–88.2 ms with it: roughly its view, resolvers and pagination over the same data and ORM work. The control
  posts through Django's test `Client` and django-graphex through `RequestFactory`, so the difference is
  indicative, not exact.
- **`FastExecutor` saves 262.5–402.9 ms** of django-graphex's request and 244.1–351.3 ms of the control's.

**Profile of one django-graphex large request** (`bench/graphex_profile.py`, 5,000 persons, repeat 11 after one
warm-up, same three runs). Ranges over the three runs; the percentage is the share of the instrumented total.

| Phase | Without FastExecutor, ms | Without, % | With FastExecutor, ms | With, % |
|-------|-------------------------:|-----------:|----------------------:|--------:|
| `orm` | 154.3–213.6 | 29.4–31.7 | 153.2–217.9 | 64.7–67.4 |
| `execute` | 321.7–496.9 | 66.1–68.3 | 64.4–94.5 | 28.3–28.9 |
| `json` | 11.3–15.8 | 2.1–2.3 | 10.3–15.5 | 4.5–4.7 |
| `other` | 2.0–5.7 | 0.4–0.8 | 2.3–5.9 | 1.0–1.8 |
| `parse`, `validate` | 0 calls | | 0 calls | |
| **instrumented total** | 486.7–727.1 | 100 | 227.4–331.9 | 100 |

- **Method.** One django-graphex `large` request is split into phases that exclude each other, using
  `perf_counter_ns` stack timers: `orm` is the QuerySet evaluation (`_fetch_all`, `count`, `exists`: SQL, model
  instantiation, prefetch); `parse` and `validate` are graphql-core's; `execute` is graphql-core or the
  accelerator, including django-graphex's resolvers, minus the ORM work they trigger; `json` is `json.dumps` in
  the view; `other` is the remainder. `parse` and `validate` read 0 calls because django-graphex caches the
  parsed and validated document.
- **Resolvers are not timed separately.** Wrapping django-graphex's unmarked resolvers changed its own work (the
  `orm` phase went from 4 queryset evaluations per request to 10,004, about +70 ms in both arms), so the
  django-graphex layer is read from the `django-orm` control instead.
- **Timer inflation** (instrumented over uninstrumented median, interleaved) is 0.995–1.015×, and the
  `execute_field` counts are unchanged by the timers.
- **`orm` is 4 queryset evaluations per request.** Locally (not on Linux), Django's query capture showed 2 SQL
  statements: the people with their four relations joined, and the pets through a window query.

Reading (inference, not measured directly): with `FastExecutor`, about two thirds of django-graphex's request is
the ORM (153.2–217.9 ms), comparable to the control's 151.1–197.9 ms ORM load. django-graphex 4.6.0 marks forward
relations, which roughly halves its `execute` phase (96.2–165.7 → 54.3–83.5 ms in PR #22's one-runner A/B);
what remains here is 64.4–94.5 ms. The in-memory Django request with
`FastExecutor` is 20.2–28.0 ms in total, so most of that `execute` time is probably django-graphex's still unmarked
list resolvers (`petSet` and its `results`) and the native walk itself, rather than the forward relations.
`json.dumps` is 4.5–4.7 %. The next levers are therefore django-graphex's list resolvers (marking them or making
them native-readable), then the ORM's model instantiation; a faster JSON encoder or JSON-bytes output would save at
most the 10.3–15.5 ms of `json`.

### Earlier batch, default page size

An earlier batch (runs 46541179745, 46541190745 and 46541201571, harness commit `3d149b1`, recorded in
`bench/results/v0.3/linux/frameworks/`) timed django-graphex at its default page size: the large query returned
100 of the 5,000 persons (`execute_field` 2,002 → 1), and django-graphex read 1.564–1.660× large, 1.034–1.041×
small and 1.564–1.638× mixed. It is a different batch, with different machines, and its other rows are not
used here; the table above comes from one batch only. The 34adb72 batch (accelerator 0.3.0 code with
django-graphex 4.5.0) is superseded by the batch above and kept in `bench/results/v0.3/linux/frameworks-orm/`.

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
  tree, native extension loaded; the playground: `01bd727`, the same library code, with django-graphex `e458452`), ariadne 1.1.1, strawberry-graphql 0.341.3, django-graphex 4.4.0, Django 6.1.3,
  FastAPI 0.165.0 (Starlette 1.10.0, httpx 0.29.0, pydantic 2.14.4), Litestar 2.25.0. Run on 2026-11-30, 10:04–10:25 UTC.
- **Files:** `bench/results/v0.3/compare-3.3.2.{json,txt}`, `bench/results/v0.3/frameworks-perf/*.{json,txt}`
  `django-graphex-playground.txt` and `django-graphex-middleware-scoping.txt` (below).
- **Middleware-scoping run:** django-graphex's own `benchmarks/results/middleware-cost/playground.txt` at its
  commit `196f7d0`, copied verbatim. django-graphex git `5d272f3` (PR #273), Python 3.14.0, Django 6.0.8,
  graphql-core 3.3.2, graphql-core-speedups 0.3.0, GC enabled, 1 warm-up + 21 interleaved rounds, medians. It
  was recorded by django-graphex's benchmark, not by `bench/frameworks_perf.py`, and is not rerun here.
- **Linux per-framework runs:** the `frameworks` job of `.github/workflows/bench.yml`, dispatched by hand three
  times on `main` at `62220e9` (tag `v0.3.1`, clean tree) with input `graphex_spec=django-graphex==4.6.0` (runs
  46721406451, 46721425510, 46721445289). It builds the wheel once (`uv build --wheel` with `MATURIN_PEP517_ARGS` selecting
  `abi3-py312`) and runs each framework as `uv run --no-project --python 3.12 --with dist/*.whl [--with
  <framework>] python -I bench/frameworks_perf.py --only <name> --out-dir bench-out`, including `--only
  django-orm`. It then runs the django-graphex profile:
  `uv run --no-project -q --python 3.12 --with dist/*.whl --with "$GRAPHEX_SPEC" python -I bench/graphex_profile.py --out-dir bench-out`.
  The artifacts were downloaded unchanged into `bench/results/v0.3/linux/frameworks-031/run-<id>/`. The harness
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
  marker and scoping figure comes from the PR branches; the 4.4.0 rows are 4.4.0 from PyPI. Only the Linux
  django-graphex row is a released package (4.6.0 from PyPI).
- **django-graphex PR #273 figures are from one playground** on one machine, GC
  enabled, not the harness.
- **Graphene** is not compatible and was not timed.
- **The playground ran on `01bd727`,** which has the same library code as `a08549b` plus documentation, with
  django-graphex at `e458452` (its benchmark's diagnosis made tolerant of speedups internals).
- The playground uses 11 recorded rounds with the garbage collector enabled, not the 21 rounds and
  `gc.freeze()` of the harness.
