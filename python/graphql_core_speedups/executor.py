"""``FastExecutor``: graphql-core's executor with a native fast path for plain subtrees."""

from __future__ import annotations

import contextlib
import os
import warnings
from collections.abc import Mapping
from contextlib import suppress
from types import GeneratorType, ModuleType
from typing import Any, cast

import graphql
from graphql import (
    FieldNode,
    FragmentDefinitionNode,
    GraphQLEnumType,
    GraphQLList,
    GraphQLObjectType,
    GraphQLOutputType,
    GraphQLResolveInfo,
    GraphQLSchema,
    Undefined,
    VariableNode,
    get_named_type,
    is_abstract_type,
    is_enum_type,
    is_leaf_type,
    is_list_type,
    is_non_null_type,
    is_object_type,
    is_scalar_type,
    specified_scalar_types,
)
from graphql.execution.incremental.incremental_executor import (
    DeliveryGroupMap,
    IncrementalExecutor,
)
from graphql.language import DirectiveNode, Node
from graphql.pyutils import AwaitableOrValue, Path
from graphql.type.scalars import (
    serialize_boolean,
    serialize_float,
    serialize_id,
    serialize_int,
    serialize_string,
)

TESTED_GRAPHQL_CORE = frozenset({"3.3.1", "3.3.2"})
"""The graphql-core releases this accelerator is tested against in CI."""

ALLOW_UNTESTED_ENV = "GRAPHQL_CORE_SPEEDUPS_ALLOW_UNTESTED"
"""Set to ``1`` to use the native path on an untested graphql-core release."""

_problem: str | None = None
_native: ModuleType | None = None
try:
    # Internals other than the executor base class: a release that moves one of them must
    # degrade to plain graphql-core instead of failing the import.
    from graphql.execution.collect_fields import (
        FieldDetails,
        FieldDetailsList,
        collect_fields,
        collect_subfields,
    )
    from graphql.execution.execute import assume_not_awaitable
    from graphql.execution.executor import default_field_resolver, invalid_return_type_error
    from graphql.execution.values import get_argument_values
    from graphql.pyutils import gather_with_cancel
    from graphql.pyutils import is_awaitable as default_is_awaitable
except ImportError as exc:
    _problem = f"graphql-core {graphql.__version__} lacks an internal it needs ({exc})"
else:
    if graphql.__version__ not in TESTED_GRAPHQL_CORE and os.environ.get(ALLOW_UNTESTED_ENV) != "1":
        _problem = (
            f"graphql-core {graphql.__version__} is untested "
            f"(tested: {', '.join(sorted(TESTED_GRAPHQL_CORE))}; "
            f"set {ALLOW_UNTESTED_ENV}=1 to use the native path anyway)"
        )
if _problem is not None:
    warnings.warn(
        f"graphql_core_speedups: {_problem}; FastExecutor behaves like IncrementalExecutor",
        RuntimeWarning,
        stacklevel=2,
    )
else:
    try:
        from . import _native
    except ImportError as exc:  # pragma: no cover - exercised in a subprocess test
        _native = None
        warnings.warn(
            f"graphql_core_speedups native extension unavailable ({exc}); "
            "FastExecutor behaves like IncrementalExecutor",
            RuntimeWarning,
            stacklevel=2,
        )

# graphql-core's own methods, called through these aliases instead of ``super()``.
_complete_object_value = IncrementalExecutor.complete_object_value
_complete_list_value = IncrementalExecutor.complete_list_value

_DELEGATE = ("delegate",)

ABORT = object()
"""Returned by ``Plan.complete`` for a root list that is not an exact list or tuple."""

_HOOK_MARKER = ("is_awaitable", "builtins_not_awaitable")
"""``hook.__graphql_speedups__`` of an ``is_awaitable`` hook that is False for exact builtins."""
_UNSUPPORTED = object()

_READ_MODES = frozenset({"dict_or_getattr_none", "getattr_strict"})
"""The read modes a resolver may declare in ``__graphql_speedups__ = ("attr", name, mode)``."""


def _awaitable_mode(hook: Any) -> Any:
    """Classify an executor's ``is_awaitable`` for the native walk.

    Args:
        hook: The executor's ``is_awaitable``.

    Returns:
        None for the ``execute_sync`` sentinel (nothing is checked), True for graphql-core's
        own ``is_awaitable`` (the walk checks natively), the hook itself when it carries the
        exact marker ``("is_awaitable", "builtins_not_awaitable")``, else ``_UNSUPPORTED``.
    """
    if hook is assume_not_awaitable:
        return None
    if hook is default_is_awaitable:
        return True
    try:
        marker = getattr(hook, "__graphql_speedups__", None)
    except Exception:  # a hostile attribute lookup just means "unmarked"
        return _UNSUPPORTED
    if (
        type(marker) is tuple
        and len(marker) == len(_HOOK_MARKER)
        and all(type(m) is str for m in marker)
        and marker == _HOOK_MARKER
    ):
        return hook
    return _UNSUPPORTED


