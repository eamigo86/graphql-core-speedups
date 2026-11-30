# How it works

`FastExecutor` is a graphql-core `IncrementalExecutor`. Instead of completing every field in Python, it
compiles a plan for each plain subtree and completes that subtree in Rust.

## What runs natively

A field's value is completed in Rust when its whole subtree is plain:

- every field uses graphql-core's default resolver (`resolve` is `None` or `default_field_resolver`) and
  takes no arguments;
- object types have no `is_type_of`; objects under interfaces and unions qualify once graphql-core has
  resolved their runtime type;
- leaves are any scalar or enum. `String`, `Int`, `Float`, `Boolean`, `ID` and plain enums have native fast
  paths; other values go through graphql-core's own `complete_leaf_value`.

The execution must be synchronous with no middleware, the default field resolver and no abort signal, and
the document must have no directives on fields or fragments. Operation-level directives such as
`@experimental_disableErrorPropagation` are fine.

## Fallback

Everything else runs in graphql-core unchanged. When an operation cannot use the native path at all, the
executor switches to graphql-core's own object and list completion. That keeps the cost within the 5 % gate:
0.6–1.5 % slower on introspection across the v0.1 runs.

Without the compiled extension, on an untested graphql-core release, or when a graphql-core internal it
imports has moved, `FastExecutor` warns once (`RuntimeWarning`) and behaves exactly like
`IncrementalExecutor`. See [Installation](../installation.md).

!!! note "One plan keeps the hook"
    An operation with at least one native plan pays a small hook on every object and list completion. The
    mixed schema case shows the net effect: about 1.5×, not a regression.

## Native errors

Errors are completed natively too. On every error path the native walk hands the value it already read to
graphql-core's own methods, so messages, paths, locations, ordering and null propagation are graphql-core's,
and no attribute is read twice.

| Situation | Handled by |
|-----------|------------|
| leaf off its fast path | `complete_leaf_value` |
| exception as value, null in a non-null slot, non-list iterable | `complete_value` |
| exception while reading or completing a field or list item | `handle_field_error` |
| non-dict `Mapping`, callable attribute | native |
