//! The native walk: completes a resolved value against a plan, calling graphql-core itself for
//! everything that is not the hot path.

use graphql_core_speedups_core::is_graphql_int;
use pyo3::exceptions::{PyAttributeError, PyException, PyTypeError};
use pyo3::intern;
use pyo3::prelude::*;
use pyo3::types::{PyBool, PyDict, PyFloat, PyInt, PyList, PySlice, PyString, PyTuple, PyType};

use crate::Plan;
use crate::spec::{Args, Cached, Fast, Field, Kind, Leaf, Node, Object, Read};

type Obj<'py> = Bound<'py, PyAny>;

/// `inspect.CO_ITERABLE_COROUTINE`, the code flag of generator-based coroutines.
const CO_ITERABLE_COROUTINE: i64 = 0x100;

/// The Python helpers the walk calls to build awaitables, passed to `Plan` once.
pub(crate) struct Glue {
    /// `(results, keys)`: await the pending slots of an object or list, like `get_results`.
    pub(crate) pending: Py<PyAny>,
    /// `(executor, awaitable, type, fdl, path)`: await a completion, handling its error.
    pub(crate) completed: Py<PyAny>,
    /// `(executor, pending, remaining)`: settle awaitables in the background after an error.
    pub(crate) settle: Py<PyAny>,
    /// `types.GeneratorType`, for graphql-core's generator-based coroutine rule.
    pub(crate) generator: Py<PyAny>,
    /// `(type, source, fdl)`: graphql-core's `invalid_return_type_error`, for a rejected value.
    pub(crate) type_error: Py<PyAny>,
    /// `(executor, awaitable, type, fdl, path, source)`: await an asynchronous `is_type_of`,
    /// then complete the object, like the async branch of `complete_object_value`.
    pub(crate) after_type_of: Py<PyAny>,
    /// `(executor, field_def, fdl)`: coerce a field's arguments, like `execute_field` does.
    pub(crate) coerce_args: Py<PyAny>,
}

/// What the walk learns about the source of an object, each fact computed on first use.
struct Source<'py> {
    /// The source when it is an exact `dict`.
    as_dict: Option<Bound<'py, PyDict>>,
    /// `isinstance(source, Mapping)`, for the stock read.
    is_map: Option<PyResult<bool>>,
    /// `isinstance(source, dict)`, for the marked `dict_or_getattr_none` read.
    is_dict: Option<PyResult<bool>>,
}

/// How the walk tells whether a value is awaitable, fixed per executor at run time.
pub(crate) enum Aw<'py> {
    /// The executor assumes nothing is awaitable (`execute_sync`): no check at all.
    Never,
    /// graphql-core's own `is_awaitable`, implemented natively.
    Default,
    /// A hook marked as never reporting exact builtins as awaitable; it is called for the rest.
    Hook(Obj<'py>),
}

impl<'py> Aw<'py> {
    /// Read the mode `FastExecutor` passes: `None`, `True` or the marked hook.
    pub(crate) fn from_py(aw: &Obj<'py>) -> Self {
        if aw.is_none() {
            Aw::Never
        } else if aw.is_exact_instance_of::<PyBool>() {
            Aw::Default
        } else {
            Aw::Hook(aw.clone())
        }
    }
}

/// A completed value, or an awaitable that will produce it.
pub(crate) enum Slot<'py> {
    Ready(Obj<'py>),
    Pending(Obj<'py>),
}

impl<'py> Slot<'py> {
    /// The value or the awaitable, whichever it is.
    pub(crate) fn into_inner(self) -> Obj<'py> {
        match self {
            Slot::Ready(v) | Slot::Pending(v) => v,
        }
    }
}

/// One step of the response path below the root field.
#[derive(Clone, Copy)]
enum Seg<'a> {
    /// A selected field of an object.
    Field(&'a Field),
    /// An index in a list.
    Item(usize),
}