def _read_marker(resolve: Any) -> tuple[str, str] | None:
    """Read the ``("attr", name, mode)`` marker of a field resolver, strictly.

    The marker is a promise by the resolver's author that it is exactly one of two attribute
    reads: ``dict_or_getattr_none`` (``root.get(name)`` for a ``dict``, else
    ``getattr(root, name, None)``, as django-graphex's closure does) or ``getattr_strict``
    (``getattr(root, name)``, as Strawberry's basic fields do). Neither calls a callable value.
    The marker is read from the resolver object itself, so a ``functools.partial`` must carry
    its own. A marker is part of the schema: it is read when a plan is built, and a plan outlives
    later changes to the resolver.

    Args:
        resolve: The field's ``resolve`` attribute, neither None nor the default resolver.

    Returns:
        ``(mode, attribute name)`` for a well-formed marker, None for anything else, including
        a lookup that raises.
    """
    try:
        marker = getattr(resolve, "__graphql_speedups__", None)
    except Exception:  # a hostile attribute lookup just means "unmarked"
        return None
    if (
        type(marker) is tuple
        and len(marker) == 3
        and type(marker[0]) is str
        and type(marker[1]) is str
        and type(marker[2]) is str
        and marker[0] == "attr"
        and marker[2] in _READ_MODES
    ):
        return marker[2], marker[1]
    return None


async def _await_pending(results: Any, keys: list[Any]) -> Any:
    """Await the pending slots of a native object (keys) or list (indices) and fill them in.

    The body of graphql-core's ``get_results`` and ``get_completed_results``: one slot is
    awaited alone, several together with ``gather_with_cancel``.

    Args:
        results: The dict or list holding the awaitables at ``keys``.
        keys: The pending keys or indices, in order.

    Returns:
        ``results``, with every pending slot replaced by its value.
    """
    if len(keys) == 1:
        key = keys[0]
        results[key] = await results[key]
    else:
        awaited = await gather_with_cancel(*(results[key] for key in keys))
        for key, value in zip(keys, awaited, strict=True):
            results[key] = value
    return results


async def _await_completed(
    executor: Any, completed: Any, return_type: Any, field_details_list: Any, path: Path
) -> Any:
    """Await a completion and handle its error for the field or item, as ``execute_field`` does.

    Args:
        executor: The executor.
        completed: The awaitable returned by completing the value.
        return_type: The type of the field or item.
        field_details_list: The field-details list of the field.
        path: The response path of the field or item.

    Returns:
        The completed value, or None when the error was handled by ``handle_field_error``.
    """
    try:
        return await completed
    except Exception as raw_error:  # graphql-core handles every Exception here
        executor.handle_field_error(raw_error, return_type, field_details_list, path)
        return None


async def _complete_after_type_of(
    executor: Any,
    is_type_of: Any,
    return_type: Any,
    field_details_list: Any,
    path: Path,
    source: Any,
) -> Any:
    """Await an asynchronous ``is_type_of``, then complete the object, as graphql-core does.

    The async branch of ``complete_object_value``: nothing is read before the predicate has
    resolved, a falsy answer is the invalid-return-type error, and the sub-fields are then
    collected and executed by graphql-core's own method (objects below them are native again).

    Args:
        executor: The executor.
        is_type_of: The awaitable the predicate returned.
        return_type: The object type.
        field_details_list: The field-details list of the enclosing field.
        path: The response path of the object.
        source: The resolved value being checked.

    Returns:
        The completed object.

    Raises:
        GraphQLError: If the predicate resolved to a falsy value.
    """
    if not await is_type_of:
        raise invalid_return_type_error(return_type, source, field_details_list)
    sub_fields = executor.collect_and_execute_subfields(
        return_type, field_details_list, path, source, None
    )
    if executor.is_awaitable(sub_fields):
        return await sub_fields
    return sub_fields


def _invalid_type_error(return_type: Any, source: Any, field_details_list: Any) -> Any:
    """Build graphql-core's error for a value its type's ``is_type_of`` rejected.

    Args:
        return_type: The object type.
        source: The rejected value.
        field_details_list: The field-details list of the enclosing field.

    Returns:
        The ``GraphQLError`` to raise.
    """
    return invalid_return_type_error(return_type, source, field_details_list)


def _settle(executor: Any, pending: list[Any], remaining: Any) -> None:
    """Settle pending awaitables in the background after a synchronous error.

    Mirrors the ``except`` blocks of ``execute_fields`` and ``complete_iterable_value``.

    Args:
        executor: The executor.
        pending: The awaitables already created for earlier slots.
        remaining: The items not yet visited; their awaitables are settled too.
    """
    with suppress(Exception):
        pending.extend(item for item in remaining if executor.is_awaitable(item))
    if pending:
        executor.settle_in_background(pending)


_SPECIFIED_SCALARS = frozenset(specified_scalar_types.values())


def _args_are_static(field_def: Any, node: Any) -> bool:
    """Tell whether a field's coerced arguments are the same on every call.

    That holds when no argument of the node is a variable and every declared argument is a
    specified scalar (``Int``, ``Float``, ``String``, ``Boolean``, ``ID``, ``NonNull`` or not):
    its value is then an immutable ``int``, ``float``, ``str``, ``bool`` or ``None``, coercing it
    runs no user code, and a resolver cannot change what the next call receives. Lists, input
    objects, enums and custom scalars are coerced on every call.

    Args:
        field_def: The field definition.
        node: The first field node of the field.

    Returns:
        True if the argument dict can be built once and reused.
    """
    if any(isinstance(arg.value, VariableNode) for arg in node.arguments or ()):
        return False
    return all(
        (arg.type.of_type if is_non_null_type(arg.type) else arg.type) in _SPECIFIED_SCALARS
        for arg in field_def.args.values()
    )


