//! PyO3 bindings for graphql-core-speedups.

use pyo3::prelude::*;

/// Native extension module, imported as `graphql_core_speedups._native`.
#[pymodule]
fn _native(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("__version__", env!("CARGO_PKG_VERSION"))?;
    Ok(())
}
