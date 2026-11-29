#!/bin/sh
# Run graphql-core 3.3.2's own tests/execution twice (plain, then with FastExecutor as default).
# Run from the repo root.
set -eu

ROOT=$(pwd)
TAG=v3.3.2
DIR="$ROOT/.upstream/graphql-core-$(echo "$TAG" | sed 's/^v//')"
RESULTS="$ROOT/.upstream/results"

if [ ! -d "$DIR" ]; then
  git clone --quiet --depth 1 --branch "$TAG" https://github.com/graphql-python/graphql-core "$DIR"
fi
HEAD_COMMIT=$(git -C "$DIR" rev-parse HEAD)
TAG_COMMIT=$(git -C "$DIR" rev-parse "$TAG^{commit}")
[ "$HEAD_COMMIT" = "$TAG_COMMIT" ] || { echo "checkout HEAD $HEAD_COMMIT != $TAG $TAG_COMMIT" >&2; exit 1; }
echo "graphql-core $TAG at $HEAD_COMMIT"

# The checkout uses a src/ layout, so its tests import the graphql installed in our venv.
[ -d "$DIR/src/graphql" ] && [ ! -e "$DIR/graphql" ] || { echo "checkout is not a src/ layout" >&2; exit 1; }

# Test dependencies exactly as the checkout declares them (its [dependency-groups].test),
# minus tooling the execution tests never use (tox, coverage, codspeed).
WITH=$(uv run --project "$ROOT" python - "$DIR/pyproject.toml" <<'PY'
import re, sys, tomllib
skip = {"tox", "pytest-cov", "pytest-codspeed"}
deps = tomllib.load(open(sys.argv[1], "rb"))["dependency-groups"]["test"]
seen = {re.split(r"[<>=!~ ;]", d, 1)[0]: d for d in deps}
print(" ".join(f"--with '{d}'" for n, d in seen.items() if n not in skip))
PY
)

mkdir -p "$RESULTS"
rm -f "$RESULTS"/*.xml "$RESULTS/native.json"
cd "$DIR"
run() { # name, extra pytest args...
  name=$1; shift
  eval "uv run --project '$ROOT' $WITH pytest -q -p no:cacheprovider --rootdir '$DIR' \
    --junitxml '$RESULTS/$name.xml' \"\$@\" tests/execution" || true
}
eval "uv run --project '$ROOT' $WITH python -c 'import graphql; print(\"graphql.__file__ =\", graphql.__file__)'"
echo "== baseline"; run baseline
echo "== fast"; PYTHONPATH="$ROOT" run fast -p tests.upstream.fast_default
cd "$ROOT"
uv run python -m tests.upstream.compare
