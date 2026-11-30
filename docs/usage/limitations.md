# Limitations

## Not in v0.1

- **Async execution and `is_awaitable` hooks.** Both would unblock Strawberry and django-graphex. This is RFC
  v0.2 scope.
- **Native custom-resolver callbacks.** Custom-resolver fields stay in graphql-core.
- **Abstract types and `is_type_of`.** Interfaces and unions are completed natively only after graphql-core
  has resolved the runtime type.
- **JSON-bytes output and an introspection fast path.** Both are v0.3.
- **Platform matrix.** All numbers come from one machine. Linux x86-64 and CPython 3.13/3.14 have not been
  measured. CI tests on 3.12 and 3.14, but it does not benchmark.

## Conditions for the native path

The execution must be synchronous with no middleware, the default field resolver and no abort signal, and
the document must have no directives on fields or fragments. Fields need the default resolver and no
arguments, and object types no `is_type_of`. See [How it works](how-it-works.md#what-runs-natively).

## Compatibility

- Requires graphql-core `>=3.3.1,<3.4`, and is tested with **3.3.1** and **3.3.2**. On any other release
  `FastExecutor` warns once (`RuntimeWarning`) and behaves exactly like `IncrementalExecutor`. Set
  `GRAPHQL_CORE_SPEEDUPS_ALLOW_UNTESTED=1` to use the native path anyway, at your own risk.
- graphql-core 3.3.0 is not supported: its plain executor and built-in scalars differ from 3.3.1 and
  3.3.2, so `FastExecutor` would not match it.
- graphene is not supported: it requires graphql-core `<3.3`.
- A subclass overriding `complete_object_value` or `complete_list_value` keeps the hook and pays for it on
  operations that cannot use the native path.
