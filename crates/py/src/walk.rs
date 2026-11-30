//! The native walk: completes a resolved value against a plan, calling graphql-core itself for
//! everything that is not the hot path.

use graphql_core_speedups_core::is_graphql_int;
use pyo3::exceptions::{PyAttributeError, PyException, PyTypeError};
use pyo3::prelude::*;
use pyo3::types::{PyBool, PyDict, PyFloat, PyInt, PyList, PyString, PyTuple, PyType};

use crate::spec::{Fast, Field, Kind, Leaf, Node};

type Obj<'py> = Bound<'py, PyAny>;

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
    executor: &'a Obj<'py>,
    /// Resolve info, path and field-details list of the root field.
    root_info: &'a Obj<'py>,
    root_path: &'a Obj<'py>,
    root_fdl: &'a Obj<'py>,
    segs: Vec<Seg<'a>>,
    /// `ResolveInfo` built so far for the `Field` segments, by stack index.
    infos: Vec<(usize, Obj<'py>)>,
    /// One-entry cache of the last `isinstance(source, Mapping)` answer, by exact type.
    mapping_cache: Option<(Py<PyType>, bool)>,
    /// The executor's bound `complete_leaf_value`, fetched on first use.
    leaf_fn: Option<Obj<'py>>,
    /// The executor's bound `execute_field`, fetched on first use.
    execute_field_fn: Option<Obj<'py>>,
}

impl<'a, 'py> Walk<'a, 'py> {
    pub(crate) fn new(
        py: Python<'py>,
        undefined: &'a Py<PyAny>,
        mapping: &'a Py<PyAny>,
        executor: &'a Obj<'py>,
        info: &'a Obj<'py>,
        path: &'a Obj<'py>,
        fdl: &'a Obj<'py>,
    ) -> Self {
        Self {
            py,
            undefined,
            mapping,
            executor,
            root_info: info,
            root_path: path,
            root_fdl: fdl,
            segs: Vec::new(),
            infos: Vec::new(),
            mapping_cache: None,
            leaf_fn: None,
            execute_field_fn: None,
        }
    }

