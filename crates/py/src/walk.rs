//! The native walk: completes a resolved value against a plan, or gives up.

use graphql_core_speedups_core::is_graphql_int;
use pyo3::exceptions::{PyAttributeError, PyException};
use pyo3::prelude::*;
use pyo3::types::{PyBool, PyDict, PyFloat, PyInt, PyList, PyString, PyTuple, PyType};

use crate::spec::{Field, Kind, Leaf, Node};

/// Why a walk stopped early.
pub(crate) enum Stop {
    /// The value is not handled natively; graphql-core must recompute it.
    Abort,
    /// A `BaseException` that is not an `Exception` (or an internal failure) to propagate.
    Raise(PyErr),
}

impl From<PyErr> for Stop {
    fn from(err: PyErr) -> Self {
        Stop::Raise(err)
    }
}

/// Classify an error raised by user code: an `Exception` aborts, anything else propagates.
fn user_error(py: Python<'_>, err: PyErr) -> Stop {
    if err.is_instance_of::<PyException>(py) {
        Stop::Abort
    } else {
        Stop::Raise(err)
    }
}

/// State carried through one `complete` call.
pub(crate) struct Walk<'a, 'py> {
    py: Python<'py>,
    undefined: &'a Py<PyAny>,
    mapping: &'a Py<PyAny>,
    /// One-entry cache of the last `isinstance(source, Mapping)` answer, by exact type.
    mapping_cache: Option<(Py<PyType>, bool)>,
}

impl<'a, 'py> Walk<'a, 'py> {
    pub(crate) fn new(py: Python<'py>, undefined: &'a Py<PyAny>, mapping: &'a Py<PyAny>) -> Self {
        Self {
            py,
            undefined,
            mapping,
            mapping_cache: None,
        }
    }

    /// Complete `value` for `node`, in the order graphql-core's `complete_value` checks.
    pub(crate) fn complete(
        &mut self,
        node: &Node,
        value: &Bound<'py, PyAny>,
    ) -> Result<Bound<'py, PyAny>, Stop> {
        let py = self.py;
        match &node.kind {
            Kind::Const(s) => return Ok(s.bind(py).clone().into_any()),
            // Exact str/int/float/bool are never exceptions or null: skip those checks.
            Kind::Scalar { leaf, .. } => {
                if let Some(done) = leaf_fast(*leaf, value)? {
                    return Ok(done);
                }
            }
            _ => {}
        }
        if value.is_instance_of::<PyException>() {
            return Err(Stop::Abort);
        }
        if value.is_none() || value.is(self.undefined) {
            return if node.nullable {
                Ok(py.None().into_bound(py))
            } else {
                Err(Stop::Abort)
            };
        }
        match &node.kind {
            Kind::List(inner) => self.list(inner, value),
            Kind::Object(fields) => self.object(fields, value),
            Kind::Scalar { coerce, .. } => match coerce.bind(py).call1((value,)) {
                Ok(done) if !(done.is_none() || done.is(self.undefined)) => Ok(done),
                Ok(_) => Err(Stop::Abort),
                Err(err) => Err(user_error(py, err)),
            },
            Kind::Enum(lookup) => match lookup.bind(py).get_item(value) {
                Ok(Some(name)) => Ok(name),
                Ok(None) => Err(Stop::Abort),
                Err(err) => Err(user_error(py, err)),
            },
            Kind::Const(_) => unreachable!("handled above"),
        }
    }

    fn list(&mut self, inner: &Node, value: &Bound<'py, PyAny>) -> Result<Bound<'py, PyAny>, Stop> {
        let out = PyList::empty(self.py);
        if let Ok(list) = value.cast_exact::<PyList>() {
            for item in list.iter() {
                out.append(self.complete(inner, &item)?)?;
            }
        } else if let Ok(tuple) = value.cast_exact::<PyTuple>() {
            for item in tuple.iter() {
                out.append(self.complete(inner, &item)?)?;
            }
        } else {
            return Err(Stop::Abort);
        }
        Ok(out.into_any())
    }

    fn object(
        &mut self,
        fields: &[Field],
        source: &Bound<'py, PyAny>,
    ) -> Result<Bound<'py, PyAny>, Stop> {
        let py = self.py;
        let as_dict = source.cast_exact::<PyDict>().ok();
        if as_dict.is_none() && self.is_mapping(source)? {
            return Err(Stop::Abort);
        }
        let out = PyDict::new(py);
        for field in fields {
            let done = if let Kind::Const(_) = field.node.kind {
                self.complete(&field.node, source)?
            } else {
                let raw = match &as_dict {
                    Some(dict) => dict.get_item(field.name.bind(py))?,
                    None => match source.getattr(field.name.bind(py)) {
                        Ok(v) => Some(v),
                        Err(e) if e.is_instance_of::<PyAttributeError>(py) => None,
                        Err(e) => return Err(user_error(py, e)),
                    },
                };
                match raw {
                    Some(v) if v.is_callable() => return Err(Stop::Abort),
                    Some(v) => self.complete(&field.node, &v)?,
                    None => self.complete(&field.node, py.None().bind(py))?,
                }
            };
            out.set_item(field.key.bind(py), done)?;
        }
        Ok(out.into_any())
    }

    /// `isinstance(source, Mapping)`, remembered for the last type seen.
    fn is_mapping(&mut self, source: &Bound<'py, PyAny>) -> PyResult<bool> {
        let ty = source.get_type();
        if let Some((cached, answer)) = &self.mapping_cache
            && cached.bind(self.py).is(&ty)
        {
            return Ok(*answer);
        }
        let answer = source.is_instance(self.mapping.bind(self.py))?;
        self.mapping_cache = Some((ty.unbind(), answer));
        Ok(answer)
    }
}

/// Complete a value that is already exactly the type graphql-core would return unchanged.
fn leaf_fast<'py>(leaf: Leaf, value: &Bound<'py, PyAny>) -> PyResult<Option<Bound<'py, PyAny>>> {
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
