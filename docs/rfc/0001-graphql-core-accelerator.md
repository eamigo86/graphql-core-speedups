# RFC 0001 — A Rust accelerator for graphql-core

**Status:** draft (spike) · **Author:** Ernesto Pérez Amigo · **Date:** 2026-11-29 · **Working name:** `graphql-core-speedups` (to be confirmed on PyPI)

> This is a **spike RFC**: its first deliverable is a go/no-go decision, not a library. If the spike misses its kill criteria, the outcome is a benchmark write-up and the project stops there.

## 1. Summary

An optional, drop-in package that makes graphql-core execute large responses faster by moving field completion and serialization to Rust (PyO3), without changing schemas or user code. It plugs into graphql-core's custom executor class (`executor_class=`), which Strawberry, Ariadne and django-graphex can pass through their own configuration. graphene is out of scope: it requires graphql-core < 3.3. Resolvers stay in Python; the gain comes from avoiding Python for the default resolvers and the per-field bookkeeping around them.

## 2. Problem

graphql-core is the execution engine of most Python GraphQL servers, and it's pure Python by design: its maintainers want it usable without compiled dependencies (issue #143).

The costs users report are in execution, not parsing:

- **Large responses.** Returning ~5,000 objects with nested children calls `complete_value` 145,001 times for ~2.07 s cumulative; each call is cheap, the volume is the problem (issue #189, open).
- **Async resolvers.** Long-standing open issues about async execution overhead (#142, #190, #200).
- **Introspection of large schemas.** ~26 s with graphql-core vs. ~1.7 s with GraphQL.js on ~10,000 types (issue #101).

Parsing and validation are slow too, but production servers cache them per document, so they rarely dominate.

## 3. Prior art

| Project | Approach | Status | Gap it leaves |
| --- | --- | --- | --- |
| Strawberry + Rust (PyCon Italia 2024) | Parse/validate in Rust, up to 7× | Not shipped in Strawberry | Execution untouched |
| rustberry | Python bindings for apollo-rs (parse/validate) | Last release May 2024 | Dormant; execution untouched |
| bramble-graphql | New framework, Rust parser/validator, own Python schema API | Active since Aug 2026 | Not compatible with graphql-core, graphene, Strawberry |
| grommet | Strawberry-like API on async-graphql | Archived Sep 2026 | — |
| graphql-core pure-Python optimizations | Lexer, `collect_fields`, argument coercion, `is_awaitable` (PRs #303–#324, Nov 2026) | Active | Shrinks the headroom; this RFC benchmarks against it |

**Gap:** nothing accelerates graphql-core's *execution* while staying a drop-in for the existing ecosystem.

## 4. Users and goals

**Users:** teams running Python GraphQL APIs that return large or deeply nested responses (dashboards, exports, admin back-offices, data APIs), and framework authors (Strawberry, Ariadne, django-graphex; graphene once it supports graphql-core 3.3) who could offer it as an extra.

**Goals**

1. One-line opt-in: `pip install graphql-core-speedups` plus one configuration line.
2. Identical results to graphql-core: same `data`, same `errors` (messages, paths, locations), same null propagation.
3. Measurable speed-up on large responses; no slowdown on small ones.
4. Pure-Python fallback: if the extension can't load, graphql-core runs unchanged.

**Non-goals**

- Replacing graphql-core or changing its public API.
- Speeding up user resolvers or database access.
- Subscriptions, `@defer`/`@stream` and federation in the first versions.
- Upstreaming into graphql-core (the maintainers want to stay pure Python).

## 5. Success metrics and kill criteria

| Metric | Target | Kill if |
| --- | --- | --- |
| Large response (issue #189 benchmark: 5,000 objects, nested) | ≥ 3× faster than graphql-core 3.3.x | < 2× after the spike |
| Small query (≤ 20 fields) | No regression (± 5 %) | > 10 % slower |
| graphql-core execution test suite | 100 % passing with the accelerator enabled | Semantics can't be matched without rewriting most of the executor |
| Introspection of a 10,000-type schema | ≥ 5× faster | — (nice to have) |
| Fallback-only workload (introspection: every field has a resolver) | ≤ 5 % slower than graphql-core | > 5 % slower (release gate, added by the spike) |
| Mixed schema (custom resolvers on some fields) | No regression (± 5 %) | > 10 % slower |

All numbers measured against the latest graphql-core release, on CPython 3.12+, with a reproducible script in the repo.

## 6. Design

### 6.1 Integration point

graphql-core 3.3 accepts a custom executor class (`executor_class=`); its default is `IncrementalExecutor`. The package ships `FastExecutor`, a subclass that hooks object and list completion, completes plain subtrees in Rust and calls graphql-core's own methods for anything it doesn't handle. `field_details_list` (formerly `field_nodes`) is an unhashable list, so plans are keyed by identity.

```python
from graphql.execution.incremental.incremental_executor import IncrementalExecutor


class FastExecutor(IncrementalExecutor):
    """graphql-core executor that completes plain subtrees in Rust.

    Fields handled natively: default resolvers (attribute or mapping key) and leaf
    serialization (built-in scalars and plain enums natively, other leaves through
    graphql-core's ``complete_leaf_value``). Fields with custom resolvers are resolved by
    graphql-core; native completion resumes at the objects and lists they return.
    """

    def complete_object_value(
        self, return_type, field_details_list, info, path, result, position_context
    ):
        """Complete an object natively when a plan exists, else as graphql-core does.

        Args:
            return_type: The (runtime) object type of the field.
            field_details_list: The merged field nodes of the field.
            info: Resolve info for the field.
            path: Response path of the field.
            result: Value returned by the field's resolver.
            position_context: Incremental delivery context, None outside defer/stream.

        Returns:
            The completed value, identical to graphql-core's own result.
        """
        plan = self._plan_for(return_type, field_details_list)  # compiled once per document
        if plan is not None and position_context is None:
            completed = plan.complete(result, self, info, path, field_details_list)
            if completed is not ABORT:
                return completed
        return IncrementalExecutor.complete_object_value(
            self, return_type, field_details_list, info, path, result, position_context
        )

    # complete_list_value is hooked the same way.
```

An executor whose operation cannot have any native plan (or that cannot use the native path at all) switches to graphql-core's own methods, so fallback-only work pays no override cost.

Usage:

```python
from graphql import graphql_sync
from graphql_core_speedups import FastExecutor

result = graphql_sync(schema, source, executor_class=FastExecutor)
```

Frameworks pass the same class through their own configuration: `execution_context_class=` in Ariadne and Strawberry, the view's `executor_class` in django-graphex.

### 6.2 Execution plan per document

On first execution of a document (cached by document identity and operation name), the Rust side builds a **plan**: for each selection, the field name, alias, return type, whether the resolver is the schema's default resolver, and the leaf serializer. Fields with custom resolvers, directives that need Python, or abstract types are marked as Python-handled.

### 6.3 Native completion

For a list of objects, the native completer walks the plan and, for each field:

1. **Default resolver:** reads the attribute or mapping key from the Python object directly through the C API (`getattr` / `PyDict_GetItem`), with no Python-level call frame.
2. **Leaf:** serializes `Int`, `Float`, `String`, `Boolean`, `ID` and enums in Rust, with graphql-core's exact coercion and error messages.
3. **Custom resolver:** not native in v0.1. The field stays in graphql-core, and native completion resumes at the next object or list it returns. Calling custom resolvers from Rust is later work.
4. **Errors and nulls:** every cold path (an exception, a null in a non-null slot, a scalar off its fast path, a non-list iterable) is handed to graphql-core's own `complete_value`, `complete_leaf_value` and `handle_field_error` with the value already read, so messages, paths, locations, ordering and null propagation are graphql-core's and nothing is read twice.

### 6.4 Output

Default output is the same Python `dict` graphql-core returns. An optional mode returns serialized JSON bytes directly from Rust, avoiding building the Python dict at all; frameworks that write the HTTP response themselves can use it.

### 6.5 Packaging

PyO3 + maturin, `abi3` wheels for Linux, macOS and Windows. The Python package imports the extension lazily and falls back to plain graphql-core with a warning if it's missing.

## 7. Correctness strategy

- Run graphql-core's own execution test suite with `FastExecutor` as the default executor.
- Differential testing: Hypothesis generates schemas, data and queries; results and errors must be identical with and without the accelerator.
- Pin to a graphql-core version range and run the suite in CI against each supported release.

## 8. Spike plan (1–2 weeks)

1. Reproduce the issue #189 benchmark on the latest graphql-core and profile it (`py-spy --native`). Write down where time goes.
2. Prototype only §6.3 steps 1–2 (default resolvers and built-in leaves) for synchronous execution of non-null object lists.
3. Measure against the kill criteria in §5.
4. Decision:
   - **Go:** continue to v0.1 (§9).
   - **No-go:** publish the benchmark and profile as an article ("Where the time goes in Python GraphQL, and why Rust doesn't fix it") and stop.

## 9. Milestones after a "go"

| Version | Scope |
| --- | --- |
| 0.1 | Sync execution, default resolvers, built-in scalars and enums, nullable fields, errors; graphql-core test suite green |
| 0.2 | Async resolvers handed back to Python correctly, including executors with a custom `is_awaitable` hook (Strawberry and django-graphex pass one even for synchronous execution); adapter docs for Strawberry, Ariadne, django-graphex |
| 0.3 | JSON-bytes output mode; introspection fast path |
| Later | Interfaces and unions natively; custom scalars with a Rust serializer hook |

## 10. Alternatives considered

| Alternative | Why it's rejected |
| --- | --- |
| Rust parser/validator only (rustberry style) | Production servers cache parse and validate; little real-world gain |
| A new framework on async-graphql (bramble, grommet) | Users must rewrite schemas; no ecosystem adoption path |
| Contribute pure-Python optimizations to graphql-core | Valuable and already happening; it's the baseline to beat, not an alternative project |
| Cython instead of Rust | Viable, but less portfolio value and weaker tooling for the differential testing and packaging story |
| PyPy | Fast for this workload, but most production deployments run CPython |

## 11. Risks

| Risk | Impact | Mitigation |
| --- | --- | --- |
| Semantics drift from graphql-core (null bubbling, error paths) | Wrong responses | Upstream test suite + differential testing in CI |
| FFI cost per Python callback eats the gain | No speed-up on resolver-heavy schemas | Scope the claim to large responses; measure in the spike |
| graphql-core internals change between releases | Breakage | Pin a version range; CI matrix per release |
| Pure-Python optimizations close the gap | Smaller headroom | Benchmark against the latest release; kill criteria |
| Low adoption without framework buy-in | Little impact | Ship adapters and talk to graphene/Strawberry maintainers early |

## 12. Open questions

- ~~Is overriding `complete_value` enough, or does the context need to replace `execute_fields` to avoid per-field Python frames?~~ Answered: as an entry point, yes, provided the native code walks whole subtrees itself (spike). v0.1 hooks object and list completion instead, so fallback-only work stays free.
- ~~How do Strawberry's extensions and permission classes interact with native default resolvers?~~ Answered (v0.1): permission classes and field extensions always replace Strawberry's basic resolver (`_get_basic_result`), so those fields never reach native code. Basic fields can be recognized safely, but Strawberry's `is_awaitable` hook keeps them off the native path until v0.2.
- Should the plan cache key on the parsed document object or on the query text plus operation name?
- Final package name and whether to coordinate with graphql-python maintainers on naming.

## 13. References

- graphql-core issues: #101 (slow introspection), #142, #190, #200 (async performance), #189 (`complete_value` on large datasets), #143 (titled after uvloop; its description, by the maintainer, asks that GraphQL-core stay usable as pure Python, without compiled dependencies)
- graphql-core performance PRs #303–#324 (Nov 2026)
- "Rewrite everything in Rust? What we learned from introducing Rust in Strawberry-GraphQL", PyCon Italia 2024
- rustberry (PyPI, last release May 2024)
- bramble-graphql (PyPI, Aug–Nov 2026)
- grommet (GitHub, archived Sep 2026)
