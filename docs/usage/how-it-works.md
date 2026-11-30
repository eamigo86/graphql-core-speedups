# How it works

`FastExecutor` is a graphql-core `IncrementalExecutor`. Instead of completing every field in Python, it
compiles a plan for each object selection and completes the natively readable fields in Rust. Everything
else stays with graphql-core.

!!! info "0.2.0 (unreleased) versus 0.1.x (released)"
    This page describes 0.2.0, which is on the `feat/framework-reach` branch and not released. PyPI has
    0.1.0 only. In 0.1.x an object was native only when **all** of its fields were plain, and only
    synchronous execution was native. The 0.1 rules are kept in the [changelog](../changelog.md).

## What runs natively

An **object** is completed in Rust when at least one of its selected fields is natively readable. A field
is natively readable when it takes no arguments (neither in the schema nor in the query) and one of these
holds:

- it uses graphql-core's default resolver (`resolve` is `None` or `default_field_resolver`);
- its resolver carries a valid [marker](markers.md) saying it is a plain attribute read, which the native
  path performs itself without calling the resolver.

Leaves are any scalar or enum. `String`, `Int`, `Float`, `Boolean`, `ID` and plain enums have native fast
paths; other values go through graphql-core's own `complete_leaf_value`. Lists and nested objects below a
native field are completed natively too. Objects under interfaces and unions qualify once graphql-core has
resolved their runtime type.

## Mixed objects

Every other field of a native object is **delegated**: a field with a custom resolver, with arguments, or
whose type is an interface or union is handed to graphql-core's own `execute_field`. It builds the info,
coerces the arguments, calls the resolver, handles its error and awaitable, and completes the result. The
objects and lists it returns are native again where they qualify. Field order, error paths and null
propagation are graphql-core's, and no attribute is read twice.

An object whose selected fields are **all** delegated stays entirely in graphql-core: there is nothing to
read natively, so it is completed without a native walk.

## `is_type_of`

An object type's `is_type_of` is called natively, once per object, before any of its fields is read, with
the info of the enclosing field. A falsy answer raises graphql-core's own invalid-return-type error, and an
awaitable answer is awaited first, like the stock executor does. `is_type_of` no longer excludes an object.

## Async execution

Async execution is native. An object or list whose slots hold awaitables returns an awaitable that fills
them in, like graphql-core's `execute_fields` does, and that propagates up. `FastExecutor` takes this path
when the executor's `is_awaitable` is one of:

- graphql-core's `execute_sync` sentinel (nothing is ever awaitable);
- graphql-core's own `is_awaitable`, which is what `await graphql(...)`, `execute(...)`, ASGI apps and
  `async def` routes use;
- a hook marked `("is_awaitable", "builtins_not_awaitable")`; see [Markers](markers.md#is_awaitable-hooks).

Any other `is_awaitable` hook leaves the operation in graphql-core. Awaitables returned by delegated
resolvers, by `is_type_of` and by list items are completed like graphql-core completes them.

## When the whole operation stays in graphql-core

The executor decides once per execution. The native path is off when there is any of:

- middleware, a custom default field resolver or an abort signal;
- an unmarked `is_awaitable` hook;
- a document with directives on fields or fragments (operation-level directives such as
  `@experimental_disableErrorPropagation` are fine);
- an executor class that overrides a method the native path skips.

## Fallback

Everything else runs in graphql-core unchanged. When an operation cannot use the native path at all, the
executor switches to graphql-core's own object and list completion. That keeps the cost within the 5 % gate:
0.6–1.5 % slower on introspection across the v0.1 runs.

Without the compiled extension, on an untested graphql-core release, or when a graphql-core internal it
imports has moved, `FastExecutor` warns once (`RuntimeWarning`) and behaves exactly like
`IncrementalExecutor`. See [Installation](../installation.md).

!!! note "One plan keeps the hook"
    An operation with at least one native plan pays a small hook on every object and list completion. The
    mixed schema case shows the net effect: a gain, not a regression. See [Benchmarks](../benchmarks.md).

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