/// State carried through one `complete` call.
///
/// The response path is kept as a stack of segments and only turned into graphql-core `Path`
/// objects (and `ResolveInfo`) on cold paths, starting from the root field's path.
pub(crate) struct Walk<'a, 'py> {
    py: Python<'py>,
    undefined: &'a Py<PyAny>,
    mapping: &'a Py<PyAny>,
    glue: &'a Glue,
    aw: Aw<'py>,
    executor: &'a Obj<'py>,
    /// Resolve info, path and field-details list of the root field.
    root_info: &'a Obj<'py>,
    root_path: &'a Obj<'py>,
    root_fdl: &'a Obj<'py>,
    /// `Plan.complete`'s `translate`: set when the plan was built from another document.
    translate: Option<&'a Obj<'py>>,
    segs: Vec<Seg<'a>>,
    /// `ResolveInfo` built so far for the `Field` segments, by stack index.
    infos: Vec<(usize, Obj<'py>)>,
    /// Per called field (by `Field::slot`): 0 not checked yet, 1 current, 2 stale. See `stale`.
    freshness: Vec<u8>,
    /// How many called fields the plan has.
    calls: usize,
    /// `isinstance(source, Mapping)` answers, by exact type; see `is_mapping`.
    mapping_cache: Vec<(Py<PyType>, bool)>,
    /// The executor's bound `complete_leaf_value`, fetched on first use.
    leaf_fn: Option<Obj<'py>>,
    /// The executor's bound `execute_field`, fetched on first use.
    execute_field_fn: Option<Obj<'py>>,
}

impl<'a, 'py> Walk<'a, 'py> {
    pub(crate) fn new(
        plan: &'a Plan,
        aw: Aw<'py>,
        executor: &'a Obj<'py>,
        info: &'a Obj<'py>,
        path: &'a Obj<'py>,
        fdl: &'a Obj<'py>,
        translate: Option<&'a Obj<'py>>,
    ) -> Self {
        Self {
            py: executor.py(),
            undefined: &plan.undefined,
            mapping: &plan.mapping,
            glue: &plan.glue,
            aw,
            executor,
            root_info: info,
            root_path: path,
            root_fdl: fdl,
            translate,
            segs: Vec::new(),
            infos: Vec::new(),
            freshness: Vec::new(),
            calls: plan.calls,
            mapping_cache: Vec::new(),
            leaf_fn: None,
            execute_field_fn: None,
        }
    }

    /// Complete `value` for `node`, in the order graphql-core's `complete_value` checks.
    ///
    /// An `Err` is an exception for the nearest field or item boundary (or, for anything but an
    /// `Exception`, for the caller). The root node never needs `delegate`: graphql-core handles
    /// exceptions and `None` before it reaches the hooks, and a root list is an exact list.
    /// The result is `Pending` when an object or list below has awaitable slots.
    pub(crate) fn complete(&mut self, node: &'a Node, value: &Obj<'py>) -> PyResult<Slot<'py>> {
        let py = self.py;
        match &node.kind {
            Kind::Const(s) => return Ok(Slot::Ready(s.bind(py).clone().into_any())),
            // Exact str/int/float/bool are never exceptions or null: skip those checks.
            Kind::Leaf {
                fast: Fast::Builtin(leaf),
                ..
            } => {
                if let Some(done) = leaf_fast(*leaf, value)? {
                    return Ok(Slot::Ready(done));
                }
            }
            _ => {}
        }
        if value.is_instance_of::<PyException>() {
            return self.delegate(node, value);
        }
        if value.is_none() || value.is(self.undefined) {
            return if node.nullable {
                Ok(Slot::Ready(py.None().into_bound(py)))
            } else {
                self.delegate(node, value)
            };
        }
        match &node.kind {
            Kind::List(inner) => self.list(node, inner, value),
            Kind::Object(object) => self.object(object, value),
            Kind::Leaf { named, fast } => {
                if let Fast::Enum(lookup) = fast {
                    match lookup.bind(py).get_item(value) {
                        Ok(Some(name)) => return Ok(Slot::Ready(name)),
                        // A miss or an unhashable value: graphql-core's own lookup decides.
                        Ok(None) => {}
                        Err(e) if e.is_instance_of::<PyTypeError>(py) => {}
                        Err(e) => return Err(e),
                    }
                }
                let done = self.complete_leaf(named.bind(py), value)?;
                self.slot(done)
            }
            Kind::Const(_) | Kind::Delegate => unreachable!("handled by `object`"),
        }
    }

