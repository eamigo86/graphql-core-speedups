//! PyO3 bindings for graphql-core-speedups.

mod spec;
mod walk;

use pyo3::prelude::*;
use pyo3::types::PyTuple;

use crate::spec::Node;
use crate::walk::{Stop, Walk};

/// A compiled completion plan for one field: its return type and its selection set.
///
/// `complete` walks a resolved value the way graphql-core's `complete_value` would on the
/// happy path. Whatever the walk does not handle makes it return the `abort` object it was
/// built with, and the caller replays that value with graphql-core itself.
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
    /// `abort` is the sentinel `complete` returns when it gives up.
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

    /// Complete `value`, returning the response value or the abort sentinel.
    fn complete<'py>(&self, py: Python<'py>, value: &Bound<'py, PyAny>) -> PyResult<Py<PyAny>> {
        let mut walk = Walk::new(py, &self.undefined, &self.mapping);
        match walk.complete(&self.root, value) {
            Ok(done) => Ok(done.unbind()),
            Err(Stop::Abort) => Ok(self.abort.clone_ref(py)),
            Err(Stop::Raise(err)) => Err(err),
        }
    }
}

/// Native extension module, imported as `graphql_core_speedups._native`.
#[pymodule]
fn _native(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("__version__", env!("CARGO_PKG_VERSION"))?;
    m.add_class::<Plan>()?;
    Ok(())
}
