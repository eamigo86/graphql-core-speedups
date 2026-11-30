# Limitations

!!! info "0.3.0 (unreleased) versus 0.1.x (released)"
    This page describes 0.3.0, on the `feat/native-resolvers` branch. PyPI has 0.1.0 only. What 0.1.x did not
    cover is listed in the [changelog](../changelog.md).

## Not in 0.3.0

- **Resolvers are still Python.** A custom resolver is called from the native walk, but it is still your
  Python function: the call, the argument coercion and the info it receives cost what they cost. A
  [marker](markers.md) lets the walk skip the call for a plain attribute read.
- **Unmarked framework hooks.** An `is_awaitable` hook is used natively only when it carries a
  [marker](markers.md#is_awaitable-hooks). Without one the operation stays in graphql-core. Today that is
  the case for Strawberry and for the released django-graphex 4.4.0; see
  [Integrations](../integrations/index.md).
- **Abstract return types.** A field of an interface or union type is handed to graphql-core's
  `execute_field`; the runtime object below it is native.
- **Objects with no native field.** An object whose selected fields are all delegated (abstract types,
  resolvers that are not callable) is completed by graphql-core, and gains nothing.
- **Fields with arguments on the default resolver.** They are delegated.
- **JSON-bytes output and an introspection fast path.** Both are planned for a later release.
- **Platform matrix.** All numbers come from one machine. Linux x86-64 and CPython 3.13/3.14 have not been
  measured. CI tests on 3.10, 3.11, 3.12 and 3.14, but it does not benchmark.

## Conditions for the native path

The native path is off for the whole execution when there is middleware, a custom default field resolver, an
abort signal, an `is_awaitable` hook that is neither graphql-core's sentinel, graphql-core's own nor
[marked](markers.md#is_awaitable-hooks), a document with directives on fields or fragments, or an executor
class that overrides a method the native path skips. Inside a native execution, an object is native when at
least one selected field is readable or callable natively. See [How it works](how-it-works.md#what-runs-natively).

## Mutating a schema after it has been executed

A schema must not be mutated once it has been executed with `FastExecutor`: the native plans snapshot each
field's `resolve`, its marker and the type's `is_type_of`. One exception is kept live, because graphql-core's
`execute_field` reads it live and 0.2.0 delegated those fields to it: **a field with a custom resolver that the
walk calls**. The first time the walk reaches such a field in the completion of a root field (a list of
5,000 items checks once, not 5,000 times), it checks that

- `field.resolve` is the very object the plan calls (so `mock.patch.object(field, "resolve", ...)` and
  `field.resolve = None` are seen between executions);
- when the field was built without arguments, `field.args` is still empty;
- when the field's arguments were coerced once (no variables, all declared arguments specified scalars),
  `field.args` is the same dict with the same keys, holding the same argument objects, each with the same
  `default_value`, `default` and `out_name` objects as when the plan was built.

On any difference every call of that field in that completion is handed to `execute_field`, which is correct
and slower; the plan is not rebuilt. Not checked, and snapshotted as before: fields read natively without a
call (the default resolver and [marked](markers.md) resolvers), markers, `is_type_of`, an argument's `type`,
or a mutated default value, and a custom resolver that
is not callable.

## Plans are shared by documents with the same text

Web frameworks parse the query again on every request. The plan caches are therefore also keyed by the text
a document was parsed from and the offsets of its nodes (`node.loc`), together with the schema type, so a
freshly parsed document of a query seen before builds no plan. Such a hit is **verified**: the executed
operation and fragment definitions must be equal (`==`, graphql-core's structural comparison of every key,
locations included) to the ones the entry was built from, and the check runs once per execution. A plan found
this way was built from another document object, so the walk hands graphql-core only the current document's
nodes: `info.field_nodes`, error `nodes` and locations are the ones of the document being executed.

Documents that differ are never mixed up. A `concat_ast` of the same operation text with other fragment
documents, or an AST **edited after parsing while its nodes keep their `loc`** (for example a `graphql.visit`
transform that adds, removes or replaces selections, or changes a literal), fails the check: it is executed
from its own nodes, and neither reuses the entry of the original nor replaces it. The cost is that such a
document is not reused across requests through the text keys (the same document object still is). Documents
without locations (`parse(..., no_location=True)`, an AST built in code) are keyed by node identity, as
before, and gain nothing.

The verification has a measured cost: in the 0.3.0 measurement `small-fresh` (a small query parsed on every call)
is 1.36× against plain graphql-core, where it was 1.51× before the AST-equality check; `small` (the document
reused) is 4.03×. Large responses are unaffected (`large-fresh` 14.96×). See [0.3.0 results](../v0.3/results.md).

## Known limitation: a resolver swapped during a completion

The checks above run the first time the walk reaches a called field in the completion of a root field. A
resolver (or the arguments of a field) replaced **by another resolver while that completion is running** is
seen from the next completion, not from the next item of the list being walked. Checking on every call would
cost about 2.7 % on introspection, for a schema mutation that the contract already forbids.

## Compatibility

- Requires graphql-core `>=3.3.1,<3.4`, and is tested with **3.3.1** and **3.3.2**. On any other release
  `FastExecutor` warns once (`RuntimeWarning`) and behaves exactly like `IncrementalExecutor`. Set
  `GRAPHQL_CORE_SPEEDUPS_ALLOW_UNTESTED=1` to use the native path anyway, at your own risk.
- graphql-core 3.3.0 is not supported: its plain executor and built-in scalars differ from 3.3.1 and
  3.3.2, so `FastExecutor` would not match it.
- graphene is not supported: it requires graphql-core `<3.3`.
- A subclass overriding `complete_object_value` or `complete_list_value` keeps the hook and pays for it on
  operations that cannot use the native path.
- Known differences, see [Correctness](correctness.md): exception `__context__` chaining, `build_resolve_info`
  not called for native fields without a custom resolver, and `get_argument_values` patched on
  `graphql.execution.executor`.
