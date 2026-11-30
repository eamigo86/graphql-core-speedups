//! The plan tree and its parser for the nested-tuple spec built in Python.

use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyList, PyString, PyTuple};

/// How a built-in scalar's fast path is checked.
#[derive(Clone, Copy)]
pub(crate) enum Leaf {
    String,
    Int,
    Float,
    Boolean,
    Id,
}

/// The fast path of a leaf node; everything off it goes to graphql-core's `complete_leaf_value`.
pub(crate) enum Fast {
    /// No fast path (custom scalars, enums that override `coerce_output_value`).
    None,
    /// A built-in scalar, kept when the value is already exactly the response type.
    Builtin(Leaf),
    /// An enum, completed by a hit in its value lookup.
    Enum(Py<PyDict>),
}

/// What a plan node completes to.
pub(crate) enum Kind {
    /// A list; every item is completed with the inner node.
    List(Box<Node>),
    /// An object; its fields are read from the source in order.
    Object(Object),
    /// A scalar or enum, with the named GraphQL type `complete_leaf_value` needs.
    Leaf { named: Py<PyAny>, fast: Fast },
    /// A constant string such as `__typename`.
    Const(Py<PyString>),
    /// A field graphql-core resolves itself, through `executor.execute_field`.
    Delegate,
}

/// An object node: its fields and the `is_type_of` check that runs before any of them is read.
pub(crate) struct Object {
    pub(crate) fields: Vec<Field>,
    /// The object type, for the error of a rejected value.
    pub(crate) object_type: Py<PyAny>,
    /// The type's `is_type_of`, as it was when the plan was built (`None` when it has none).
    pub(crate) is_type_of: Option<Py<PyAny>>,
}

/// How a field's value is read from its source.
pub(crate) enum Read {
    /// `default_field_resolver`'s read of the field name, callables called.
    Stock,
    /// A resolver marked `("attr", name, "dict_or_getattr_none")`: `root.get(name)` for a `dict`,
    /// else `getattr(root, name, None)`; a callable value is returned as is.
    DictOrGetattrNone(Py<PyString>),
    /// A resolver marked `("attr", name, "getattr_strict")`: `getattr(root, name)`, so a missing
    /// attribute raises; a callable value is returned as is.
    GetattrStrict(Py<PyString>),
    /// A custom resolver, called as `resolver(source, info, **args)` by the walk.
    Call { resolver: Py<PyAny>, args: Args },
}

/// How the arguments of a called resolver are produced.
pub(crate) enum Args {
    /// The field declares none and the node passes none: the resolver gets no keywords.
    None,
    /// Coerced by graphql-core's `get_argument_values` on every call.
    Coerce,
    /// Coerced on the first call and reused while the field's arguments are the ones the plan was
    /// built from.
    Cached(Cached),
}

/// The cached arguments of a called resolver and the snapshot that says they are still valid.
pub(crate) struct Cached {
    /// The cell that holds the coerced dict once it exists.
    pub(crate) cell: Py<PyList>,
    /// `field_def.args` as it was when the plan was built.
    pub(crate) args: Py<PyAny>,
    /// Each argument of `args` with its `default_value`, `default`, key and `out_name`, as they
    /// were when the plan was built.
    pub(crate) guards: Vec<Guard>,
}

/// The snapshot of one argument of a cached field.
pub(crate) struct Guard {
    /// The argument object.
    pub(crate) arg: Py<PyAny>,
    /// Its `default_value`.
    pub(crate) value: Py<PyAny>,
    /// Its `default`.
    pub(crate) default: Py<PyAny>,
    /// Its key in `field_def.args`.
    pub(crate) name: Py<PyAny>,
    /// Its `out_name`.
    pub(crate) out_name: Py<PyAny>,
}

/// One node of a plan: its nullability, GraphQL type at that level and kind (`None` and
/// nullable for a constant or a delegated field).
pub(crate) struct Node {
    pub(crate) nullable: bool,
    /// The GraphQL type of this slot, `NonNull` wrapper included (`None` for a constant).
    pub(crate) gql_type: Py<PyAny>,
    pub(crate) kind: Kind,
}