def _coerce_args(executor: Any, field_def: Any, fdl: Any) -> Any:
    """Coerce a field's arguments as ``execute_field`` does.

    Args:
        executor: The executor, for its variable values and error-hint setting.
        field_def: The field definition.
        fdl: The field-details list of the field.

    Returns:
        The argument dict for the resolver call.
    """
    first = fdl[0]
    return get_argument_values(
        field_def,
        first.node,
        executor.variable_values,
        first.fragment_variable_values,
        executor.hide_suggestions,
    )


_GLUE = (
    _await_pending,
    _await_completed,
    _settle,
    GeneratorType,
    _invalid_type_error,
    _complete_after_type_of,
    _coerce_args,
)
"""The helpers ``Plan`` calls to build awaitables and errors."""

_LEAF_KINDS: dict[Any, str] = {
    serialize_int: "int",
    serialize_float: "float",
    serialize_string: "string",
    serialize_boolean: "boolean",
    serialize_id: "id",
}
# graphql-core methods the native path skips or caches across executors: a subclass overriding
# one of them must see every call, so it gets no native path (build_resolve_info and
# handle_field_error are called through the executor, so overriding them is fine).
_SKIPPED_METHODS = (
    "execute_fields",
    "execute_field",
    "complete_value",
    "complete_leaf_value",
    "complete_list_item_value",
    "complete_iterable_value",
    "collect_and_execute_subfields",
    "execute_collected_subfields",
    "collect_subfields",
)
_MAX_GLOBAL_PLANS = 4096
# ponytail: the has-plan walk stops after this many field sites and assumes plans exist, so
# a huge operation keeps the hook (correct, slower); raise it if real operations hit it.
_MAX_WALK_STEPS = 10_000

# The three caches below have identity keys and structural keys. An identity key is the node ids
# of the field site (or of the operation) and the ids of the document's fragment definitions: it
# only matches the very nodes a plan was built from. A structural key, available when the nodes
# carry their location (a document parsed from text), is the source text plus the nodes' offsets,
# so that a document parsed again from the same text finds the entry too. Equal text and offsets
# do not make equal ASTs (``concat_ast`` of other fragment documents, a ``graphql.visit`` edit that
# keeps ``loc``), so every structural hit is verified: the executed operation and fragment
# definitions must ``==`` the ones the entry was built from (graphql-core's ``Node.__eq__`` is
# structural and compares every key, ``loc`` included). A failed check builds from the executed
# nodes and stores under identity keys only; the structural entry is never replaced. Nodes without
# a location (``no_location=True``, programmatic ASTs, nodes of several sources) only have
# identity keys. An entry keeps its builder alive, so that ids stay stable.
# What a cache entry was built from: an operation and the fragment definitions of its document.
_Builder = tuple[Node, Mapping[str, FragmentDefinitionNode]]
# (id(operation), *ids of fragments) or (body, start, end) -> (operation, is_static, builder).
_static_cache: dict[Any, tuple[Node, bool, _Builder]] = {}
# (id(schema), native resolvers, (id(operation), *ids of fragments)) or (id(schema), native
# resolvers, body, start, end) -> (schema, builder, has_plan).
_plan_analysis: dict[tuple[Any, ...], tuple[GraphQLSchema, _Builder, bool]] = {}
# (id(type), native resolvers, ids of fragments, *ids of field nodes) or (id(type), native
# resolvers, body, *offsets) -> (keepalive, plan or None, builder). The keepalive holds the nodes
# the plan was built from.
# ponytail: cleared wholesale past _MAX_GLOBAL_PLANS entries, use an LRU if documents churn.
_global_plans: dict[tuple[Any, ...], tuple[tuple[object, ...], Any, _Builder]] = {}


def _structural_key(nodes: tuple[Node, ...]) -> tuple[Any, ...] | None:
    """Key field nodes by the text they were parsed from and their offsets in it.

    Args:
        nodes: The field nodes of one field site.

    Returns:
        ``(source body, (start, end), ...)``, or None when a node has no location or the nodes
        come from different sources, so that only node identity can tell them apart.
    """
    first = nodes[0].loc
    if first is None:
        return None
    source = first.source
    offsets = []
    for node in nodes:
        loc = node.loc
        if loc is None or loc.source is not source:
            return None
        offsets.append((loc.start, loc.end))
    return (source.body, *offsets)


def _document_key(
    operation: Node, fragments: Mapping[str, FragmentDefinitionNode]
) -> tuple[str, int, int] | None:
    """Key an operation by the text of its document and its offsets in it.

    Args:
        operation: The operation being executed.
        fragments: The fragment definitions of its document.

    Returns:
        ``(source body, start, end)``, or None when the operation or a fragment has no location
        or they come from different sources (``concat_ast``).
    """
    loc = operation.loc
    if loc is None:
        return None
    for fragment in fragments.values():
        other = fragment.loc
        if other is None or other.source is not loc.source:
            return None
    return (loc.source.body, loc.start, loc.end)


