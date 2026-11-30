# How it works

`FastExecutor` is a graphql-core `IncrementalExecutor`. Instead of completing every field in Python, it
compiles a plan for each object selection and completes the natively readable fields in Rust. Everything
else stays with graphql-core.

!!! info "0.3.0 (unreleased) versus 0.1.x (released)"
    This page describes 0.3.0, which is on the `feat/native-resolvers` branch (stacked on 0.2.0's
    `feat/framework-reach`) and not released. PyPI has 0.1.0 only. In 0.1.x an object was native only when
    **all** of its fields were plain, and only synchronous execution was native. In 0.2.0 a field with a
    custom resolver was still handed to graphql-core's `execute_field`. The earlier rules are kept in the
    [changelog](../changelog.md).

## What runs natively

An **object** is completed in Rust when at least one of its selected fields is natively readable or
callable. A field is natively readable when it takes no arguments (neither in the schema nor in the query)
and one of these holds:

- it uses graphql-core's default resolver (`resolve` is `None` or `default_field_resolver`);
- its resolver carries a valid [marker](markers.md) saying it is a plain attribute read, which the native
  path performs itself without calling the resolver.

A field with any other callable resolver, with or without arguments, is natively **called** (see below).

Leaves are any scalar or enum. `String`, `Int`, `Float`, `Boolean`, `ID` and plain enums have native fast
paths; other values go through graphql-core's own `complete_leaf_value`. Lists and nested objects below a
native field are completed natively too. Objects under interfaces and unions qualify once graphql-core has
resolved their runtime type.

## Custom resolvers

A field with a custom resolver is called from the native walk, in field order, the way `execute_field`
does it:

1. the resolve info is built with the executor's own `build_resolve_info`, so a framework that overrides it
   gets its info;
2. the arguments are coerced with graphql-core's `get_argument_values`, so defaults, variables and coercion
   errors are graphql-core's. When no argument is a variable and every declared argument is a specified
   scalar, the coerced dict is built once per field node and reused; lists, input objects, enums and custom
   scalars are coerced on every call;
3. the resolver is called as `resolver(source, info, **args)`, after checking, once per root field's completion,
   that `field.resolve` still is the resolver the plan was built with and that cached arguments still match
   `field.args`; otherwise the field goes to `execute_field`, which reads both live (see [Limitations](limitations.md#mutating-a-schema-after-it-has-been-executed));
4. the result is completed in the walk. Objects and lists below it are native; an awaitable result is
   completed like graphql-core completes it; an exception goes to `handle_field_error` at the field.

Field order, error paths and null propagation are graphql-core's, and no attribute is read twice. The info
of a plain field is still built only when something needs it.

## Plan caches and freshly parsed documents

A plan is compiled once and kept in a module-level cache, together with two smaller ones: whether the
operation is static (no directives, no fragment variables) and whether it has a plan anywhere. Web
frameworks parse the query on every request, so the caches are keyed by the **text** the document was
parsed from and the offsets of its nodes (plus the schema type and the resolver mode), not by node identity.
A document parsed again from the same text builds nothing: it finds the plans of the first one, once its
operation and fragment definitions are verified equal to the first document's (`==` on the ASTs, once per
execution). A document that differs (an edited AST, other fragments) builds its own plans instead.

Those plans hold the first document's AST nodes, which must never reach graphql-core. When a plan found
by text was built from another document object, the walk is given a translator, decided once where the plan
is found. Wherever it passes a field's nodes to Python (the resolve info, `execute_field`, the error
boundary, the awaitable helpers, `invalid_return_type_error`) it asks the translator for the same field in
the document being executed, found by walking the two equal documents in lockstep, on first need, once
per execution.
So `info.field_nodes[0]` is the current document's node, as in graphql-core, and so are the `nodes` and
`locations` of an error. A plan used by the document it was built from has no translator and pays nothing.
Documents without locations (`no_location=True`, AST built in code) keep identity keys. See
[Limitations](limitations.md#plans-are-shared-by-documents-with-the-same-text).

## Delegated fields

Only a field whose type has no native completion, an interface or a union, is handed to graphql-core's own
`execute_field`. The objects and lists it returns are native again where they qualify. A field is also
delegated when its resolver is not callable.

An object whose selected fields are **all** delegated stays entirely in graphql-core: there is nothing to
read or call natively, so it is completed without a native walk.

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

Any other `is_awaitable` hook leaves the operation in graphql-core. Awaitables returned by resolvers,
by `is_type_of` and by list items are completed like graphql-core completes them.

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
