//! PyO3 bindings for graphql-core-speedups.

mod spec;
mod walk;

use pyo3::prelude::*;
use pyo3::types::{PyList, PyTuple};

use crate::spec::{Kind, Node};
use crate::walk::{Aw, Glue, Walk};

/// A compiled completion plan for one field: its return type and its selection set.
///
/// `complete` walks a resolved value the way graphql-core's `complete_value` would. The hot
/// path stays native; every cold path (errors, nulls in non-null slots, non-list iterables,
/// scalars off their fast path) is handed to the executor's own graphql-core methods with the
/// value already read, so results, errors, paths and null propagation are graphql-core's. A
/// field of an object that graphql-core must resolve itself (custom resolver, arguments, a type
/// with no native completion) is run by `executor.execute_field`, in field order. Fields
/// marked as plain attribute reads are read natively, and an object type's `is_type_of` runs
/// before its fields are read.
#[pyclass(frozen, module = "graphql_core_speedups._native")]
pub struct Plan {
    root: Node,
    /// How many called resolvers the plan has, for the per-walk staleness flags.
    calls: usize,
    undefined: Py<PyAny>,
    mapping: Py<PyAny>,
    abort: Py<PyAny>,
    glue: Glue,
}

#[pymethods]
impl Plan {
    /// Build a plan from the nested-tuple `spec` and the Python objects the walk compares with.
    ///
    /// `undefined` is graphql-core's `Undefined`, `mapping` is `collections.abc.Mapping` and
    /// `abort` is the sentinel `complete` returns for a root list that is not a list or tuple.
    /// `glue` is the tuple `(await_pending, await_completed, settle, generator_type,
    /// invalid_type_error, complete_after_type_of)` of Python helpers that build the awaitables
    /// of a parent with pending slots and the `is_type_of` error and async branch (see `Walk`).
    #[new]
    fn new(
        spec: &Bound<'_, PyTuple>,
        undefined: Py<PyAny>,
        mapping: Py<PyAny>,
        abort: Py<PyAny>,
        glue: &Bound<'_, PyTuple>,
    ) -> PyResult<Self> {
        let mut root = Node::parse(spec.as_any())?;
        let calls = root.number_calls();
        Ok(Self {
            root,
            calls,
            undefined,
            mapping,
            abort,
            glue: Glue {
                pending: glue.get_item(0)?.unbind(),
                completed: glue.get_item(1)?.unbind(),
                settle: glue.get_item(2)?.unbind(),
                generator: glue.get_item(3)?.unbind(),
                type_error: glue.get_item(4)?.unbind(),
                after_type_of: glue.get_item(5)?.unbind(),
                coerce_args: glue.get_item(6)?.unbind(),
            },
        })
    }

    /// Complete `value`, the resolved value of the field whose resolve info, response path and
    /// field-details list are `info`, `path` and `fdl`, with `executor`'s graphql-core methods.
    ///
    /// `aw` says how awaitables are detected: `None` when the executor assumes there are none
    /// (no check), `True` for graphql-core's own `is_awaitable`, or the executor's `is_awaitable`
    /// hook when it never reports exact builtins as awaitable. It is passed per call so that
    /// plans stay executor-independent.
    ///
    /// `translate` is None when the plan was built from the document being executed. Otherwise it
    /// is a callable taking a field-details list the plan holds and returning
    /// `(field-details list, field nodes)` of the same field in the document being executed: the
    /// walk hands Python only the nodes of that document, never the ones it was built from.
    ///
    /// Returns the response value, an awaitable of it when an object or list below has pending
    /// slots (like graphql-core's `execute_fields`), raises what graphql-core would propagate,
    /// or returns the abort sentinel when the root is a list and `value` is not an exact list or
    /// tuple.
    // The arguments are the Python-facing signature of the hot call; bundling them would add an
    // allocation per call.
    #[allow(clippy::too_many_arguments)]
    fn complete<'py>(
        &self,
        value: &Bound<'py, PyAny>,
        executor: &Bound<'py, PyAny>,
        info: &Bound<'py, PyAny>,
        path: &Bound<'py, PyAny>,
        fdl: &Bound<'py, PyAny>,
        aw: &Bound<'py, PyAny>,
        translate: Option<&Bound<'py, PyAny>>,
    ) -> PyResult<Py<PyAny>> {
        let py = value.py();
        if matches!(self.root.kind, Kind::List(_))
            && !(value.is_exact_instance_of::<PyList>() || value.is_exact_instance_of::<PyTuple>())
        {
            return Ok(self.abort.clone_ref(py));
        }
        let mut walk = Walk::new(self, Aw::from_py(aw), executor, info, path, fdl, translate);
        Ok(walk.complete(&self.root, value)?.into_inner().unbind())
    }
}

/// Native extension module, imported as `graphql_core_speedups._native`.
#[pymodule]
fn _native(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("__version__", env!("CARGO_PKG_VERSION"))?;
    m.add_class::<Plan>()?;
    Ok(())
}
