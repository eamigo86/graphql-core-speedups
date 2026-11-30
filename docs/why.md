# Why an accelerator?

graphql-core completes a response in Python, one field at a time: for every object, it collects the
fields, calls each resolver, and completes each value. The report in
[graphql-core#189](https://github.com/graphql-python/graphql-core/issues/189) (a large response of 5,000
persons) is the case this project starts from.

## What it does

`FastExecutor` completes an object in Rust when at least one of its fields is natively readable: default
resolver with no arguments, or a resolver [marked](usage/markers.md) as a plain attribute read (0.2.0,
unreleased; 0.1.x required every field of the object to be plain). Its other fields, and everything the
native path cannot take, run in graphql-core unchanged. Where the native path applies, the results
are graphql-core's own, including errors, paths and null propagation
([Correctness](usage/correctness.md)).

## What it does not do

- It does not speed up custom resolvers: each one hands control back to Python.
- It does not make async execution native in v0.1.x. 0.2.0 (unreleased) does ([Limitations](usage/limitations.md)).
- It does not replace graphql-core. It is an optional executor class on top of it, and graphql-core stays
  pure Python for everyone who does not install this package.

!!! info "Measured, not promised"
    13.4–14.5× on the issue #189 response, about 1.5× when two fields have a custom resolver, and no faster
    (at most 1.5 % slower) when nothing can use the native path. One machine, Apple M3 Max, CPython 3.12.11;
    Linux has not been measured. Details: [Benchmarks](benchmarks.md).
