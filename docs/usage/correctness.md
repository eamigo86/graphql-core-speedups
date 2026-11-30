# Correctness

The goal is identical results, so the evidence is differential.

- **Hypothesis differential test** (`tests/test_differential.py`): the main evidence for the native path. It
  draws schemas, data and queries, and requires identical data, errors, key order, and logs of attribute
  reads and resolver calls. The `ci` profile ran 2000 passing examples, 0 failing.
- **graphql-core's own `tests/execution` suite** runs with `FastExecutor` as the default executor
  (`sh tests/upstream/run.sh`) for every tested release: 3.3.2 passes 738/738 and 3.3.1 688/688, no
  differences. Most of those tests use custom resolvers, so they
  rarely reach the native path: 26 native completions, in 14 of the 738 tests. The suite mainly shows that
  everything else behaves exactly as graphql-core.

!!! note "Known difference"
    Exception `__context__` chaining. Native error boundaries are not inside an `except` block. Error
    objects, messages, paths and locations are identical.

Run them yourself from a checkout:

```bash
HYPOTHESIS_PROFILE=ci uv run pytest -q tests/test_differential.py
sh tests/upstream/run.sh
```