class _Rebinder:
    """Translate the field nodes a shared plan was built from into the executed document's.

    A plan found through a structural key was built from another document object, verified equal
    to the executed one. Its field-details lists hold that document's nodes, which must never reach
    graphql-core (``info.field_nodes``, error nodes): the walk asks ``translate`` for the
    counterpart in the document being executed. Equal documents have the same shape, so the
    mapping is built by walking both in lockstep, on first need, and every translation is kept for
    the execution.
    """

    __slots__ = ("_builder", "_current", "_map", "_memo")

    def __init__(self, builder: _Builder, current: _Builder) -> None:
        """Remember the two documents, which must be equal.

        Args:
            builder: The operation and fragments the plan was built from.
            current: The operation and fragments being executed.
        """
        self._builder = builder
        self._current = current
        self._map: dict[int, FieldNode] | None = None
        self._memo: dict[int, tuple[FieldDetailsList, tuple[FieldNode, ...]]] = {}

    def _build_map(self) -> dict[int, FieldNode]:
        """Map ``id()`` of every field node of the builder's document to its counterpart."""
        (old_operation, old_fragments), (operation, fragments) = self._builder, self._current
        found: dict[int, FieldNode] = {}
        stack: list[tuple[Node, Node]] = [(old_operation, operation)]
        stack.extend((old, fragments[name]) for name, old in old_fragments.items())
        while stack:
            old, new = stack.pop()
            if isinstance(old, FieldNode):
                found[id(old)] = new  # type: ignore[assignment]
            for key in old.keys:
                value, other = getattr(old, key, None), getattr(new, key)
                if isinstance(value, Node):
                    stack.append((value, other))
                elif isinstance(value, (list, tuple)):
                    stack.extend(
                        (v, o) for v, o in zip(value, other, strict=True) if isinstance(v, Node)
                    )
        return found

    def translate(self, old: FieldDetailsList) -> tuple[FieldDetailsList, tuple[FieldNode, ...]]:
        """Return the field-details list and nodes of a field in the executed document.

        Args:
            old: A field-details list of the plan (plain fields: no defer usage, no fragment
                variables, or the plan would not exist).

        Returns:
            The list of the same field in the executed document, and its field nodes.

        Raises:
            RuntimeError: If the plan has a node the builder's document does not (an internal
                error: plans are built from the nodes of their builder).
        """
        hit = self._memo.get(id(old))
        if hit is not None:
            return hit
        found = self._map
        if found is None:
            found = self._map = self._build_map()
        try:
            fdl = [FieldDetails(found[id(d.node)], None, None) for d in old]
        except KeyError:
            raise RuntimeError(
                "graphql_core_speedups: a cached plan has a field its document lacks"
            ) from None
        hit = self._memo[id(old)] = (fdl, tuple(d.node for d in fdl))
        return hit


def _is_static(node: Node, ignore_own_directives: bool = False) -> bool:
    """Tell whether a subtree has no directives and no fragment variable definitions.

    Args:
        node: The AST node to scan.
        ignore_own_directives: Skip the directives attached to ``node`` itself.

    Returns:
        True if the subtree contains neither.
    """
    stack: list[Node] = [node]
    while stack:
        current = stack.pop()
        if isinstance(current, DirectiveNode):
            return False
        if isinstance(current, FragmentDefinitionNode) and current.variable_definitions:
            return False
        for key in current.keys:
            if ignore_own_directives and current is node and key == "directives":
                continue
            value = getattr(current, key, None)
            if isinstance(value, Node):
                stack.append(value)
            elif isinstance(value, (list, tuple)):
                stack.extend(v for v in value if isinstance(v, Node))
    return True


_HOOKS = ("complete_object_value", "complete_list_value")
# Per-class caches live in each class's own ``__dict__`` (not inherited), so they are freed with
# the class: frameworks may build an executor class per request (django-graphex's cost checker).
_OVERRIDES_ATTR = "_graphql_speedups_overrides_"
_FALLBACK_ATTR = "_graphql_speedups_fallback_"
_MISSING = object()


def _cached(cls: type, name: str) -> Any:
    """Return the value ``cls`` itself caches under ``name``, or ``_MISSING``."""
    return vars(cls).get(name, _MISSING)


def _cache(cls: type, name: str, value: Any) -> Any:
    """Cache ``value`` on ``cls`` itself, when its metaclass allows it, and return it."""
    # ponytail: a class whose metaclass refuses attributes is recomputed on every call.
    with contextlib.suppress(AttributeError, TypeError):
        type.__setattr__(cls, name, value)
    return value


def _overrides_skipped(cls: type) -> bool:
    """Tell whether an executor class overrides a method the native path skips.

    Args:
        cls: The executor class.

    Returns:
        True if any of ``_SKIPPED_METHODS`` differs from ``IncrementalExecutor``'s, or if a
        base class behind ``FastExecutor`` overrides one of the two hooks (the native path
        would bypass it).
    """
    cached = _cached(cls, _OVERRIDES_ATTR)
    if cached is not _MISSING:
        return bool(cached)
    return bool(
        _cache(
            cls,
            _OVERRIDES_ATTR,
            any(getattr(cls, n) is not getattr(IncrementalExecutor, n) for n in _SKIPPED_METHODS)
            or any(
                getattr(super(FastExecutor, cls), n) is not getattr(IncrementalExecutor, n)
                for n in _HOOKS
            ),
        )
    )


