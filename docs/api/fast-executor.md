# FastExecutor

```python
from graphql_core_speedups import FastExecutor
```

The package's only public name (`__all__ = ["FastExecutor"]`).

## `class FastExecutor(IncrementalExecutor)`

An `IncrementalExecutor` from graphql-core 3.3 that completes plain subtrees natively. Pass the class, not
an instance, to graphql-core:

```python
execute_sync(schema, document, root_value, executor_class=FastExecutor)
graphql_sync(schema, source, root_value, executor_class=FastExecutor)
```

It is constructed by graphql-core with the usual executor arguments. At construction it decides once whether
the native path may be used for the execution.

!!! info "0.3.0 (unreleased)"
    The behaviour below is that of 0.3.0, on the `feat/native-resolvers` branch. PyPI has 0.1.0 only. In
    0.1.x an object was native only when all its fields were plain and execution was synchronous; in 0.2.0
    custom resolvers still went through `execute_field`.

The native path hooks `complete_object_value` and `complete_list_value`. An object is completed natively when
at least one selected field is natively readable or callable: a field on graphql-core's default resolver, one
whose resolver carries a [marker](../usage/markers.md), or one with a custom resolver, which the walk calls
itself with graphql-core's info and argument coercion. A field of an abstract type is handed to graphql-core's
own `execute_field`. An object whose fields are all delegated stays in graphql-core.

`is_type_of` is called natively, once per object and before any field is read. Awaitables are completed like
graphql-core completes them, so async execution is native when the executor's `is_awaitable` is the
`execute_sync` sentinel, graphql-core's own `is_awaitable` or a [marked hook](../usage/markers.md#is_awaitable-hooks);
any other hook leaves the operation in graphql-core.

For cold paths (errors, nulls in non-null slots, other iterables, scalars off their fast path) it calls
graphql-core's own methods with the value already read, so results, errors, paths and null propagation are the
stock executor's.

An executor that cannot use the native path, or whose operation has no native plan anywhere, is turned into a
derived fallback class whose hooks are graphql-core's own, so it pays no override cost.

The marker contract for framework authors is in [Markers](../usage/markers.md).

## Without the extension

If the compiled extension cannot be imported, importing the package emits a `RuntimeWarning`
(`graphql_core_speedups native extension unavailable (...); FastExecutor behaves like IncrementalExecutor`)
and the executor behaves exactly like `IncrementalExecutor`.

## Subclassing

```python
class Executor(FastExecutor, FrameworkExecutor): ...
```

A subclass keeps the native path unless it overrides a method the native path skips (`execute_fields`,
`execute_field`, `complete_value`, `complete_leaf_value`, `complete_list_item_value`,
`complete_iterable_value`, `collect_and_execute_subfields`, `execute_collected_subfields`,
`collect_subfields`): then it gets none, so that the override sees every call. A subclass that overrides
`complete_object_value` or `complete_list_value` keeps `FastExecutor`'s hook and is never swapped to the
fallback class; see [Any other executor](../integrations/index.md#any-other-framework-executor). If a base class
behind `FastExecutor` in the MRO (a mixin) overrides one of those two methods, the class gets no native
path, so the native path never bypasses that override.