    /// `executor.complete_leaf_value(named, value)`.
    fn complete_leaf(&mut self, named: &Obj<'py>, value: &Obj<'py>) -> PyResult<Obj<'py>> {
        if self.leaf_fn.is_none() {
            self.leaf_fn = Some(self.executor.getattr("complete_leaf_value")?);
        }
        self.leaf_fn
            .as_ref()
            .expect("set above")
            .call1((named, value))
    }

    /// Hand an anomaly to `executor.complete_value` with the value already read, the node's
    /// GraphQL type, and the info, field-details list and path of the nearest enclosing field.
    fn delegate(&mut self, node: &Node, value: &Obj<'py>) -> PyResult<Slot<'py>> {
        let py = self.py;
        let info = self.info()?;
        let path = self.path_of(self.segs.len())?;
        let done = self.executor.call_method1(
            "complete_value",
            (
                node.gql_type.bind(py),
                self.fdl()?,
                info,
                path,
                value,
                py.None(),
            ),
        )?;
        self.slot(done)
    }

    /// Classify a value a graphql-core method returned: `Pending` if it is awaitable.
    fn slot(&self, value: Obj<'py>) -> PyResult<Slot<'py>> {
        Ok(if self.is_aw(&value)? {
            Slot::Pending(value)
        } else {
            Slot::Ready(value)
        })
    }

    /// Tell whether `value` is awaitable the way the executor's `is_awaitable` would. Exact
    /// builtins never are, so they skip the check; under `Aw::Never` nothing is checked.
    fn is_aw(&self, value: &Obj<'py>) -> PyResult<bool> {
        let hook = match &self.aw {
            Aw::Never => return Ok(false),
            Aw::Default => None,
            Aw::Hook(hook) => Some(hook),
        };
        if value.is_exact_instance_of::<PyString>()
            || value.is_exact_instance_of::<PyDict>()
            || value.is_exact_instance_of::<PyInt>()
            || value.is_exact_instance_of::<PyList>()
            || value.is_none()
            || value.is_exact_instance_of::<PyBool>()
            || value.is_exact_instance_of::<PyFloat>()
            || value.is_exact_instance_of::<PyTuple>()
        {
            return Ok(false);
        }
        match hook {
            Some(hook) => hook.call1((value,))?.is_truthy(),
            None => self.default_is_awaitable(value),
        }
    }

    /// graphql-core's `is_awaitable`: an `__await__` attribute (read on the instance, so a
    /// `__getattr__` answers too) or a generator-based coroutine.
    fn default_is_awaitable(&self, value: &Obj<'py>) -> PyResult<bool> {
        if value.hasattr(intern!(self.py, "__await__"))? {
            return Ok(true);
        }
        if value.get_type().is(self.glue.generator.bind(self.py)) {
            let flags: i64 = value.getattr("gi_code")?.getattr("co_flags")?.extract()?;
            return Ok(flags & CO_ITERABLE_COROUTINE != 0);
        }
        Ok(false)
    }

    /// Wrap a `Pending` completion so that its error is handled for the field or item at the
    /// top of the segments, as `await_completed` does in `execute_field`.
    fn wrap(&mut self, slot: Slot<'py>, gql_type: &Py<PyAny>) -> PyResult<Slot<'py>> {
        let Slot::Pending(awaitable) = slot else {
            return Ok(slot);
        };
        let path = self.path_of(self.segs.len())?;
        let wrapped = self.glue.completed.bind(self.py).call1((
            self.executor,
            awaitable,
            gql_type.bind(self.py),
            self.fdl()?,
            path,
        ))?;
        Ok(Slot::Pending(wrapped))
    }

    /// The completed parent, or the awaitable of its pending `slots` (keys of an object,
    /// indices of a list) when there are any.
    fn finish<T>(&self, out: Obj<'py>, slots: Vec<T>) -> PyResult<Slot<'py>>
    where
        T: IntoPyObject<'py>,
    {
        if slots.is_empty() {
            return Ok(Slot::Ready(out));
        }
        let slots = PyList::new(self.py, slots)?;
        let awaitable = self.glue.pending.bind(self.py).call1((out, slots))?;
        Ok(Slot::Pending(awaitable))
    }

    /// After an `Exception` below a parent with pending slots, settle them (and, for a list,
    /// the awaitables among the `remaining` items) in the background, as graphql-core does
    /// before it re-raises. Anything that is not an `Exception` just propagates.
    fn settle(&self, err: &PyErr, pending: Vec<Obj<'py>>, remaining: Option<Obj<'py>>) {
        let py = self.py;
        if matches!(self.aw, Aw::Never) || !err.is_instance_of::<PyException>(py) {
            return;
        }
        if pending.is_empty() && remaining.is_none() {
            return;
        }
        let Ok(pending) = PyList::new(py, pending) else {
            return;
        };
        let remaining = remaining.unwrap_or_else(|| PyTuple::empty(py).into_any());
        // A failure here must not replace the error being propagated.
        let _ = self
            .glue
            .settle
            .bind(py)
            .call1((self.executor, pending, remaining));
    }

    fn list(&mut self, node: &'a Node, inner: &'a Node, value: &Obj<'py>) -> PyResult<Slot<'py>> {
        let py = self.py;
        let out = PyList::empty(py);
        let mut slots = Vec::new();
        if let Ok(list) = value.cast_exact::<PyList>() {
            // Python's list iterator re-reads the length on every step, so items appended while
            // the list is completed (by a delegated resolver, say) are completed too.
            let list = list.clone();
            let mut index = 0;
            let live = std::iter::from_fn(move || {
                let item = (index < list.len())
                    .then(|| list.get_item(index).ok())
                    .flatten();
                index += 1;
                item
            });
            self.items(inner, live, value, &out, &mut slots)?;
        } else if let Ok(tuple) = value.cast_exact::<PyTuple>() {
            self.items(inner, tuple.iter(), value, &out, &mut slots)?;
        } else {
            // Any other iterable: graphql-core completes the list, its items come back here.
            return self.delegate(node, value);
        }
        self.finish(out.into_any(), slots)
    }

    /// Complete the items of the exact list or tuple `container` into `out`, recording the
    /// indices of the pending ones in `slots`.
    fn items(
        &mut self,
        inner: &'a Node,
        items: impl Iterator<Item = Obj<'py>>,
        container: &Obj<'py>,
        out: &Bound<'py, PyList>,
        slots: &mut Vec<usize>,
    ) -> PyResult<()> {
        for (index, item) in items.enumerate() {
            match self.item(inner, index, &item) {
                Ok(Slot::Ready(done)) => out.append(done)?,
                Ok(Slot::Pending(awaitable)) => {
                    out.append(awaitable)?;
                    slots.push(index);
                }
                Err(err) => {
                    let py = self.py;
                    let tail = PySlice::new(py, (index + 1) as isize, isize::MAX, 1);
                    let remaining = container.get_item(tail).ok();
                    let pending = slots.iter().filter_map(|&i| out.get_item(i).ok()).collect();
                    self.settle(&err, pending, remaining);
                    return Err(err);
                }
            }
        }
        Ok(())
    }

    /// Complete one list item inside the item boundary of `complete_list_item_value`.
    fn item(&mut self, inner: &'a Node, index: usize, item: &Obj<'py>) -> PyResult<Slot<'py>> {
        let depth = self.segs.len();
        self.segs.push(Seg::Item(index));
        // An awaitable item is routed before the boundary, as `complete_iterable_value` does.
        if self.is_aw(item)? {
            let done = self.complete_awaitable_item(inner, item);
            self.unwind(depth);
            return done;
        }
        let done = match self
            .complete(inner, item)
            .and_then(|slot| self.wrap(slot, &inner.gql_type))
        {
            Ok(done) => done,
            Err(err) => {
                self.unwind(depth + 1);
                Slot::Ready(self.boundary(inner, err)?)
            }
        };
        self.unwind(depth);
        Ok(done)
    }

    /// `executor.complete_awaitable_list_item_value(item, ...)` for the item at the top of the
    /// segments: a coroutine that handles its own errors.
    fn complete_awaitable_item(&mut self, inner: &Node, item: &Obj<'py>) -> PyResult<Slot<'py>> {
        let py = self.py;
        let info = self.info()?;
        let path = self.path_of(self.segs.len())?;
        let awaitable = self.executor.call_method1(
            "complete_awaitable_list_item_value",
            (
                item,
                inner.gql_type.bind(py),
                self.fdl()?,
                info,
                path,
                py.None(),
            ),
        )?;
        Ok(Slot::Pending(awaitable))
    }

    /// Call the object type's `is_type_of(source, info)` with the enclosing field's info, as
    /// `complete_object_value` does before it reads anything.
    ///
    /// Returns `Some(Pending)` when the answer is awaitable: the coroutine awaits it, rejects a
    /// falsy result and then completes the object. A falsy synchronous answer is raised as
    /// graphql-core's invalid-return-type error, for the nearest field or item boundary.
    fn check_type(
        &mut self,
        object: &'a Object,
        is_type_of: &Obj<'py>,
        source: &Obj<'py>,
    ) -> PyResult<Option<Slot<'py>>> {
        let py = self.py;
        let info = self.info()?;
        let answer = is_type_of.call1((source, info))?;
        if self.is_aw(&answer)? {
            let path = self.path_of(self.segs.len())?;
            let awaitable = self.glue.after_type_of.bind(py).call1((
                self.executor,
                answer,
                object.object_type.bind(py),
                self.fdl()?,
                path,
                source,
            ))?;
            return Ok(Some(Slot::Pending(awaitable)));
        }
        if !answer.is_truthy()? {
            let error = self.glue.type_error.bind(py).call1((
                object.object_type.bind(py),
                source,
                self.fdl()?,
            ))?;
            return Err(PyErr::from_value(error));
        }
        Ok(None)
    }

    fn object(&mut self, object: &'a Object, source: &Obj<'py>) -> PyResult<Slot<'py>> {
        let py = self.py;
        if let Some(is_type_of) = &object.is_type_of
            && let Some(pending) = self.check_type(object, is_type_of.bind(py), source)?
        {
            return Ok(pending);
        }
        let mut src = Source {
            as_dict: source.cast_exact::<PyDict>().ok().cloned(),
            is_map: None,
            is_dict: None,
        };
        let out = PyDict::new(py);
        let mut slots: Vec<Bound<'py, PyString>> = Vec::new();
        for field in &object.fields {
            if let Kind::Const(s) = &field.node.kind {
                out.set_item(field.key.bind(py), s.bind(py))?;
                continue;
            }
            // A called resolver is only called while the field still is what the plan was built
            // from; otherwise (or when that cannot be told) graphql-core resolves it.
            let delegated = matches!(field.node.kind, Kind::Delegate)
                || (matches!(field.read, Read::Call { .. }) && self.is_stale(field));
            let depth = self.segs.len();
            self.segs.push(Seg::Field(field));
            let done = if delegated {
                // `execute_field` handles its own errors; what it raises is already located
                // and goes to the parent untouched, as in `execute_fields`.
                let done = self.execute_field(field, source);
                self.unwind(depth);
                done.and_then(|done| self.slot(done))
            } else {
                // `execute_field` builds the info outside its `try`: a failure there is not a
                // field error, it goes to the parent untouched.
                let built = match field.read {
                    Read::Call { .. } => self.info().map(drop),
                    _ => Ok(()),
                };
                match built {
                    Err(err) => {
                        self.unwind(depth);
                        Err(err)
                    }
                    Ok(()) => match self.field(field, source, &mut src) {
                        Ok(done) => Ok(done),
                        Err(err) => {
                            self.unwind(depth + 1);
                            self.boundary(&field.node, err).map(Slot::Ready)
                        }
                    },
                }
            };
            self.unwind(depth);
            match done {
                Ok(Slot::Ready(done)) => out.set_item(field.key.bind(py), done)?,
                Ok(Slot::Pending(awaitable)) => {
                    out.set_item(field.key.bind(py), awaitable)?;
                    slots.push(field.key.bind(py).clone());
                }
                Err(err) => {
                    let pending = slots
                        .iter()
                        .filter_map(|key| out.get_item(key).ok().flatten())
                        .collect();
                    self.settle(&err, pending, None);
                    return Err(err);
                }
            }
        }
        self.finish(out.into_any(), slots)
    }

    /// `stale`, answered once per called field and walk: a walk is one `Plan.complete` call, the
    /// completion of one root field with everything below it.
    fn is_stale(&mut self, field: &Field) -> bool {
        if self.freshness.is_empty() {
            self.freshness = vec![0; self.calls];
        }
        match self.freshness[field.slot] {
            1 => false,
            2 => true,
            _ => {
                // Anything that cannot be told counts as stale: graphql-core then decides.
                let stale = self.stale(field).unwrap_or(true);
                self.freshness[field.slot] = if stale { 2 } else { 1 };
                stale
            }
        }
    }

    /// Tell whether a called resolver's field no longer is what the plan was built from.
    ///
    /// `execute_field` reads `field_def.resolve` and `field_def.args` on every call, so the plan
    /// may not outlive a change to them: the resolver must still be the very object the plan
    /// calls. A field built without arguments must still declare none (the node passes none: the
    /// document is the one the plan was built from). When the arguments were cached,
    /// `field_def.args` must be the same map with the same keys holding the same argument objects
    /// with the same `default_value`, `default` and `out_name` objects. Fields read natively
    /// without a call are never checked: a schema must not be mutated once executed.
    fn stale(&self, field: &Field) -> PyResult<bool> {
        let Read::Call { resolver, args } = &field.read else {
            return Ok(false);
        };
        let py = self.py;
        let field_def = field.field_def.bind(py);
        if !field_def
            .getattr(intern!(py, "resolve"))?
            .is(resolver.bind(py))
        {
            return Ok(true);
        }
        let live = field_def.getattr(intern!(py, "args"))?;
        let cached = match args {
            Args::None => return live.is_truthy(),
            Args::Coerce => return Ok(false),
            Args::Cached(cached) => cached,
        };
        if !live.is(cached.args.bind(py)) {
            return Ok(true);
        }
        let Ok(live) = live.cast::<PyDict>() else {
            return Ok(true);
        };
        if live.len() != cached.guards.len() {
            return Ok(true);
        }
        for ((key, arg), guard) in live.iter().zip(&cached.guards) {
            if !arg.is(guard.arg.bind(py))
                || !key.eq(guard.name.bind(py))?
                || !arg
                    .getattr(intern!(py, "default_value"))?
                    .is(guard.value.bind(py))
                || !arg
                    .getattr(intern!(py, "default"))?
                    .is(guard.default.bind(py))
                || !arg
                    .getattr(intern!(py, "out_name"))?
                    .is(guard.out_name.bind(py))
            {
                return Ok(true);
            }
        }
        Ok(false)
    }

    /// Resolve and complete a field with graphql-core's own `executor.execute_field`, called as
    /// `execute_fields` calls it. The field's segment is already pushed.
    fn execute_field(&mut self, field: &'a Field, source: &Obj<'py>) -> PyResult<Obj<'py>> {
        let py = self.py;
        let path = self.path_of(self.segs.len())?;
        let fdl = self.fdl_of(field)?;
        if self.execute_field_fn.is_none() {
            self.execute_field_fn = Some(self.executor.getattr("execute_field")?);
        }
        self.execute_field_fn.as_ref().expect("set above").call1((
            field.parent_type.bind(py),
            source,
            fdl,
            path,
            py.None(),
        ))
    }

    /// Read a field, then complete it: the body of the `try` in `execute_field`. The read is
    /// `default_field_resolver`'s for a stock field and the marked attribute read for a marked
    /// resolver. An awaitable read goes to `complete_awaitable_value`.
    fn field(
        &mut self,
        field: &'a Field,
        source: &Obj<'py>,
        src: &mut Source<'py>,
    ) -> PyResult<Slot<'py>> {
        let py = self.py;
        let value = match &field.read {
            Read::Stock => self.stock_read(field, source, src)?,
            Read::DictOrGetattrNone(attr) => {
                let attr = attr.bind(py);
                if let Some(dict) = &src.as_dict {
                    dict.get_item(attr)?
                        .unwrap_or_else(|| py.None().into_bound(py))
                } else {
                    if src.is_dict.is_none() {
                        let dict_type = py.get_type::<PyDict>();
                        src.is_dict = Some(source.is_instance(dict_type.as_any()));
                    }
                    match src.is_dict.as_ref().expect("set above") {
                        Err(err) => return Err(err.clone_ref(py)),
                        // A dict subclass: its own `get`, which may be overridden.
                        Ok(true) => source.call_method1("get", (attr,))?,
                        Ok(false) => match source.getattr(attr) {
                            Ok(v) => v,
                            Err(e) if e.is_instance_of::<PyAttributeError>(py) => {
                                py.None().into_bound(py)
                            }
                            Err(e) => return Err(e),
                        },
                    }
                }
            }
            Read::GetattrStrict(attr) => source.getattr(attr.bind(py))?,
            Read::Call { resolver, args } => {
                let info = self.info()?;
                let resolver = resolver.bind(py);
                match args {
                    Args::None => resolver.call1((source, info))?,
                    Args::Coerce => {
                        let coerced = self.coerce_args(field)?;
                        resolver.call((source, info), Some(&coerced))?
                    }
                    Args::Cached(Cached { cell, .. }) => {
                        let cell = cell.bind(py);
                        let coerced = match cell.get_item(0) {
                            Ok(cached) => cached.cast_into::<PyDict>()?,
                            Err(_) => {
                                let coerced = self.coerce_args(field)?;
                                // Another call may have filled the cell meanwhile: keep the first.
                                if cell.is_empty() {
                                    cell.append(&coerced)?;
                                }
                                coerced
                            }
                        };
                        resolver.call((source, info), Some(&coerced))?
                    }
                }
            }
        };
        if self.is_aw(&value)? {
            let info = self.info()?;
            let path = self.path_of(self.segs.len())?;
            let awaitable = self.executor.call_method1(
                "complete_awaitable_value",
                (
                    field.node.gql_type.bind(py),
                    self.fdl_of(field)?,
                    info,
                    path,
                    &value,
                    py.None(),
                ),
            )?;
            return Ok(Slot::Pending(awaitable));
        }
        let slot = self.complete(&field.node, &value)?;
        self.wrap(slot, &field.node.gql_type)
    }

    /// Coerce the arguments of `field` with graphql-core's `get_argument_values`.
    fn coerce_args(&self, field: &Field) -> PyResult<Bound<'py, PyDict>> {
        let py = self.py;
        let coerced = self.glue.coerce_args.bind(py).call1((
            self.executor,
            field.field_def.bind(py),
            self.fdl_of(field)?,
        ))?;
        Ok(coerced.cast_into::<PyDict>()?)
    }

    /// `default_field_resolver`: `Mapping.get` for a mapping, `getattr` otherwise (None when the
    /// attribute is missing), and a callable value is called with the resolve info.
    fn stock_read(
        &mut self,
        field: &'a Field,
        source: &Obj<'py>,
        src: &mut Source<'py>,
    ) -> PyResult<Obj<'py>> {
        let py = self.py;
        let name = field.name.bind(py);
        let raw = if let Some(dict) = &src.as_dict {
            dict.get_item(name)?
        } else {
            if src.is_map.is_none() {
                src.is_map = Some(self.is_mapping(source));
            }
            match src.is_map.as_ref().expect("set above") {
                Err(err) => return Err(err.clone_ref(py)),
                Ok(true) => Some(source.call_method1("get", (name,))?),
                Ok(false) => match source.getattr(name) {
                    Ok(v) => Some(v),
                    Err(e) if e.is_instance_of::<PyAttributeError>(py) => None,
                    Err(e) => return Err(e),
                },
            }
        };
        Ok(match raw {
            Some(v) if v.is_callable() => {
                let info = self.info()?;
                v.call1((info,))?
            }
            Some(v) => v,
            None => py.None().into_bound(py),
        })
    }

    /// The boundary of `execute_field` / `complete_list_item_value`: an `Exception` goes to
    /// `executor.handle_field_error`, which raises (propagate) or returns (the slot is null).
    /// The segments end with the field or item the boundary belongs to.
    fn boundary(&mut self, node: &Node, err: PyErr) -> PyResult<Obj<'py>> {
        let py = self.py;
        if !err.is_instance_of::<PyException>(py) {
            return Err(err);
        }
        let path = self.path_of(self.segs.len())?;
        self.executor.call_method1(
            "handle_field_error",
            (err.value(py), node.gql_type.bind(py), self.fdl()?, path),
        )?;
        Ok(py.None().into_bound(py))
    }

    /// Drop the segments (and the infos built for them) above `len`.
    fn unwind(&mut self, len: usize) {
        self.segs.truncate(len);
        while self.infos.last().is_some_and(|(index, _)| *index >= len) {
            self.infos.pop();
        }
    }

    /// Index and definition of the nearest enclosing field segment, if below the root field.
    fn enclosing(&self) -> Option<(usize, &'a Field)> {
        self.segs
            .iter()
            .enumerate()
            .rev()
            .find_map(|(index, seg)| match seg {
                Seg::Field(field) => Some((index, *field)),
                Seg::Item(_) => None,
            })
    }

    /// The field-details list of the nearest enclosing field, in the document being executed.
    fn fdl(&self) -> PyResult<Obj<'py>> {
        match self.enclosing() {
            Some((_, field)) => self.fdl_of(field),
            None => Ok(self.root_fdl.clone()),
        }
    }

    /// The field-details list of `field`, in the document being executed.
    ///
    /// A plan built from another document with the same text holds that document's nodes; they
    /// are never handed to Python, `translate` swaps them for the current ones. For the document
    /// the plan was built from there is no `translate` and this is the stored list.
    fn fdl_of(&self, field: &Field) -> PyResult<Obj<'py>> {
        let py = self.py;
        match self.translate {
            None => Ok(field.fdl.bind(py).clone()),
            Some(translate) => translate.call1((field.fdl.bind(py),))?.get_item(0),
        }
    }

    /// A fresh list of the field nodes of `field`, in the document being executed.
    fn nodes_of(&self, field: &Field) -> PyResult<Bound<'py, PyList>> {
        let py = self.py;
        match self.translate {
            None => Ok(field.nodes.bind(py).to_list()),
            Some(translate) => Ok(translate
                .call1((field.fdl.bind(py),))?
                .get_item(1)?
                .cast_into::<PyTuple>()?
                .to_list()),
        }
    }

    /// The resolve info of the nearest enclosing field, built on first use with
    /// `executor.build_resolve_info` from a fresh node list, like graphql-core's `to_nodes`.
    fn info(&mut self) -> PyResult<Obj<'py>> {
        let Some((index, field)) = self.enclosing() else {
            return Ok(self.root_info.clone());
        };
        if let Some((_, info)) = self.infos.iter().find(|(i, _)| *i == index) {
            return Ok(info.clone());
        }
        let py = self.py;
        let path = self.path_of(index + 1)?;
        let info = self.executor.call_method1(
            "build_resolve_info",
            (
                field.field_def.bind(py),
                self.nodes_of(field)?,
                field.parent_type.bind(py),
                path,
            ),
        )?;
        self.infos.push((index, info.clone()));
        Ok(info)
    }

    /// The graphql-core `Path` of the first `upto` segments, extending the root field's path:
    /// `Path(prev, response_key, parent_type.name)` for fields, `Path(prev, index, None)` (what
    /// `add_key` builds) for items. `Path` is a `NamedTuple`, so equality is structural.
    fn path_of(&self, upto: usize) -> PyResult<Obj<'py>> {
        let py = self.py;
        let path_type = self.root_path.get_type();
        let mut path = self.root_path.clone();
        for seg in &self.segs[..upto] {
            path = match seg {
                Seg::Field(f) => path_type.call1((path, f.key.bind(py), f.parent_name.bind(py)))?,
                Seg::Item(index) => path_type.call1((path, *index, py.None()))?,
            };
        }
        Ok(path)
    }

    /// `isinstance(source, Mapping)`, remembered per exact type for this walk.
    ///
    /// A linear scan over a few entries beats the Python-level `__instancecheck__`; once the
    /// cap is reached further types are simply asked every time (the simplest bound).
    fn is_mapping(&mut self, source: &Obj<'py>) -> PyResult<bool> {
        const CAP: usize = 16;
        let ty = source.get_type();
        for (cached, answer) in &self.mapping_cache {
            if cached.bind(self.py).is(&ty) {
                return Ok(*answer);
            }
        }
        let answer = source.is_instance(self.mapping.bind(self.py))?;
        if self.mapping_cache.len() < CAP {
            self.mapping_cache.push((ty.unbind(), answer));
        }
        Ok(answer)
    }
}

/// Complete a value that is already exactly the type graphql-core would return unchanged.
fn leaf_fast<'py>(leaf: Leaf, value: &Obj<'py>) -> PyResult<Option<Obj<'py>>> {
    let keep = match leaf {
        Leaf::String => value.is_exact_instance_of::<PyString>(),
        Leaf::Boolean => value.is_exact_instance_of::<PyBool>(),
        Leaf::Int => {
            value.is_exact_instance_of::<PyInt>()
                && value.extract::<i64>().is_ok_and(is_graphql_int)
        }
        Leaf::Float => {
            value.is_exact_instance_of::<PyFloat>()
                && value.extract::<f64>().is_ok_and(f64::is_finite)
        }
        Leaf::Id => {
            if value.is_exact_instance_of::<PyInt>() {
                return value.str().map(|s| Some(s.into_any()));
            }
            value.is_exact_instance_of::<PyString>()
        }
    };
    Ok(keep.then(|| value.clone()))
}
