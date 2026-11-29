//! The plan tree and its parser for the nested-tuple spec built in Python.

use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyString, PyTuple};

/// How a built-in scalar's fast path is checked.
#[derive(Clone, Copy)]
pub(crate) enum Leaf {
    String,
    Int,
    Float,
    Boolean,
    Id,
}

/// What a plan node completes to.
pub(crate) enum Kind {
    /// A list; every item is completed with the inner node.
    List(Box<Node>),
    /// An object; its fields are read from the source in order.
    Object(Vec<Field>),
    /// A built-in scalar, with its `coerce_output_value` for values off the fast path.
    Scalar { leaf: Leaf, coerce: Py<PyAny> },
    /// An enum, completed by a hit in its value lookup.
    Enum(Py<PyDict>),
    /// A constant string such as `__typename`.
    Const(Py<PyString>),
}

/// One node of a plan: its nullability and kind.
pub(crate) struct Node {
    pub(crate) nullable: bool,
    pub(crate) kind: Kind,
}

/// One selected field of an object node.
pub(crate) struct Field {
    /// Response key (the alias, when there is one).
    pub(crate) key: Py<PyString>,
    /// Name read from the source.
    pub(crate) name: Py<PyString>,
    pub(crate) node: Node,
}

fn bad(what: &str) -> PyErr {
    PyValueError::new_err(format!("invalid plan spec: {what}"))
}

fn interned(item: &Bound<'_, PyAny>) -> PyResult<Py<PyString>> {
    let s = item.cast::<PyString>()?;
    Ok(PyString::intern(item.py(), s.to_str()?).unbind())
}

impl Node {
    /// Parse a spec tuple: `("list", nullable, inner)`, `("object", nullable, fields)`,
    /// `("leaf", nullable, kind, coerce)`, `("enum", nullable, lookup)` or `("const", name)`.
    pub(crate) fn parse(spec: &Bound<'_, PyAny>) -> PyResult<Node> {
        let t = spec.cast::<PyTuple>()?;
        let tag = t.get_item(0)?;
        let tag = tag.cast::<PyString>()?.to_str()?.to_owned();
        if tag == "const" {
            return Ok(Node {
                nullable: false,
                kind: Kind::Const(interned(&t.get_item(1)?)?),
            });
        }
        let nullable: bool = t.get_item(1)?.extract()?;
        let kind = match tag.as_str() {
            "list" => Kind::List(Box::new(Node::parse(&t.get_item(2)?)?)),
            "object" => {
                let mut fields = Vec::new();
                for f in t.get_item(2)?.cast::<PyTuple>()?.iter() {
                    let f = f.cast::<PyTuple>()?;
                    fields.push(Field {
                        key: interned(&f.get_item(0)?)?,
                        name: interned(&f.get_item(1)?)?,
                        node: Node::parse(&f.get_item(2)?)?,
                    });
                }
                Kind::Object(fields)
            }
            "leaf" => {
                let leaf = match t.get_item(2)?.cast::<PyString>()?.to_str()? {
                    "string" => Leaf::String,
                    "int" => Leaf::Int,
                    "float" => Leaf::Float,
                    "boolean" => Leaf::Boolean,
                    "id" => Leaf::Id,
                    _ => return Err(bad("leaf kind")),
                };
                Kind::Scalar {
                    leaf,
                    coerce: t.get_item(3)?.unbind(),
                }
            }
            "enum" => Kind::Enum(t.get_item(2)?.cast_into::<PyDict>()?.unbind()),
            _ => return Err(bad("node tag")),
        };
        Ok(Node { nullable, kind })
    }
}