/// One selected field of an object node.
pub(crate) struct Field {
    /// Response key (the alias, when there is one).
    pub(crate) key: Py<PyString>,
    /// Name read from the source.
    pub(crate) name: Py<PyString>,
    pub(crate) node: Node,
    /// The schema field definition (`None` for `__typename`).
    pub(crate) field_def: Py<PyAny>,
    /// The object type the field is selected on.
    pub(crate) parent_type: Py<PyAny>,
    /// Its name, as it appears in response paths.
    pub(crate) parent_name: Py<PyString>,
    /// graphql-core's field-details list of this field, as `collect_subfields` grouped it.
    pub(crate) fdl: Py<PyAny>,
    /// The field nodes of `fdl`, for `build_resolve_info`.
    pub(crate) nodes: Py<PyTuple>,
    /// How the value is read from the source.
    pub(crate) read: Read,
    /// For a called resolver, its index among the plan's called fields (see
    /// `Node::number_calls`); 0 and unused for any other read.
    pub(crate) slot: usize,
}

fn bad(what: &str) -> PyErr {
    PyValueError::new_err(format!("invalid plan spec: {what}"))
}

fn interned(item: &Bound<'_, PyAny>) -> PyResult<Py<PyString>> {
    let s = item.cast::<PyString>()?;
    Ok(PyString::intern(item.py(), s.to_str()?).unbind())
}

impl Field {
    /// Parse `(key, name, node, field_def, parent_type, fdl, nodes, read)`, where `read` is
    /// `None`, `(mode, attribute name)` with a mode of `"dict_or_getattr_none"` or
    /// `"getattr_strict"`, or `("call", resolver, args)` with `args` being `None` (no
    /// arguments), `True` (coerce on every call) or `(cell, field args, argument objects,
    /// `default_value`s, `default`s, keys, `out_name`s)`: the cell of the cached arguments and the
    /// snapshot that guards it.
    fn parse(spec: &Bound<'_, PyAny>) -> PyResult<Field> {
        let f = spec.cast::<PyTuple>()?;
        let parent_type = f.get_item(4)?;
        let read = f.get_item(7)?;
        let read = if read.is_none() {
            Read::Stock
        } else {
            let read = read.cast_into::<PyTuple>()?;
            match read.get_item(0)?.cast::<PyString>()?.to_str()? {
                "dict_or_getattr_none" => Read::DictOrGetattrNone(interned(&read.get_item(1)?)?),
                "getattr_strict" => Read::GetattrStrict(interned(&read.get_item(1)?)?),
                "call" => {
                    let args = read.get_item(2)?;
                    Read::Call {
                        resolver: read.get_item(1)?.unbind(),
                        args: if args.is_none() {
                            Args::None
                        } else if let Ok(snapshot) = args.cast::<PyTuple>() {
                            let objects = snapshot.get_item(2)?.cast_into::<PyTuple>()?;
                            let values = snapshot.get_item(3)?.cast_into::<PyTuple>()?;
                            let defaults = snapshot.get_item(4)?.cast_into::<PyTuple>()?;
                            let names = snapshot.get_item(5)?.cast_into::<PyTuple>()?;
                            let out_names = snapshot.get_item(6)?.cast_into::<PyTuple>()?;
                            let guards = (0..objects.len())
                                .map(|i| {
                                    Ok(Guard {
                                        arg: objects.get_item(i)?.unbind(),
                                        value: values.get_item(i)?.unbind(),
                                        default: defaults.get_item(i)?.unbind(),
                                        name: names.get_item(i)?.unbind(),
                                        out_name: out_names.get_item(i)?.unbind(),
                                    })
                                })
                                .collect::<PyResult<Vec<_>>>()?;
                            Args::Cached(Cached {
                                cell: snapshot.get_item(0)?.cast_into::<PyList>()?.unbind(),
                                args: snapshot.get_item(1)?.unbind(),
                                guards,
                            })
                        } else {
                            Args::Coerce
                        },
                    }
                }
                _ => return Err(bad("read mode")),
            }
        };
        Ok(Field {
            key: interned(&f.get_item(0)?)?,
            name: interned(&f.get_item(1)?)?,
            node: Node::parse(&f.get_item(2)?)?,
            field_def: f.get_item(3)?.unbind(),
            parent_name: interned(&parent_type.getattr("name")?)?,
            parent_type: parent_type.unbind(),
            fdl: f.get_item(5)?.unbind(),
            nodes: f.get_item(6)?.cast_into::<PyTuple>()?.unbind(),
            read,
            slot: 0,
        })
    }
}

