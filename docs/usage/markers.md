# Markers

!!! info "0.2.0 (unreleased)"
    Markers exist on the `feat/framework-reach` branch (0.2.0). They are not in the released 0.1.0. A
    marker on a released library version needs a release of that library, so none of the released
    frameworks carries one yet; see [Integrations](../integrations/index.md).

A **marker** is how a framework author tells `FastExecutor` that a callable is something the native path may
do itself. `FastExecutor` cannot look inside a resolver, so without a marker it treats a resolver as opaque:
the resolver is called (as it would be anyway, since 0.3.0 calls custom resolvers from the native walk),
or, for an `is_awaitable` hook, the whole operation stays in graphql-core. A marker is a promise by the author; `FastExecutor` cannot verify it.

There are two markers, both set as the attribute `__graphql_speedups__` on the callable:

| Callable | Marker | Meaning |
|----------|--------|---------|
| field resolver (`GraphQLField.resolve`) | `("attr", name, mode)` | the resolver is exactly one attribute read |
| `is_awaitable` hook passed to the executor | `("is_awaitable", "builtins_not_awaitable")` | the hook is False for exact builtin values |

`is_type_of` has no marker: it is called natively as it is.

## Resolver markers: `("attr", name, mode)`

The resolver promises that, for the root value it receives, it does exactly this and nothing else. The
native path then performs the read itself and never calls the resolver. `name` is the attribute or key.
`mode` is one of two values.

| `mode` | The read | Missing attribute | Callable value |
|--------|----------|-------------------|----------------|
| `"dict_or_getattr_none"` | `root.get(name)` when `isinstance(root, dict)`, else `getattr(root, name, None)` | `None` | not called, returned as is |
| `"getattr_strict"` | `getattr(root, name)` | `AttributeError`, which is a field error like any resolver exception | not called, returned as is |

`dict_or_getattr_none` is the closure django-graphex builds for plain model fields. `getattr_strict` is what
Strawberry's `_get_basic_result` does for a basic field. A value that is a callable is never called: if your
resolver would call it, it is not one of these two reads, so do not mark it.

### Strict validation

A marker is accepted only when it is exactly well formed, and anything else is silently treated as
**unmarked** (the resolver is called, which is always correct). Accepted means all of these:

- `type(marker) is tuple` with exactly three items: a tuple subclass or a list is rejected;
- each item is exactly a `str` (`type(item) is str`): a `str` subclass is rejected;
- the first item is `"attr"`;
- the third item is `"dict_or_getattr_none"` or `"getattr_strict"`: any other mode is rejected;
- reading `__graphql_speedups__` from the resolver does not raise.

The marker is read from the resolver object itself, when a plan is built. Fields with arguments (in the
schema or in the query) are called even when marked: a marked resolver is a read of the root value only.

### What you promise

- The resolver has no side effects and does not use the `info` or the arguments. The native path does not
  call it, so a permission check, a logger or a data-loader call inside it would not run.
- Its behaviour is exactly the table above for every root value, including dict subclasses, objects with
  `__getattr__` and objects whose property raises.
- A marker is part of the schema. It is read when a plan is built and the plan outlives later changes, so
  set it before the first execution and do not mutate a schema that has been executed. A copy of a field
  that keeps the same `resolve` object (for example a pruned schema clone) keeps the marker.

### `functools.partial`

A `partial` does not carry the attributes of the function it wraps. Marker lookup reads the resolver object,
so a `partial` must carry its own marker, assigned on the `partial` itself:

```python
from functools import partial


def read(name, root, info):
    return getattr(root, name)


resolver = partial(read, "title")
resolver.__graphql_speedups__ = ("attr", "title", "getattr_strict")
```

A `partial` whose underlying function is marked but which has no marker of its own is unmarked.

### Example

```python
from graphql import GraphQLField, GraphQLObjectType, GraphQLSchema, GraphQLString, graphql_sync

from graphql_core_speedups import FastExecutor


def attribute_resolver(name):
    def resolve(root, info):
        return root.get(name) if isinstance(root, dict) else getattr(root, name, None)

    # the promise: exactly this read, nothing else
    resolve.__graphql_speedups__ = ("attr", name, "dict_or_getattr_none")
    return resolve


class Book:
    title = "Dune"


book_type = GraphQLObjectType(
    "Book", {"title": GraphQLField(GraphQLString, resolve=attribute_resolver("title"))}
)
query_type = GraphQLObjectType(
    "Query", {"book": GraphQLField(book_type, resolve=lambda *_: Book())}
)
schema = GraphQLSchema(query_type)

result = graphql_sync(schema, "{ book { title } }", executor_class=FastExecutor)
print(result.data)  # {'book': {'title': 'Dune'}}
```

`Query.book` has an unmarked resolver, so graphql-core runs it. `Book.title` is marked, so it is read
natively and its resolver is not called.

## `is_awaitable` hooks

A framework may pass its own `is_awaitable` to graphql-core (django-graphex passes `track_awaitable`,
Strawberry passes `optimized_is_awaitable`). `FastExecutor` accepts three kinds without a marker or with
one:

- graphql-core's `execute_sync` sentinel, as before;
- graphql-core's own `is_awaitable`, which `await graphql(...)` and `execute(...)` use;
- a hook marked exactly `("is_awaitable", "builtins_not_awaitable")`.

The marked hook promises that it returns False for the exact builtin types `str`, `int`, `float`, `bool`,
`None`, `list`, `dict` and `tuple`. The native walk never asks the hook about such values, which is where
the speed-up comes from. For every other value it calls the hook, and an awaitable is completed like
graphql-core completes it (a coroutine at a field slot, at a list item, and at a delegated field).

The marker validation is as strict as for resolvers: a tuple of exactly two `str` items, equal to the
values above; anything else, or a lookup that raises, is unmarked, and the operation then stays in
graphql-core.

A hook that does other work for builtin values (counting, tracking, a custom awaitable protocol for a
`dict`) must not be marked: the native walk would skip it.

```python
import inspect


def track_awaitable(value):
    return inspect.isawaitable(value)


track_awaitable.__graphql_speedups__ = ("is_awaitable", "builtins_not_awaitable")
```

Pass it the way the framework does, as the `is_awaitable` argument of graphql-core's `execute`.

## Checking that a marker is honoured

`FastExecutor` has no public flag. Count graphql-core's `execute_field` calls with and without it: a marked
field is not executed by graphql-core, so the count drops. The same check is used in
[Integrations](../integrations/index.md#check-that-the-native-path-is-active).

This continues the example above:

```python
from unittest.mock import patch

from graphql.execution.incremental.incremental_executor import IncrementalExecutor

execute_field = IncrementalExecutor.execute_field
calls = []


def spy(self, *args, **kwargs):
    calls.append(1)
    return execute_field(self, *args, **kwargs)


with patch.object(IncrementalExecutor, "execute_field", spy):
    graphql_sync(schema, "{ book { title } }", executor_class=FastExecutor)
print(len(calls))  # 1: only Query.book, Book.title is read natively
```
