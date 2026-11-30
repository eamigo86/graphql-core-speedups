# Limitations

!!! info "0.2.0 (unreleased) versus 0.1.x (released)"
    This page describes 0.2.0, on the `feat/framework-reach` branch. PyPI has 0.1.0 only. What 0.1.x did not
    cover is listed in the [changelog](../changelog.md).

## Not in 0.2.0

- **Native custom-resolver callbacks.** A field with a custom resolver (not a marked attribute read) runs in
  graphql-core: the object around it is native, the field is delegated to `execute_field`. Calling
  resolvers from Rust is not done.
- **Unmarked framework resolvers and hooks.** A resolver or an `is_awaitable` hook is read natively only when
  it carries a [marker](markers.md). Without one it is delegated (resolver) or leaves the operation in
  graphql-core (hook). Today that is the case for Strawberry and for the released django-graphex 4.4.0; see
  [Integrations](../integrations/index.md).
- **Objects with no native field.** An object whose selected fields are all delegated is completed by
  graphql-core, and gains nothing.
- **Fields with arguments.** They are delegated, even on the default resolver.
- **JSON-bytes output and an introspection fast path.** Both are planned for a later release.
- **Platform matrix.** All numbers come from one machine. Linux x86-64 and CPython 3.13/3.14 have not been
  measured. CI tests on 3.12 and 3.14, but it does not benchmark.

## Conditions for the native path

The native path is off for the whole execution when there is middleware, a custom default field resolver, an
abort signal, an `is_awaitable` hook that is neither graphql-core's sentinel, graphql-core's own nor
[marked](markers.md#is_awaitable-hooks), a document with directives on fields or fragments, or an executor
class that overrides a method the native path skips. Inside a native execution, an object is native when at
least one selected field is readable natively. See [How it works](how-it-works.md#what-runs-natively).

A schema must not be mutated once it has been executed with `FastExecutor`: the native plans snapshot each
field's `resolve`, its marker and the type's `is_type_of`.

## Compatibility

- Requires graphql-core `>=3.3.1,<3.4`, and is tested with **3.3.1** and **3.3.2**. On any other release
  `FastExecutor` warns once (`RuntimeWarning`) and behaves exactly like `IncrementalExecutor`. Set
  `GRAPHQL_CORE_SPEEDUPS_ALLOW_UNTESTED=1` to use the native path anyway, at your own risk.
- graphql-core 3.3.0 is not supported: its plain executor and built-in scalars differ from 3.3.1 and
  3.3.2, so `FastExecutor` would not match it.
- graphene is not supported: it requires graphql-core `<3.3`.
- A subclass overriding `complete_object_value` or `complete_list_value` keeps the hook and pays for it on
  operations that cannot use the native path.
- Known difference: exception `__context__` chaining; see [Correctness](correctness.md).
