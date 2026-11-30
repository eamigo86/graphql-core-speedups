# Web frameworks

Django, FastAPI and Litestar need no framework-specific setup for `FastExecutor`. What matters is how graphql-core
runs (see [the rule](index.md#the-rule-what-the-native-path-needs)).

!!! info "0.1.x (released) versus 0.2.0 (unreleased)"
    With the released 0.1.0 only **synchronous** execution reached the native path, so async handlers had to
    run `graphql_sync` in a thread. With 0.2.0 (unreleased) an async handler that awaits `graphql(...)` is
    native too, and the thread is not needed for the native path. The tables show both; they differ only in
    the async rows.

| Framework | Extra steps for the native path | Observed, 0.1.0 (released) | Observed, 0.2.0 (unreleased) |
|-----------|---------------------------------|----------------------------|------------------------------|
| [Django](#django) | none: use a sync view, or an async view awaiting `graphql(...)` (0.2.0) | native with a sync view and with `sync_to_async(graphql_sync)`; none with `await graphql(...)` | native in all three |
| [FastAPI](#fastapi) | a plain `def` endpoint (thread pool), or `async def` awaiting `graphql(...)` (0.2.0) | native with `def`; none with `async def` | native with both |
| [Litestar](#litestar) | a sync handler with `sync_to_thread=True`, or an async handler awaiting `graphql(...)` (0.2.0) | native with a sync handler; none with an async handler | native with both |

The recipes below call `graphql_sync` with `executor_class=FastExecutor`. In every row where the native path
was **not** reached, `FastExecutor` was still accepted and the response was identical to plain execution.

!!! info "0.3.0 (unreleased): measured gain"
    Timed with and without `FastExecutor`, interleaved, through each framework's test client, large =
    5,000 persons ([0.3.0 results](../v0.3/results.md)); the native path applies in every row:

    | Framework | Entry point | Large | Small |
    |-----------|-------------|------:|------:|
    | Django 6.1.3 | sync view + `graphql_sync` | 10.281× | 1.042× |
    | Django 6.1.3 | async view + `graphql` | 8.331× | 1.045× |
    | FastAPI 0.165.0 | `def` + `graphql_sync` | 11.751× | 1.018× |
    | FastAPI 0.165.0 | `async def` + `graphql` | 9.527× | 1.030× |
    | Litestar 2.25.0 | sync + `sync_to_thread` | 14.415× | 1.015× |
    | Litestar 2.25.0 | async + `graphql` | 10.784× | 1.035× |

    Small queries gain little because parsing and validation dominate; on large, async gains less than sync. The reason for each case is in
    [Why each case gains, or not](../v0.3/results.md#why-each-case-gains-or-not).

!!! note "Library versions"
    Observed with Django 6.1.3, FastAPI 0.165.0 (Starlette 1.10.0), Litestar 2.25.0, graphql-core 3.3.2 and
    graphql-core-speedups 0.1.0 (released) and 0.2.0 (a build of the `feat/framework-reach` branch,
    unreleased), using each framework's test client. The schema is the one from
    [graphql-core](graphql-core.md). Handlers read the query from the JSON body.

## Django

A synchronous view is all it takes:

=== "graphql-core"

    ```python
    import json

    from django.http import JsonResponse
    from django.urls import path
    from django.views.decorators.csrf import csrf_exempt
    from graphql import graphql_sync

    from graphql_core_speedups import FastExecutor
    from myapp.schema import root, schema  # your schema and root value


    @csrf_exempt
    def graphql_view(request):  # sync view: native path
        body = json.loads(request.body)
        result = graphql_sync(schema, body["query"], root, executor_class=FastExecutor)
        return JsonResponse(result.formatted)


    urlpatterns = [path("graphql/", graphql_view)]
    ```

=== "Ariadne"

    ```python
    import json

    from ariadne import graphql_sync
    from django.http import JsonResponse
    from django.urls import path
    from django.views.decorators.csrf import csrf_exempt

    from graphql_core_speedups import FastExecutor
    from myapp.schema import schema  # from make_executable_schema


    @csrf_exempt
    def graphql_view(request):
        ok, payload = graphql_sync(
            schema, json.loads(request.body), execution_context_class=FastExecutor
        )
        return JsonResponse(payload, status=200 if ok else 400)


    urlpatterns = [path("graphql/", graphql_view)]
    ```

=== "Strawberry"

    ```python
    from django.urls import path
    from django.views.decorators.csrf import csrf_exempt
    from strawberry.django.views import GraphQLView

    from myapp.schema import schema  # the schema with execution_context_class=Fast

    urlpatterns = [path("graphql/", csrf_exempt(GraphQLView.as_view(schema=schema)))]
    ```

    This works and returns the same data, with no native path (also with 0.2.0): Strawberry passes its own,
    unmarked `is_awaitable`. See [Strawberry](strawberry.md).

=== "django-graphex"

    ```python
    from django.urls import path
    from django_graphex.views import GraphQLView

    from graphql_core_speedups import FastExecutor
    from myapp.schema import schema

    urlpatterns = [
        path("graphql/", GraphQLView.as_view(schema=schema, executor_class=FastExecutor)),
    ]
    ```

    No native path with django-graphex 4.4.0 (also with 0.2.0 and 0.3.0, which need markers it does not have; 0.995× large). The full
    story, including the settings and the checks, is in [django-graphex](django-graphex.md).

### Async views

An `async def` view that awaits `graphql(...)` runs graphql-core asynchronously. With 0.1.0 `FastExecutor` works
with no native path; with 0.2.0 (unreleased) it is native. With 0.1.0, to keep the native path in an async view,
run the synchronous call in a thread (this also works with 0.2.0):

```python
from asgiref.sync import sync_to_async


@csrf_exempt
async def graphql_view(request):  # async view, sync execution in a thread: native path
    body = json.loads(request.body)
    result = await sync_to_async(graphql_sync)(
        schema, body["query"], root, executor_class=FastExecutor
    )
    return JsonResponse(result.formatted)
```

Calling `graphql_sync` directly in an async view would also be native, but it blocks the event loop for the
whole execution. That variant was not run.

Observed (plain graphql-core, Django test client and `AsyncClient`):

| View | Result equals plain | Native path, 0.1.0 (released) | Native path, 0.2.0 (unreleased) | How it was observed |
|------|---------------------|-------------------------------|---------------------------------|---------------------|
| sync view, `graphql_sync` | yes | **yes** | **yes** | executor stayed `FastExecutor`; `execute_field` calls 5 → 1 |
| async view, `await graphql(...)` | yes | no | **yes** | 0.1.0: executor became `_FallbackExecutor`, calls 5 → 5. 0.2.0: executor stayed `FastExecutor` (`is_awaitable`), calls 5 → 1 |
| async view, `await sync_to_async(graphql_sync)(...)` | yes | **yes** | **yes** | executor stayed `FastExecutor`; calls 5 → 1 |

Ariadne in a sync Django view: same result, **native path** (calls 5 → 1). Strawberry's `GraphQLView`: same
result, no native path, in both versions.

## FastAPI

FastAPI runs a plain `def` endpoint in a thread pool (the handler ran in an AnyIO worker thread, not the main
thread), so a synchronous `graphql_sync` call does not block the event loop.

=== "graphql-core"

    ```python
    from fastapi import FastAPI
    from graphql import graphql_sync
    from pydantic import BaseModel

    from graphql_core_speedups import FastExecutor
    from myapp.schema import root, schema

    app = FastAPI()


    class GraphQLRequest(BaseModel):
        query: str


    @app.post("/graphql")
    def graphql_endpoint(request: GraphQLRequest):  # plain `def`: runs in a thread pool
        result = graphql_sync(schema, request.query, root, executor_class=FastExecutor)
        return result.formatted
    ```

=== "Ariadne"

    ```python
    from ariadne import graphql_sync
    from fastapi import Body, FastAPI

    from graphql_core_speedups import FastExecutor
    from myapp.schema import schema

    app = FastAPI()


    @app.post("/graphql")
    def graphql_endpoint(data: dict = Body(...)):  # plain `def`: runs in a thread pool
        ok, payload = graphql_sync(schema, data, execution_context_class=FastExecutor)
        return payload
    ```

=== "Strawberry"

    ```python
    from fastapi import FastAPI
    from strawberry.fastapi import GraphQLRouter

    from myapp.schema import schema  # the schema with execution_context_class=Fast

    app = FastAPI()
    app.include_router(GraphQLRouter(schema), prefix="/graphql")
    ```

    This works and returns the same data, with no native path.

An `async def` endpoint that awaits `graphql(...)`, and any ASGI app you mount (Ariadne's `GraphQL`,
Strawberry's router), executes asynchronously: `FastExecutor` is accepted. It is native with 0.2.0
(unreleased) for graphql-core and Ariadne, and not with 0.1.0, or with Strawberry.

Observed:

| Endpoint | Result equals plain | Native path, 0.1.0 (released) | Native path, 0.2.0 (unreleased) | How it was observed |
|----------|---------------------|-------------------------------|---------------------------------|---------------------|
| graphql-core, `def` + `graphql_sync` | yes | **yes** | **yes** | executor stayed `FastExecutor`; calls 5 → 1 |
| graphql-core, `async def` + `await graphql` | yes | no | **yes** | 0.1.0: `_FallbackExecutor`, calls 5 → 5. 0.2.0: `FastExecutor` (`is_awaitable`), calls 5 → 1 |
| Ariadne, `def` + `graphql_sync` | yes | **yes** | **yes** | calls 5 → 1 |
| Strawberry `GraphQLRouter` | yes | no | no | executor became `_FallbackFast`; calls 5 → 5 |

## Litestar

Litestar runs a synchronous handler on the event loop unless you set `sync_to_thread=True`. Without it,
Litestar emits a warning that a synchronous callable "can block the main thread". Set the flag, so the
execution runs in a worker thread (the handler ran in an `asyncio_0` worker thread, not the main thread).

Two details of Litestar 2.25 that the snippets follow: a `POST` handler answers `201` by default, so
`status_code=200` is set; and the request body parameter needs a body marker (`JSONBody[...]`), otherwise
Litestar warns that untyped reserved keyword arguments stop working in 3.0.

=== "graphql-core"

    ```python
    from graphql import graphql_sync
    from litestar import Litestar, post
    from litestar.params import JSONBody

    from graphql_core_speedups import FastExecutor
    from myapp.schema import root, schema


    @post("/graphql", sync_to_thread=True, status_code=200)  # sync handler, run in a thread
    def graphql_endpoint(data: JSONBody[dict]) -> dict:
        result = graphql_sync(schema, data["query"], root, executor_class=FastExecutor)
        return result.formatted


    app = Litestar([graphql_endpoint])
    ```

=== "Ariadne"

    ```python
    from ariadne import graphql_sync
    from litestar import Litestar, post
    from litestar.params import JSONBody

    from graphql_core_speedups import FastExecutor
    from myapp.schema import schema


    @post("/graphql", sync_to_thread=True, status_code=200)
    def graphql_endpoint(data: JSONBody[dict]) -> dict:
        ok, payload = graphql_sync(schema, data, execution_context_class=FastExecutor)
        return payload


    app = Litestar([graphql_endpoint])
    ```

=== "Strawberry"

    ```python
    from litestar import Litestar
    from strawberry.litestar import make_graphql_controller

    from myapp.schema import schema  # the schema with execution_context_class=Fast

    app = Litestar([make_graphql_controller(schema, path="/graphql")])
    ```

    This works and returns the same data, with no native path.

Observed:

| Handler | Result equals plain | Native path, 0.1.0 (released) | Native path, 0.2.0 (unreleased) | How it was observed |
|---------|---------------------|-------------------------------|---------------------------------|---------------------|
| graphql-core, sync + `sync_to_thread=True` | yes | **yes** | **yes** | executor stayed `FastExecutor`; calls 5 → 1 |
| graphql-core, sync without the flag | yes | **yes** | **yes** | same, plus Litestar's warning that a sync handler without the flag can block the event loop |
| graphql-core, `async def` + `await graphql` | yes | no | **yes** | 0.1.0: `_FallbackExecutor`, calls 5 → 5. 0.2.0: `FastExecutor` (`is_awaitable`), calls 5 → 1 |
| Ariadne, sync + `sync_to_thread=True` | yes | **yes** | **yes** | calls 5 → 1 |
| Strawberry controller | yes | no | no | executor became `_FallbackFast`; calls 5 → 5 |

## Not covered

- django-graphex runs only in Django.
- Graphene does not run on graphql-core 3.3; see [Graphene](graphene.md).
- Other frameworks (Starlette, Flask, aiohttp, Sanic) were not run. The rule above applies to them: a
  synchronous `graphql_sync` call reaches the native path, and with 0.2.0 (unreleased) so does an async
  execution awaiting `graphql(...)`.
- Ariadne's ASGI `GraphQL` app was run on its own, not mounted in FastAPI or Litestar.
