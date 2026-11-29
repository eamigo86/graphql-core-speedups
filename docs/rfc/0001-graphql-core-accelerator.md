# RFC 0001 — A Rust accelerator for graphql-core

**Status:** draft (spike) · **Author:** Ernesto Pérez Amigo · **Date:** 2026-11-29 · **Working name:** `graphql-core-speedups` (to be confirmed on PyPI)

> This is a **spike RFC**: its first deliverable is a go/no-go decision, not a library. If the spike misses its kill criteria, the outcome is a benchmark write-up and the project stops there.

## 1. Summary

An optional, drop-in package that makes graphql-core execute large responses faster by moving field completion and serialization to Rust (PyO3), without changing schemas or user code. It plugs into graphql-core's custom execution context, so it works under graphene, Strawberry, Ariadne and django-graphex. Resolvers stay in Python; the gain comes from avoiding Python for the default resolvers and the per-field bookkeeping around them.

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

**Users:** teams running Python GraphQL APIs that return large or deeply nested responses (dashboards, exports, admin back-offices, data APIs), and framework authors (graphene, Strawberry, Ariadne, django-graphex) who could offer it as an extra.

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

All numbers measured against the latest graphql-core release, on CPython 3.12+, with a reproducible script in the repo.

## 6. Design

### 6.1 Integration point

graphql-core accepts a custom `ExecutionContext` class. The package ships a subclass that delegates the hot path to Rust and falls back to the parent for anything it doesn't handle.

```python
from graphql import ExecutionContext


class FastExecutionContext(ExecutionContext):
    """graphql-core execution context that completes values in Rust.

    Fields handled natively: default resolvers (attribute or mapping key) and
    leaf serialization for built-in scalars and enums. Anything else (custom
    resolvers, custom scalars, abstract types) is resolved in Python and handed
    back to the native completer.
    """

    def complete_value(self, return_type, field_nodes, info, path, result):
        """Complete a resolved value, using the native completer when possible.

        Args:
            return_type: GraphQL output type of the field.
            field_nodes: AST nodes selecting this field.
            info: Resolve info for the field.
            path: Response path of the field.
            result: Value returned by the field's resolver.

        Returns:
            The completed value, identical to graphql-core's own result.
        """
        plan = self._plans.get(field_nodes)  # compiled once per document
        if plan is None or not plan.native:
            return super().complete_value(return_type, field_nodes, info, path, result)
        return plan.complete(result, path, self)
```

Usage:

```python
from graphql import graphql
from graphql_core_speedups import FastExecutionContext

result = await graphql(schema, source, execution_context_class=FastExecutionContext)
```

Framework adapters (graphene, Strawberry, django-graphex) pass the same class through their own configuration.

### 6.2 Execution plan per document

On first execution of a document (cached by document identity and operation name), the Rust side builds a **plan**: for each selection, the field name, alias, return type, whether the resolver is the schema's default resolver, and the leaf serializer. Fields with custom resolvers, directives that need Python, or abstract types are marked as Python-handled.

### 6.3 Native completion

For a list of objects, the native completer walks the plan and, for each field:

1. **Default resolver:** reads the attribute or mapping key from the Python object directly through the C API (`getattr` / `PyDict_GetItem`), with no Python-level call frame.
2. **Leaf:** serializes `Int`, `Float`, `String`, `Boolean`, `ID` and enums in Rust, with graphql-core's exact coercion and error messages.
3. **Custom resolver:** calls back into Python; if the result is awaitable, the subtree is handed back to graphql-core's async path.
4. **Errors and nulls:** errors are built as `GraphQLError` with the same message, path and locations; null propagation follows the same nullability rules.

### 6.4 Output

Default output is the same Python `dict` graphql-core returns. An optional mode returns serialized JSON bytes directly from Rust, avoiding building the Python dict at all; frameworks that write the HTTP response themselves can use it.

### 6.5 Packaging

PyO3 + maturin, `abi3` wheels for Linux, macOS and Windows. The Python package imports the extension lazily and falls back to plain graphql-core with a warning if it's missing.

## 7. Correctness strategy

- Run graphql-core's own execution test suite with `FastExecutionContext` as the default context.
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
| 0.2 | Async resolvers handed back to Python correctly; adapter docs for graphene, Strawberry, Ariadne, django-graphex |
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

- Is overriding `complete_value` enough, or does the context need to replace `execute_fields` to avoid per-field Python frames?
- How do Strawberry's extensions and permission classes interact with native default resolvers?
- Should the plan cache key on the parsed document object or on the query text plus operation name?
- Final package name and whether to coordinate with graphql-python maintainers on naming.

## 13. References

- graphql-core issues: #101 (slow introspection), #142, #190, #200 (async performance), #189 (`complete_value` on large datasets), #143 (stay pure Python)
- graphql-core performance PRs #303–#324 (Nov 2026)
- "Rewrite everything in Rust? What we learned from introducing Rust in Strawberry-GraphQL", PyCon Italia 2024
- rustberry (PyPI, last release May 2024)
- bramble-graphql (PyPI, Aug–Nov 2026)
- grommet (GitHub, archived Sep 2026)
