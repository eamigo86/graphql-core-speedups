//! PyO3 bindings for graphql-core-speedups.

mod spec;
mod walk;

use pyo3::prelude::*;
use pyo3::types::{PyList, PyTuple};

use crate::spec::{Kind, Node};
use crate::walk::Walk;

/// A compiled completion plan for one field: its return type and its selection set.
///
/// `complete` walks a resolved value the way graphql-core's `complete_value` would. The hot
/// path stays native; every cold path (errors, nulls in non-null slots, non-list iterables,
/// scalars off their fast path) is handed to the executor's own graphql-core methods with the
/// value already read, so results, errors, paths and null propagation are graphql-core's. A
/// field of an object that graphql-core must resolve itself (custom resolver, arguments, a type
/// with no native completion) is run by `executor.execute_field`, in field order.
#[pyclass(frozen, module = "graphql_core_speedups._native")]
pub struct Plan {
    root: Node,
    undefined: Py<PyAny>,
    mapping: Py<PyAny>,
    abort: Py<PyAny>,
}

#[pymethods]
impl Plan {
    /// Build a plan from the nested-tuple `spec` and the Python objects the walk compares with.
    ///
    /// `undefined` is graphql-core's `Undefined`, `mapping` is `collections.abc.Mapping` and
    /// `abort` is the sentinel `complete` returns for a root list that is not a list or tuple.
    #[new]
    fn new(
        spec: &Bound<'_, PyTuple>,
        undefined: Py<PyAny>,
        mapping: Py<PyAny>,
        abort: Py<PyAny>,
    ) -> PyResult<Self> {
        Ok(Self {
            root: Node::parse(spec.as_any())?,
            undefined,
            mapping,
            abort,
        })
    }

    /// Complete `value`, the resolved value of the field whose resolve info, response path and
    /// field-details list are `info`, `path` and `fdl`, with `executor`'s graphql-core methods.
    ///
    /// Returns the response value, raises what graphql-core would propagate, or returns the
    /// abort sentinel when the root is a list and `value` is not an exact list or tuple.
    fn complete<'py>(
        &self,
        py: Python<'py>,
        value: &Bound<'py, PyAny>,
        executor: &Bound<'py, PyAny>,
        info: &Bound<'py, PyAny>,
        path: &Bound<'py, PyAny>,
        fdl: &Bound<'py, PyAny>,
    ) -> PyResult<Py<PyAny>> {
        if matches!(self.root.kind, Kind::List(_))
            && !(value.is_exact_instance_of::<PyList>() || value.is_exact_instance_of::<PyTuple>())
        {
            return Ok(self.abort.clone_ref(py));
        }
        let mut walk = Walk::new(py, &self.undefined, &self.mapping, executor, info, path, fdl);
        Ok(walk.complete(&self.root, value)?.unbind())
    }
}

/// Native extension module, imported as `graphql_core_speedups._native`.
#[pymodule]
fn _native(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("__version__", env!("CARGO_PKG_VERSION"))?;
    m.add_class::<Plan>()?;
    Ok(())
}
