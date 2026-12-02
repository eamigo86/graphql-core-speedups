# Changelog

## Unreleased

- **A/B job builds older refs and runs `bench.compare`:** the benchmark workflow's `ab` job now times
  `bench.compare` cases for each accelerator build (`ab_compare_cases`), skips the repeated django-graphex arms
  when both specs are equal, and builds refs that predate the `abi3-py312` feature with their own default. Its
  first use measures PR #15's identity-key change on one runner: 1.022–1.031× faster on `small` (one document
  reused), 1.000–1.018× on `small-fresh`, not measurable end to end (see the 0.3 results).
- **Per-framework tables re-measured:** every per-framework table now comes from one Linux batch of 0.3.1 with
  django-graphex at `24f9081` (the code released as 4.6.1; graphql-core large `execute_sync` 27.30–34.21×;
  django-graphex 1.92–2.35×), printed by the new `bench/frameworks_tables.py` from the recorded files. The page
  explains each column, Strawberry (a) and (b), and why the ORM rows gain 2–2.5× (Amdahl's law). The previous
  batches (django-graphex 4.6.0 from PyPI, and 0.3.0 code with django-graphex 4.5.0) are superseded and kept in
  `bench/results/v0.3/linux/frameworks-031/` and `frameworks-orm/`. Documentation only.

## 0.3.1 (2026-12-01)

A patch release: one library change (below); everything else is docs, benchmark harness, recorded results and CI.

- **Walk remembers the Mapping check for several types:** the native walk now keeps the
  `isinstance(source, Mapping)` answer for each object type it meets in an execution (up to 16) instead of only
  the last one, so queries that alternate between types stop paying the Python-level check on every object.
  In the Linux A/B of this change ([PR #22](https://github.com/eamigo86/graphql-core-speedups/pull/22), three
  runs, `bench/results/v0.3/linux/ab-mapping-relations/`) graphql-core's large `execute_sync` with this
  change ran 1.559–1.602× faster than `FastExecutor` without it. Results are unchanged.
- **Docs only:** the django-graphex pages now point at django-graphex 4.5.0, which ships the markers (PR #271)
  and the middleware scoping (PR #273). The figures are unchanged: they were measured on those PR branches and
  on 4.4.0, not on the 4.5.0 package.
- **Linux per-framework table:** the benchmark workflow gains a `frameworks` job that times every framework on
  one GitHub-hosted runner, and the 0.3.0 results page gains its table over three runs. It includes the first
  measurement of django-graphex 4.5.0 from PyPI. The framework header now names the CPU on Linux.
- **Framework benchmark pages django-graphex by the number of persons:** at its default page size
  (`DEFAULT_PAGE_SIZE = 100`) the large query returned 100 of 5,000 persons. The per-framework tables now come
  from one Linux batch (three runs, django-graphex 4.5.0). That batch was later superseded by the one
  below (all rows re-measured).
- **Django + ORM control and a profile of django-graphex's request:** the framework benchmark adds a `django-orm`
  case (the Django views with the root loaded through the ORM on every request) and `bench/graphex_profile.py`,
  which splits one django-graphex large request into ORM, execute, JSON and other phases; the Pet relation is now
  named `pet_set`, and every Django case uses one shared in-memory SQLite. The per-framework tables come from a
  new Linux batch (three runs, django-graphex 4.5.0: 1.72–2.00× large); about half of its request with
  `FastExecutor` is the ORM.

## 0.3.0 (2026-11-30)

The first release since 0.1.0; it also contains the unpublished 0.2.0 and 0.1.1 entries below.

- **Python 3.10 and 3.11 are supported.** `requires-python` is now `>=3.10` (graphql-core 3.3.1 and 3.3.2
  both need 3.10). Each platform gets two abi3 wheels: `cp310-abi3` for 3.10 and 3.11, and `cp312-abi3`, built
  with the `abi3-py312` cargo feature, which pip prefers on 3.12 and newer. The measurement is in
  `bench/results/v0.3/py310-abi3/`.
- **Custom resolvers are called from the native walk.** A field with a callable resolver, with or without
  arguments, is no longer handed to graphql-core's `execute_field`. The walk builds the info with the
  executor's `build_resolve_info` (framework overrides keep working), coerces the arguments with graphql-core's
  `get_argument_values`, calls `resolver(source, info, **args)` and completes the result natively: objects and
  lists stay in the walk, an awaitable goes through the same pending path as any other awaitable, and an
  exception goes to `handle_field_error` at the field. Call order, `info.path`, error paths and locations and
  the one-read-per-value rule are graphql-core's; the differential test compares the resolver-call log,
  arguments included, in sync and async modes.
- **Arguments are coerced once per field node when that is safe**: no argument is a variable and every
  declared argument is a specified scalar. Lists, input objects, enums and custom scalars are coerced on every
  call, and a coercion error is never cached.
- **Only abstract return types are still delegated.** A field of an interface or union type (and a resolver
  that is not callable) goes to `execute_field`. An object whose selected fields are all delegated is still
  completed by graphql-core.
- **Operations made only of custom resolvers keep the hook.** Introspection, whose fields all have
  resolvers, now runs in the native walk instead of falling back.
- **Plans are reused across freshly parsed documents.** Web frameworks parse the query on every request, and
  every cache was keyed by node identity, so a fresh document rebuilt its static walk, has-plan analysis and
  plans: a fixed cost on every request that dominated small queries. The three
  caches are now keyed by the source text and the nodes' offsets (`loc`) when the document has locations;
  documents without (`no_location=True`, AST built in code) keep identity keys. A plan built from another
  document object never exposes that document's nodes: the walk translates the field nodes it hands to
  graphql-core (`build_resolve_info`, `execute_field`, `handle_field_error`, `complete_value`, the awaitable
  helpers, `invalid_return_type_error`) to the executed document's, found by walking the two equal documents in lockstep,
  so `info.field_nodes[0] is` the current document's node and error `nodes` and `locations` are the current
  document's. Reusing one document object pays nothing for this. `bench/run.py` and `bench/compare.py` gain
  `small-fresh` and `large-fresh`, which parse on every call. Every hit found by text is verified by AST
  equality (operation and fragment definitions), so a `concat_ast` of other fragments or an AST edited after
  parsing while keeping its `loc` is executed from its own nodes; see [Limitations](usage/limitations.md).
  Measured on one machine (Apple M3 Max, CPython 3.12.11, graphql-core 3.3.2, under load from unrelated
  processes), `bench.compare --repeat 21`, plain graphql-core against `FastExecutor`, interleaved, recorded in
  `bench/results/v0.3/compare-3.3.2.json`:

  | Case | Plain median | Fast median | Speed-up | Plain IQR % | Fast IQR % |
  |------|-------------:|------------:|---------:|------------:|-----------:|
  | small, document reused | 48.573 µs | 12.045 µs | 4.03× | 1.6 | 1.9 |
  | small-fresh, parsed on every call | 126.033 µs | 92.371 µs | 1.36× | 1.3 | 2.4 |
  | large, document reused | 154.639 ms | 10.517 ms | 14.70× | 2.4 | 5.8 |
  | large-fresh, parsed on every call | 155.981 ms | 10.428 ms | 14.96× | 2.2 | 7.6 |
  | introspection (fallback) | 1220.326 ms | 830.044 ms | 1.47× | 1.2 | 1.7 |
  | mixed | 151.869 ms | 34.948 ms | 4.35× | 1.7 | 58.5 |
  | mixed-marked | 152.849 ms | 8.262 ms | 18.50× | 3.3 | 2.9 |

  `mixed` has a fast IQR of 58.5 % on this run and is not reliable. `small-fresh` is 1.36× (1.51× before the
  AST-equality verification; see [Limitations](usage/limitations.md#plans-are-shared-by-documents-with-the-same-text)).
- **Measured in every framework, with and without `FastExecutor`** (interleaved, control arm,
  `bench/results/v0.3/frameworks-perf/`; see [0.3.0 results](v0.3/results.md)). Large responses gain
  8.331–17.275× where the native path applies; small web queries 1.015–1.056×; Strawberry as shipped
  0.979–1.014× (no native path); django-graphex 4.4.0 0.995× large (no native path), and 1.667× with the
  markers PR #271, not in a release yet; Graphene is not compatible. Middleware disables the native path. The results page
  now explains, case by case, why each framework gains or not (django-graphex: the gain is not significant).
  It also adds django-graphex with the middleware scoping of its PR #273 (not in a release yet): 1.103× large and 1.000×
  small from `FastExecutor`, on top of a 1.431× gain from the scoping alone, which is django-graphex's.
- **Fixed: a swapped resolver or a changed argument default is seen on called fields.** The plan snapshots
  a custom resolver and the arguments coerced once, but 0.2.0's `execute_field` read both live. For a field
  the walk calls, it now checks, once per field and root-field completion, that `field.resolve` is the
  resolver of the plan and that `field.args`, its argument objects and their `default_value` and `default`
  are those the cached arguments were built from; on any difference the field goes to `execute_field`.
  Fields read natively without a call keep the documented snapshot rule (do not mutate an executed schema),
  at zero cost.
- **Documented known differences.** `build_resolve_info` overrides are not called for native fields without a
  custom resolver, and a patch of `graphql.execution.executor.get_argument_values` is not seen; see
  [Correctness](usage/correctness.md).
- A private class attribute `FastExecutor._native_resolvers` (False reproduces 0.2.0's delegation) exists for
  same-process benchmarks; it is not API.

Measured on one machine (Apple M3 Max, CPython 3.12.11, graphql-core 3.3.2), the native-call executor against
the 0.2.0 delegation (`FastExecutor` with `_native_resolvers = False`), interleaved in one process,
`bench/native_resolvers_ab.py --repeat 21`, recorded in `bench/results/v0.3/native-resolvers-ab.txt`. The
pairing's noise floor is the `control` column (the native-call executor against itself):

| Case | Delegation / native call | Delegation IQR % | Native-call IQR % | Control |
|------|-------------------------:|-----------------:|------------------:|--------:|
| large | 1.020× | 3.6 | 2.4 | 0.996× |
| small | 1.000× | 1.7 | 0.8 | 1.002× |
| introspection (fallback case) | 1.638× | 1.4 | 1.0 | 1.001× |
| mixed (resolvers on `Person.name`, `Pet.name`) | 1.359× | 1.3 | 4.4 | 1.009× |
| mixed-marked | 0.993× | 3.6 | 2.3 | 1.012× |

The first two prototype runs, recorded in `bench/results/v0.3/native-resolvers-ab-run1.txt` and `-run2.txt`,
were not reliable: `mixed` had IQRs of 96 to 135 % in both, and `mixed-marked` (identical code in both arms)
read 2.042× in run 1 (IQRs 61.1 and 970.4 %) and 0.431× in run 2, in opposite directions. Full GC passes
landed in some samples and not in others, as in 0.2.0's `mixed` figures. They read `mixed` at 1.327× and
1.344×. The script now freezes the case's data before measuring and times a control arm; the run above and
`-run3.txt` (`mixed` 1.387×) have every IQR under 5 %.

`bench.compare --repeat 21` against plain graphql-core (`bench/results/v0.3/compare-3.3.2.json`; its
`mixed` and `mixed-marked` timings carry IQRs of 57.5 % and 73.3 % there, as in 0.2.0, so only large, small and
fallback are used): large 15.54× (0.2.0: 15.27×), small 4.16× (0.2.0: 4.19×), fallback (introspection) 1.51×
(0.2.0: 1.01×). graphql-core's own `tests/execution` suite with `FastExecutor` as the default executor:
3.3.2 passes 738/738 and 3.3.1 688/688, no differences; native completions 140 and 139 (124 and 123 in
0.2.0) (`bench/results/v0.3/upstream-summary-3.3.2.txt`, `upstream-3.3.1.txt`).

## 0.2.0 (not published; shipped in 0.3.0)

Set in `Cargo.toml`.

- **Fixed: executor classes built per request are no longer kept alive.** The override and fallback
  caches were module-level dicts keyed by class, so a framework that builds a `FastExecutor` subclass per
  request (django-graphex with `MAX_QUERY_COST`) grew them by one or two classes per request. They now
  live on each class and are freed with it. This affected 0.1.0 too.
- **Mixed objects.** An object is native when at least one selected field is natively readable. Its other
  fields (custom resolver, arguments, abstract type) go to graphql-core's own `execute_field`. Objects whose
  selected fields are all delegated stay in graphql-core. In 0.1.x one non-native field kept the whole object
  in graphql-core.
- **Async execution is native.** The executor accepts graphql-core's `execute_sync` sentinel, graphql-core's
  own `is_awaitable` (`await graphql(...)`, `execute()`, ASGI apps, `async def` routes) and `is_awaitable`
  hooks marked `("is_awaitable", "builtins_not_awaitable")`. Awaitables, including those from delegated
  resolvers, `is_type_of` and list items, are completed like graphql-core.
- **Marked attribute resolvers.** `("attr", name, "dict_or_getattr_none")` (django-graphex closure
  semantics) and `("attr", name, "getattr_strict")` (Strawberry basic-field semantics) are read natively and
  never called. The marker is validated strictly; anything else is unmarked. See
  [Markers](usage/markers.md).
- **`is_type_of` is checked natively**, once per object, before any field is read.
- **Fix.** A list that grows while it is being completed now matches graphql-core (items appended by a
  delegated resolver are completed too).
- **Integrations re-observed with this branch** ([Integrations](integrations/index.md)): the async
  `graphql()` and ASGI app of Ariadne, and the async handlers of Django, FastAPI and Litestar that await
  `graphql(...)`, are now native. Strawberry and the released django-graphex 4.4.0 are still not: their
  hook and resolvers have no markers. A separate django-graphex pull request adds them.
- `bench/frameworks.py` knows markers and hooks; its reports are under `bench/results/v0.2/frameworks/`.

Measured on one machine (Apple M3 Max, CPython 3.12.11, graphql-core 3.3.2), `bench.compare --repeat 21`,
recorded in `bench/results/v0.2/compare-3.3.2.json`, plain against `FastExecutor` interleaved:

| Case | Speed-up | Fast IQR % |
|------|---------:|-----------:|
| large | 15.27× | 4.8 |
| small | 4.19× | 1.5 |
| fallback (introspection) | 1.01× | 1.5 |
| mixed (resolvers on `Person.name`, `Pet.name`) | 6.95× | 100.4 |
| mixed-marked (the same resolvers marked) | 8.06× | 5.9 |

The 0.1.0 figure for `mixed` was 1.47× ([v0.1 results](v0.1/results.md#mixed-schema)). The `mixed` figure
above is not reliable: its fast timings have an IQR of 100.4 %. The machine was shared with other running
work, and the results move between runs of the same build: a second run
(`bench/results/v0.2/compare-3.3.2-rerun.json`) gave large 14.82×, small 4.16×, fallback 1.01×, mixed 6.62×
(fast IQR 93.1 %) and mixed-marked 8.06×. Two earlier runs of the same code, before the version bump, are recorded too:
`bench/results/v0.2/compare-3.3.2-f3f4.json` (large 13.89×, small 4.24×, fallback 1.00×, mixed 3.45×,
mixed-marked 7.93×) and `compare-3.3.2-mixed-rerun.json` (mixed 6.33×, mixed-marked 13.88×). Quote ranges, not one figure. graphql-core's own `tests/execution` suite with
`FastExecutor` as the default executor: 3.3.2 passes 738/738 and 3.3.1 688/688, no differences
(`bench/results/v0.2/upstream-summary-3.3.2.txt`, `upstream-3.3.1.txt`).

## 0.1.1 (not published; shipped in 0.3.0)

- graphql-core is now required as `>=3.3.1,<3.4` instead of exactly `3.3.2`. CI tests 3.3.1 and 3.3.2 on
  every change, and graphql-core `main` every week without blocking.
- On a graphql-core release outside the tested ones, or when a graphql-core internal has moved,
  importing the package warns once (`RuntimeWarning`) and `FastExecutor` behaves exactly like
  `IncrementalExecutor`. Set `GRAPHQL_CORE_SPEEDUPS_ALLOW_UNTESTED=1` to use the native path on an untested
  release.
- graphql-core 3.3.0 is not supported: its plain executor and scalars differ from 3.3.1 and 3.3.2.

## 0.1.0

First release.

- `FastExecutor`: a graphql-core 3.3.2 `IncrementalExecutor` that completes plain subtrees natively in Rust.
- Synchronous execution only. Errors are completed natively and match graphql-core's.
- Measured on one machine (Apple M3 Max, CPython 3.12.11): 13.4–14.5× on the graphql-core#189 response,
  4.3–4.4× on a small query, about 1.5× with custom resolvers on two fields, and at most 1.5 % slower when
  the native path cannot be used.
- graphql-core's own `tests/execution` suite passes with `FastExecutor` as the default executor: 738/738.
- abi3 wheels for CPython 3.12 and newer on Linux (x86-64, aarch64), macOS (universal2) and Windows
  (x86-64), plus an sdist.

See [v0.1 results](v0.1/results.md) for the figures and [Limitations](usage/limitations.md) for what is not
covered.