def _fallback_class(cls: type) -> type | None:
    """Return the class an executor of ``cls`` becomes when it cannot use the native path.

    Args:
        cls: The executor class, ``FastExecutor`` or a subclass.

    Returns:
        A cached subclass of ``cls`` whose hooks are the next implementations behind
        ``FastExecutor``, ``cls`` itself when it is already one, or None when ``cls``
        overrides a hook itself or cannot be subclassed, so it keeps the hook.
    """
    cached = _cached(cls, _FALLBACK_ATTR)
    if cached is not _MISSING:
        return cast("type | None", cached)
    derived: type | None
    if any(getattr(cls, n) is not getattr(FastExecutor, n) for n in _HOOKS):
        derived = None
    else:
        namespace: dict[str, Any] = {n: getattr(super(FastExecutor, cls), n) for n in _HOOKS}
        namespace["__doc__"] = f"``{cls.__name__}`` completing values without the native hooks."
        try:
            # ponytail: the user's __init_subclass__ runs for this derived class too.
            derived = type(cls)(f"_Fallback{cls.__name__}", (cls,), namespace)
        except TypeError:
            derived = None  # for example an __init_subclass__ needing kwargs
    if derived is not None:
        # The derived class is its own fallback; the cycle cls <-> derived is collected with cls.
        _cache(derived, _FALLBACK_ATTR, derived)
    return cast("type | None", _cache(cls, _FALLBACK_ATTR, derived))