impl Node {
    /// Give every called resolver below this node an index among the plan's called fields.
    ///
    /// Returns how many there are, so that a walk can keep one flag per called field.
    pub(crate) fn number_calls(&mut self) -> usize {
        fn go(node: &mut Node, next: &mut usize) {
            match &mut node.kind {
                Kind::List(inner) => go(inner, next),
                Kind::Object(object) => {
                    for field in &mut object.fields {
                        if matches!(field.read, Read::Call { .. }) {
                            field.slot = *next;
                            *next += 1;
                        }
                        go(&mut field.node, next);
                    }
                }
                Kind::Leaf { .. } | Kind::Const(_) | Kind::Delegate => {}
            }
        }
        let mut next = 0;
        go(self, &mut next);
        next
    }

    /// Parse a spec tuple: `("list", nullable, type, inner)`,
    /// `("object", nullable, type, fields, object_type, is_type_of)`,
    /// `("leaf", nullable, type, named, fast)`, `("const", name)` or `("delegate",)`; `fast` is a
    /// built-in kind name, an enum lookup dict or `None`.
    pub(crate) fn parse(spec: &Bound<'_, PyAny>) -> PyResult<Node> {
        let py = spec.py();
        let t = spec.cast::<PyTuple>()?;
        let tag = t.get_item(0)?;
        let tag = tag.cast::<PyString>()?.to_str()?.to_owned();
        if tag == "delegate" {
            return Ok(Node {
                nullable: true,
                gql_type: py.None(),
                kind: Kind::Delegate,
            });
        }
        if tag == "const" {
            return Ok(Node {
                nullable: false,
                gql_type: py.None(),
                kind: Kind::Const(interned(&t.get_item(1)?)?),
            });
        }
        let nullable: bool = t.get_item(1)?.extract()?;
        let gql_type = t.get_item(2)?.unbind();
        let kind = match tag.as_str() {
            "list" => Kind::List(Box::new(Node::parse(&t.get_item(3)?)?)),
            "object" => {
                let is_type_of = t.get_item(5)?;
                Kind::Object(Object {
                    fields: t
                        .get_item(3)?
                        .cast::<PyTuple>()?
                        .iter()
                        .map(|f| Field::parse(&f))
                        .collect::<PyResult<_>>()?,
                    object_type: t.get_item(4)?.unbind(),
                    is_type_of: (!is_type_of.is_none()).then(|| is_type_of.unbind()),
                })
            }
            "leaf" => {
                let fast = t.get_item(4)?;
                let fast = if fast.is_none() {
                    Fast::None
                } else if let Ok(kind) = fast.cast::<PyString>() {
                    Fast::Builtin(match kind.to_str()? {
                        "string" => Leaf::String,
                        "int" => Leaf::Int,
                        "float" => Leaf::Float,
                        "boolean" => Leaf::Boolean,
                        "id" => Leaf::Id,
                        _ => return Err(bad("leaf kind")),
                    })
                } else {
                    Fast::Enum(fast.cast_into::<PyDict>()?.unbind())
                };
                Kind::Leaf {
                    named: t.get_item(3)?.unbind(),
                    fast,
                }
            }
            _ => return Err(bad("node tag")),
        };
        Ok(Node {
            nullable,
            gql_type,
            kind,
        })
    }
}
