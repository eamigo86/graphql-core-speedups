# Graphene

**Not compatible.** Graphene 3.4.3 requires graphql-core `<3.3`, and `graphql-core-speedups` requires
`graphql-core>=3.3.1,<3.4`. Graphene runs on graphql-core 3.2, which has no `Executor` class, so `FastExecutor` has no hook to
plug into.

## What was observed

- Installing both fails in the resolver:

    ```text
    uv run --with graphql-core-speedups==0.1.0 --with "graphene>=3" ...
    error: No solution found when resolving `--with` dependencies
      cause: ... graphene>=3.0 depends on graphql-core>=3.1,<3.3 ... all versions of
      graphql-core-speedups depend on graphql-core==3.3.2 ... your requirements are unsatisfiable.
    ```

- Installing `graphene` without a version constraint next to `graphql-core-speedups` does **not** fail.
  The resolver backtracks to graphene **2.0**, an old release that accepts any graphql-core. Pin
  `graphene>=3` to avoid it.
- Graphene 3.4.3 on its own gets graphql-core 3.2.14, where `from graphql.execution import Executor` raises
  `ImportError`.

The v0.1 probe output (`bench/results/v0.1/frameworks/graphene.txt`) records graphene's
`graphql-core<3.3,>=3.1` requirement. The resolver error, the backtracking to graphene 2.0 and the
`ImportError` were reproduced with uv against graphql-core-speedups 0.1.0.

The 0.3.0 measurement records the incompatibility (graphql-core `< 3.3` required) and does not time Graphene
([0.3.0 results](../v0.3/results.md)).

## What to do instead

- Keep Graphene on graphql-core 3.2 and skip the accelerator.
- Move to a library that runs on graphql-core 3.3: [django-graphex](django-graphex.md),
  [Strawberry](strawberry.md) or [Ariadne](ariadne.md). Moving is a migration of your types and resolvers,
  not a configuration change.