class FastExecutor(IncrementalExecutor):
    """An ``IncrementalExecutor`` that completes plain subtrees natively.

    The native walk completes the hot path itself and calls graphql-core's own methods, with
    the value already read, for every cold path (errors, nulls in non-null slots, other
    iterables, scalars off their fast path), so results, errors, paths and null propagation
    are those of the stock executor and nothing is read twice. The walk reads the plain fields
    itself and calls a custom resolver itself, as ``execute_field`` does: it builds the
    resolve info with ``build_resolve_info``, coerces the arguments with graphql-core's
    ``get_argument_values`` (once per field node when they cannot change), calls
    ``resolver(source, info, **args)`` and completes the result in the walk. Only a field whose
    type it cannot complete (an interface or a union) goes to ``execute_field``.

    Two promises make more of a framework's schema native. A resolver carrying
    ``__graphql_speedups__ = ("attr", name, mode)``, where ``mode`` is ``"dict_or_getattr_none"``
    (``root.get(name)`` for a ``dict``, else ``getattr(root, name, None)``) or
    ``"getattr_strict"`` (``getattr(root, name)``), is read natively and never called; a callable
    value is returned as is. An object type's ``is_type_of`` is called natively, once per
    object, before any field is read, with the info of the enclosing field; a falsy answer is
    graphql-core's invalid-return-type error and an awaitable answer is awaited first. Both are
    read when a plan is built, so a schema must not be mutated once it has been executed.

    Async execution is native too: an object or list whose slots hold awaitables returns an
    awaitable that fills them in, as graphql-core's ``execute_fields`` does. That needs an
    ``is_awaitable`` that is the ``execute_sync`` sentinel, graphql-core's own, or a hook marked
    ``__graphql_speedups__ = ("is_awaitable", "builtins_not_awaitable")``, which promises to
    be False for exact ``str``, ``int``, ``float``, ``bool``, ``None``, ``list``, ``dict`` and
    ``tuple`` values (the walk never asks about those).

    The native path hooks ``complete_object_value`` and ``complete_list_value``. An executor
    that cannot use it (an unmarked ``is_awaitable``, middleware, custom field resolver, abort
    signal, non-static document, a class overriding a method the native path skips) or whose
    operation has no native plan anywhere is turned into a
    derived fallback class, whose hooks are graphql-core's own (or the next ones in the MRO
    behind ``FastExecutor``), so it pays no override cost. Subclasses are swapped too, unless
    they override a hook themselves: such a subclass keeps the hook, because its override
    must not be bypassed, and the hook then checks ``_fast`` itself.
    """

    # ponytail: benchmarking switch; False reproduces 0.2.0's delegation of custom resolvers to
    # execute_field, for same-process A/B runs (bench/native_resolvers_ab.py).
    _native_resolvers = True

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """Build the executor and decide once whether the native path may be used.

        Args:
            *args: Passed to ``IncrementalExecutor``.
            **kwargs: Passed to ``IncrementalExecutor``.
        """
        super().__init__(*args, **kwargs)
        # Shared with sub-executors, which are shallow copies.
        self._plans: dict[tuple[int, int], tuple[FieldDetailsList, Any, Any]] = {}
        # The executed document, as cache entries record the document they were built from, and
        # the ids of its fragment definitions, which identity keys include.
        self._builder: _Builder = (self.operation, self.fragment_definitions)
        fragments = self.fragment_definitions
        self._fragment_ids = tuple(map(id, fragments.values())) if fragments else ()
        # The identity key of the document, built once: the operation and its fragments.
        self._ident = (id(self.operation), *self._fragment_ids)
        # id(builder) -> (builder, rebinder or None): whether the executed document equals a
        # builder's, answered once per execution. Shared with sub-executors.
        self._reuse_memo: dict[int, tuple[_Builder, _Rebinder | None]] = {}
        # The graphql-core internals the classification needs exist only with the native path.
        self._aw = _awaitable_mode(self.is_awaitable) if _native is not None else _UNSUPPORTED
        self._fast = (
            _native is not None
            and self._aw is not _UNSUPPORTED
            and (self.middleware_manager is None or not self.middleware_manager.middlewares)
            and not _overrides_skipped(type(self))
            and self.field_resolver is default_field_resolver
            and self.abort_signal is None
            and self._document_is_static()
        )
        if not (self._fast and self._has_plan()):
            fallback = _fallback_class(type(self))
            if fallback is not None:
                # Sub-executors are copies, which keep the class; binding methods on the
                # instance would carry the parent's bound method into them.
                self.__class__ = fallback

    def _reusable(self, builder: _Builder) -> _Rebinder | None:
        """Tell whether the executed document equals the one a structural cache entry came from.

        Args:
            builder: The operation and fragment definitions the entry was built from.

        Returns:
            The rebinder that maps the entry's nodes to the executed document's, or None when
            the documents differ (the entry must not be used).
        """
        memo = self._reuse_memo
        hit = memo.get(id(builder))
        if hit is None:
            try:
                same = self.operation == builder[0] and self.fragment_definitions == builder[1]
            except RecursionError:
                same = False
            hit = memo[id(builder)] = (builder, _Rebinder(builder, self._builder) if same else None)
        return hit[1]

    def _document_is_static(self) -> bool:
        """Check, once per document, that no directive or fragment variable can change the plan.

        Returns:
            True if variables cannot change which fields are collected.
        """
        operation, fragments = self.operation, self.fragment_definitions
        key = self._ident
        cached = _static_cache.get(key)
        if cached is not None:
            return cached[1]
        shared = _document_key(operation, fragments)
        cached = None if shared is None else _static_cache.get(shared)
        if cached is not None and self._reusable(cached[2]) is not None:
            return cached[1]
        if len(_static_cache) >= _MAX_GLOBAL_PLANS:
            _static_cache.clear()  # ponytail: same wholesale bound as _global_plans
        # graphql-core reads operation directives only for error propagation, never for collection.
        result = _is_static(operation, ignore_own_directives=True) and all(
            _is_static(f) for f in fragments.values()
        )
        _static_cache[key] = entry = (operation, result, self._builder)
        if shared is not None and cached is None:
            _static_cache[shared] = entry
        return result

    def _has_plan(self) -> bool:
        """Tell whether any field site of the operation can have a native plan.

        Walks the operation once per ``(schema, operation)`` (per text and offsets for a document
        with locations, so a freshly parsed one is not walked again): root fields through
        ``collect_fields``, sub-fields through the module-level ``collect_subfields`` (not
        the executor's memo, which keeps the field lists alive). A site counts when the
        field's own type or any candidate object type (every possible type of an abstract
        type) has a plan; otherwise its sub-fields are walked. Past ``_MAX_WALK_STEPS``
        sites it assumes there is one.

        Returns:
            True if a native plan may exist somewhere in the operation.
        """
        key = (id(self.schema), self._native_resolvers, self._ident)
        cached = _plan_analysis.get(key)
        if cached is not None:
            return cached[2]
        document = _document_key(self.operation, self.fragment_definitions)
        shared_key = (
            None if document is None else (id(self.schema), self._native_resolvers, *document)
        )
        cached = None if shared_key is None else _plan_analysis.get(shared_key)
        if cached is not None and self._reusable(cached[1]) is not None:
            return cached[2]
        try:
            found = self._walk_for_plan()
        except RecursionError:
            found = None
        # Outside the except block, or the error would keep the frames of the recursion alive.
        if found is None:
            found = True  # too deeply nested: let graphql-core report it, keep the hook
        if len(_plan_analysis) >= _MAX_GLOBAL_PLANS:
            _plan_analysis.clear()  # ponytail: same wholesale bound as _global_plans
        _plan_analysis[key] = entry = (self.schema, self._builder, found)
        if shared_key is not None and cached is None:
            _plan_analysis[shared_key] = entry
        return found

    def _walk_for_plan(self) -> bool:
        """Walk the operation and tell whether any field site can have a native plan."""
        schema, fragments, variables = self.schema, self.fragments, self.variable_values
        root_type = schema.get_root_type(self.operation.operation)
        found = root_type is None
        stack: list[tuple[Any, Any]] = []
        if root_type is not None:
            grouped = collect_fields(
                schema, fragments, variables, root_type, self.operation, self.hide_suggestions
            ).grouped_field_set
            stack.append((root_type, grouped))
        seen: set[tuple[int, ...]] = set()
        while stack and not found:
            parent, grouped = stack.pop()
            for group in grouped.values():
                site = (id(parent), *(id(d.node) for d in group))
                if site in seen:
                    continue
                seen.add(site)
                field_def = schema.get_field(parent, group[0].node.name.value)
                if field_def is None:
                    continue
                named = get_named_type(field_def.type)
                if is_leaf_type(named):
                    # ponytail: a list of leaves is a plan root too, but it alone does not keep
                    # the hook: introspection's enum lists would then make every object pay it.
                    # Count leaf lists here if large scalar lists under custom resolvers matter.
                    continue
                found = (
                    len(seen) > _MAX_WALK_STEPS
                    or self._build_plan(field_def.type, group) is not None
                )
                candidates = (
                    schema.get_possible_types(named) if is_abstract_type(named) else [named]
                )
                for candidate in () if found else candidates:
                    if self._build_plan(candidate, group) is not None:  # type: ignore[arg-type]
                        found = True
                        break
                    sub = collect_subfields(
                        schema,
                        fragments,
                        variables,
                        self.operation,
                        candidate,  # type: ignore[arg-type]
                        group,
                        self.hide_suggestions,
                    )
                    stack.append((candidate, sub.grouped_field_set))
                if found:
                    break
        return found

    def complete_object_value(
        self,
        return_type: GraphQLObjectType,
        field_details_list: FieldDetailsList,
        info: GraphQLResolveInfo[Any],
        path: Path,
        result: Any,
        position_context: DeliveryGroupMap | None,
    ) -> AwaitableOrValue[dict[str, Any]]:
        """Complete an object natively when a plan exists, else as graphql-core does.

        graphql-core has already handled exceptions, None and non-null by the time this
        runs. Runtime objects of interfaces and unions arrive here with their runtime type.
        The per-executor plan cache is inlined so that a hit costs no extra call.

        Args:
            return_type: The (runtime) object type.
            field_details_list: The merged field nodes of the field.
            info: The resolve info.
            path: The response path.
            result: The resolved value.
            position_context: The incremental delivery context, None outside defer/stream.

        Returns:
            The completed object.
        """
        if position_context is None and self._fast:
            entry = self._plans.get((id(return_type), id(field_details_list)))
            if entry is None:
                entry = self._plan_for(return_type, field_details_list)
            plan = entry[1]
            if plan is not None:
                completed = plan.complete(
                    result, self, info, path, field_details_list, self._aw, entry[2]
                )
                if completed is not ABORT:
                    return completed  # type: ignore[no-any-return]
        return _complete_object_value(
            self, return_type, field_details_list, info, path, result, position_context
        )

    def complete_list_value(
        self,
        return_type: GraphQLList[GraphQLOutputType],
        field_details_list: FieldDetailsList,
        info: GraphQLResolveInfo[Any],
        path: Path,
        result: Any,
        position_context: DeliveryGroupMap | None,
    ) -> AwaitableOrValue[list[Any]]:
        """Complete a list natively when a plan exists, else as graphql-core does.

        Same contract as ``complete_object_value``.

        Args:
            return_type: The list type.
            field_details_list: The merged field nodes of the field.
            info: The resolve info.
            path: The response path.
            result: The resolved value.
            position_context: The incremental delivery context, None outside defer/stream.

        Returns:
            The completed list.
        """
        if position_context is None and self._fast:
            entry = self._plans.get((id(return_type), id(field_details_list)))
            if entry is None:
                entry = self._plan_for(return_type, field_details_list)
            plan = entry[1]
            if plan is not None:
                completed = plan.complete(
                    result, self, info, path, field_details_list, self._aw, entry[2]
                )
                if completed is not ABORT:
                    return completed  # type: ignore[no-any-return]
        return _complete_list_value(
            self, return_type, field_details_list, info, path, result, position_context
        )

    def _plan_for(
        self, return_type: GraphQLOutputType, fdl: FieldDetailsList
    ) -> tuple[FieldDetailsList, Any, Any]:
        """Return the cache entry ``(fdl, plan or None, translate or None)`` of a field.

        The plan comes through the two-level cache. ``translate`` is None when the plan was
        built from the nodes being executed and the ``_Rebinder`` method that swaps in the
        current document's nodes when it was built from another document with the same text.
        """
        key = (id(return_type), id(fdl))
        entry = self._plans.get(key)
        if entry is not None:
            return entry
        nodes = tuple(d.node for d in fdl)
        gkey = (id(return_type), self._native_resolvers, self._fragment_ids, *map(id, nodes))
        shared = _global_plans.get(gkey)
        translate = None
        if shared is None:
            # Not built from these very nodes: from an equal document, or not at all.
            structural = _structural_key(nodes)
            skey = None if structural is None else (*gkey[:2], *structural)
            found = None if skey is None else _global_plans.get(skey)
            rebinder = None if found is None else self._reusable(found[2])
            if found is not None and rebinder is not None:
                shared = found
                if shared[1] is not None:
                    translate = rebinder.translate
            else:
                if len(_global_plans) >= _MAX_GLOBAL_PLANS:
                    _global_plans.clear()
                shared = ((return_type, nodes), self._build_plan(return_type, fdl), self._builder)
                _global_plans[gkey] = shared
                if skey is not None and found is None:  # never replace an entry that differs
                    _global_plans[skey] = shared
        # Keeping fdl alive stops its id from being reused during this execution.
        entry = self._plans[key] = (fdl, shared[1], translate)
        return entry

    def _build_plan(self, return_type: GraphQLOutputType, fdl: FieldDetailsList) -> Any:
        """Compile a plan, or return None when the subtree is not eligible."""
        unwrapped = return_type.of_type if is_non_null_type(return_type) else return_type
        if is_leaf_type(unwrapped):
            return None
        spec = self._spec(return_type, fdl)
        if spec is None or _native is None:
            return None
        return _native.Plan(spec, Undefined, Mapping, ABORT, _GLUE)

    def _spec(self, type_: GraphQLOutputType, fdl: FieldDetailsList) -> tuple[Any, ...] | None:
        """Describe a type and its selection as nested tuples, or None if not eligible.

        Every node carries its GraphQL type (``NonNull`` included), which the walk hands to
        graphql-core on cold paths.
        """
        nullable = not is_non_null_type(type_)
        named: Any = type_ if nullable else type_.of_type  # type: ignore[union-attr]
        if is_list_type(named):
            inner = self._spec(named.of_type, fdl)
            return None if inner is None else ("list", nullable, type_, inner)
        if is_object_type(named):
            return self._object_spec(named, nullable, type_, fdl)
        if is_scalar_type(named):
            # None: no fast path (custom scalar), completed by complete_leaf_value.
            return ("leaf", nullable, type_, named, _LEAF_KINDS.get(named.coerce_output_value))
        if is_enum_type(named):
            plain = (
                getattr(named.coerce_output_value, "__func__", None)
                is GraphQLEnumType.coerce_output_value
            )
            return ("leaf", nullable, type_, named, named._value_lookup if plain else None)
        return None

    def _object_spec(
        self,
        object_type: GraphQLObjectType,
        nullable: bool,
        type_: GraphQLOutputType,
        fdl: FieldDetailsList,
    ) -> tuple[Any, ...] | None:
        """Describe an object selection, or None if graphql-core should complete it all.

        A field with a custom resolver (or arguments) is called by the walk as
        ``resolver(source, info, **args)`` when its return type completes natively: its read is
        ``("call", resolver, args)`` with ``args`` None (no arguments), True (coerced on every
        call) or ``(cell, field_def.args, argument objects, their default values, their
        defaults, their names, their out names)``: the cell of the arguments that cannot change
        (see ``_args_are_static``) and the snapshot the walk checks them against. A field whose
        type has no native completion (an interface or a union) becomes a ``("delegate",)``
        node: the walk hands it to ``execute_field``, and so does every field of an executor
        class with ``_native_resolvers`` False. The walk also hands a called field to
        ``execute_field`` when it no longer is what the plan was built from, which it checks
        once per field and ``Plan.complete`` call: ``field_def.resolve`` must be the snapshot,
        and so must ``field_def.args`` (still empty for a field built without arguments; for
        cached ones the same map, keys and argument objects with their ``default_value``,
        ``default`` and ``out_name``); ``execute_field`` reads all of them live. A resolver
        marked
        ``__graphql_speedups__ = ("attr", name, mode)`` (see ``_read_marker``) is read natively
        and never called. The object type's ``is_type_of`` is snapshotted here, like ``resolve``:
        it is called at the top of the object's walk, and replacing it on a schema that already
        has plans is not seen (schemas must not be mutated once executed). The object is native
        when at least one field is natively readable or callable, or when no field needs
        delegating. Defer usages and fragment variables exclude the whole object:
        ``execute_field`` would run without the delivery context graphql-core passes for them.

        Each field is ``(response key, name, node, field definition, parent type, fdl, nodes,
        read)`` where ``read`` is None for the stock read, ``(mode, attribute name)`` for a
        marked attribute read or ``("call", resolver, args)``. The node is
        ``("object", nullable, type, fields, object type, is_type_of or None)``.
        """
        grouped, new_defer_usages, forbidden = self.collect_subfields(object_type, fdl)
        if new_defer_usages or forbidden:
            return None
        fields: list[tuple[Any, ...]] = []
        native = delegated = 0
        for response_name, group in grouped.items():
            if any(d.defer_usage or d.fragment_variable_values for d in group):
                return None
            name = group[0].node.name.value
            nodes = tuple(d.node for d in group)
            if name == "__typename":
                const = ("const", object_type.name)
                fields.append((response_name, name, const, None, object_type, group, nodes, None))
                continue
            field_def = self.schema.get_field(object_type, name)
            if field_def is None:
                return None
            sub = None
            read: tuple[Any, ...] | None = None
            # An explicit default_field_resolver (django-graphex compiles plain fields that
            # way) is what graphql-core runs for resolve=None too, so both are native.
            has_args = bool(field_def.args or group[0].node.arguments)
            if not field_def.args and not any(d.node.arguments for d in group):
                stock = field_def.resolve in (None, default_field_resolver)
                read = None if stock else _read_marker(field_def.resolve)
                if stock or read is not None:
                    sub = self._spec(field_def.type, group)
            if (
                sub is None
                and self._native_resolvers
                and field_def.resolve not in (None, default_field_resolver)
                and callable(field_def.resolve)
            ):
                # A custom resolver is called natively; abstract or ineligible return types
                # keep going through execute_field.
                sub = self._spec(field_def.type, group)
                if sub is not None:
                    args: tuple[Any, ...] | bool | None = None
                    if has_args:
                        if _args_are_static(field_def, group[0].node):
                            # The cell of the cached dict, and what it is valid for.
                            live = tuple(field_def.args.values())
                            args = (
                                [],
                                field_def.args,
                                live,
                                tuple(a.default_value for a in live),
                                tuple(a.default for a in live),
                                tuple(field_def.args),
                                tuple(a.out_name for a in live),
                            )
                        else:
                            args = True
                    read = ("call", field_def.resolve, args)
            if sub is None:
                sub = _DELEGATE
                delegated += 1
            else:
                native += 1
            fields.append((response_name, name, sub, field_def, object_type, group, nodes, read))
        if delegated and not native:
            return None  # nothing to read natively: graphql-core completes it with no walk
        return (
            "object",
            nullable,
            type_,
            tuple(fields),
            object_type,
            object_type.is_type_of or None,
        )


class _FallbackExecutor(FastExecutor):
    """A ``FastExecutor`` that cannot use the native path, with graphql-core's own methods."""

    complete_object_value = _complete_object_value
    complete_list_value = _complete_list_value


_cache(FastExecutor, _FALLBACK_ATTR, _FallbackExecutor)
_cache(_FallbackExecutor, _FALLBACK_ATTR, _FallbackExecutor)