    /// Complete `value` for `node`, in the order graphql-core's `complete_value` checks.
    ///
    /// An `Err` is an exception for the nearest field or item boundary (or, for anything but an
    /// `Exception`, for the caller). The root node never needs `delegate`: graphql-core handles
    /// exceptions and `None` before it reaches the hooks, and a root list is an exact list.
    pub(crate) fn complete(&mut self, node: &'a Node, value: &Obj<'py>) -> PyResult<Obj<'py>> {
        let py = self.py;
        match &node.kind {
            Kind::Const(s) => return Ok(s.bind(py).clone().into_any()),
            // Exact str/int/float/bool are never exceptions or null: skip those checks.
            Kind::Leaf {
                fast: Fast::Builtin(leaf),
                ..
            } => {
                if let Some(done) = leaf_fast(*leaf, value)? {
                    return Ok(done);
                }
            }
            _ => {}
        }
        if value.is_instance_of::<PyException>() {
            return self.delegate(node, value);
        }
        if value.is_none() || value.is(self.undefined) {
            return if node.nullable {
                Ok(py.None().into_bound(py))
            } else {
                self.delegate(node, value)
            };
        }
        match &node.kind {
            Kind::List(inner) => self.list(node, inner, value),
            Kind::Object(fields) => self.object(fields, value),
            Kind::Leaf { named, fast } => {
                if let Fast::Enum(lookup) = fast {
                    match lookup.bind(py).get_item(value) {
                        Ok(Some(name)) => return Ok(name),
                        // A miss or an unhashable value: graphql-core's own lookup decides.
                        Ok(None) => {}
                        Err(e) if e.is_instance_of::<PyTypeError>(py) => {}
                        Err(e) => return Err(e),
                    }
                }
                self.complete_leaf(named.bind(py), value)
            }
            Kind::Const(_) | Kind::Delegate => unreachable!("handled by `object`"),
        }
    }

    /// `executor.complete_leaf_value(named, value)`.
    fn complete_leaf(&mut self, named: &Obj<'py>, value: &Obj<'py>) -> PyResult<Obj<'py>> {
        if self.leaf_fn.is_none() {
            self.leaf_fn = Some(self.executor.getattr("complete_leaf_value")?);
        }
        self.leaf_fn.as_ref().expect("set above").call1((named, value))
    }

    /// Hand an anomaly to `executor.complete_value` with the value already read, the node's
    /// GraphQL type, and the info, field-details list and path of the nearest enclosing field.
    fn delegate(&mut self, node: &Node, value: &Obj<'py>) -> PyResult<Obj<'py>> {
        let py = self.py;
        let info = self.info()?;
        let path = self.path_of(self.segs.len())?;
        self.executor.call_method1(
            "complete_value",
            (
                node.gql_type.bind(py),
                self.fdl(),
                info,
                path,
                value,
                py.None(),
            ),
        )
    }

    fn list(&mut self, node: &'a Node, inner: &'a Node, value: &Obj<'py>) -> PyResult<Obj<'py>> {
        let out = PyList::empty(self.py);
        if let Ok(list) = value.cast_exact::<PyList>() {
            for (index, item) in list.iter().enumerate() {
                out.append(self.item(inner, index, &item)?)?;
            }
        } else if let Ok(tuple) = value.cast_exact::<PyTuple>() {
            for (index, item) in tuple.iter().enumerate() {
                out.append(self.item(inner, index, &item)?)?;
            }
        } else {
            // Any other iterable: graphql-core completes the list, its items come back here.
            return self.delegate(node, value);
        }
        Ok(out.into_any())
    }

    /// Complete one list item inside the item boundary of `complete_list_item_value`.
    fn item(&mut self, inner: &'a Node, index: usize, item: &Obj<'py>) -> PyResult<Obj<'py>> {
        let depth = self.segs.len();
        self.segs.push(Seg::Item(index));
        let done = match self.complete(inner, item) {
            Ok(done) => done,
            Err(err) => {
                self.unwind(depth + 1);
                self.boundary(inner, err)?
            }
        };
        self.unwind(depth);
        Ok(done)
    }

    fn object(&mut self, fields: &'a [Field], source: &Obj<'py>) -> PyResult<Obj<'py>> {
        let py = self.py;
        let as_dict = source.cast_exact::<PyDict>().ok();
        let is_map = if as_dict.is_some() {
            Ok(false)
        } else {
            self.is_mapping(source)
        };
        let out = PyDict::new(py);
        for field in fields {
            if let Kind::Const(s) = &field.node.kind {
                out.set_item(field.key.bind(py), s.bind(py))?;
                continue;
            }
            let depth = self.segs.len();
            self.segs.push(Seg::Field(field));
            let done = if matches!(field.node.kind, Kind::Delegate) {
                // `execute_field` handles its own errors; what it raises is already located
                // and goes to the parent untouched, as in `execute_fields`.
                let done = self.execute_field(field, source);
                self.unwind(depth);
                done?
            } else {
                match self.field(field, source, as_dict, &is_map) {
                    Ok(done) => done,
                    Err(err) => {
                        self.unwind(depth + 1);
                        self.boundary(&field.node, err)?
                    }
                }
            };
            self.unwind(depth);
            out.set_item(field.key.bind(py), done)?;
        }
        Ok(out.into_any())
    }

    /// Resolve and complete a field with graphql-core's own `executor.execute_field`, called as
    /// `execute_fields` calls it. The field's segment is already pushed.
    fn execute_field(&mut self, field: &'a Field, source: &Obj<'py>) -> PyResult<Obj<'py>> {
        let py = self.py;
        let path = self.path_of(self.segs.len())?;
        if self.execute_field_fn.is_none() {
            self.execute_field_fn = Some(self.executor.getattr("execute_field")?);
        }
        self.execute_field_fn.as_ref().expect("set above").call1((
            field.parent_type.bind(py),
            source,
            field.fdl.bind(py),
            path,
            py.None(),
        ))
    }

    /// Read a field the way `default_field_resolver` does, then complete it: the body of the
    /// `try` in `execute_field`.
    fn field(
        &mut self,
        field: &'a Field,
        source: &Obj<'py>,
        as_dict: Option<&Bound<'py, PyDict>>,
        is_map: &PyResult<bool>,
    ) -> PyResult<Obj<'py>> {
        let py = self.py;
        let name = field.name.bind(py);
        let raw = match (as_dict, is_map) {
            (Some(dict), _) => dict.get_item(name)?,
            (None, Err(err)) => return Err(err.clone_ref(py)),
            (None, Ok(true)) => Some(source.call_method1("get", (name,))?),
            (None, Ok(false)) => match source.getattr(name) {
                Ok(v) => Some(v),
                Err(e) if e.is_instance_of::<PyAttributeError>(py) => None,
                Err(e) => return Err(e),
            },
        };
        match raw {
            Some(v) if v.is_callable() => {
                let info = self.info()?;
                self.complete(&field.node, &v.call1((info,))?)
            }
            Some(v) => self.complete(&field.node, &v),
            None => self.complete(&field.node, py.None().bind(py)),
        }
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
            (err.value(py), node.gql_type.bind(py), self.fdl(), path),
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
        self.segs.iter().enumerate().rev().find_map(|(index, seg)| match seg {
            Seg::Field(field) => Some((index, *field)),
            Seg::Item(_) => None,
        })
    }

    /// The field-details list of the nearest enclosing field.
    fn fdl(&self) -> &Obj<'py> {
        match self.enclosing() {
            Some((_, field)) => field.fdl.bind(self.py),
            None => self.root_fdl,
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
                field.nodes.bind(py).to_list(),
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

    /// `isinstance(source, Mapping)`, remembered for the last type seen.
    fn is_mapping(&mut self, source: &Obj<'py>) -> PyResult<bool> {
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
