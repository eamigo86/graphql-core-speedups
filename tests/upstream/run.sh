#!/bin/sh
# Run graphql-core's own tests/execution twice (plain, then with FastExecutor as default).
# Run from the repo root.
#
# By default it tests the installed graphql-core against its release tag. Environment:
#   GRAPHQL_CORE_VERSION  run against this release instead (uv overlays it on the project
#                         environment, so the lock is untouched), e.g. 3.3.0
#   GRAPHQL_CORE_SPEC     a full requirement to overlay instead, e.g. a git URL for main
#   GRAPHQL_CORE_REF      the git tag or branch to clone (default: v<installed version>)
set -eu

ROOT=$(pwd)
SPEC="${GRAPHQL_CORE_SPEC:-${GRAPHQL_CORE_VERSION:+graphql-core==$GRAPHQL_CORE_VERSION}}"
CORE=""
[ -z "$SPEC" ] || CORE="--with '$SPEC'"
VERSION=$(eval "uv run --project '$ROOT' $CORE python -c 'import graphql; print(graphql.__version__)'")
REF="${GRAPHQL_CORE_REF:-v$VERSION}"
DIR="$ROOT/.upstream/graphql-core-$(echo "$REF" | sed 's/^v//; s,/,-,g')"
RESULTS="$ROOT/.upstream/results"

if [ ! -d "$DIR" ]; then
  git clone --quiet --depth 1 --branch "$REF" https://github.com/graphql-python/graphql-core "$DIR"
fi
HEAD_COMMIT=$(git -C "$DIR" rev-parse HEAD)
if git -C "$DIR" rev-parse --verify --quiet "refs/tags/$REF" >/dev/null; then
  TAG_COMMIT=$(git -C "$DIR" rev-parse "$REF^{commit}")
  [ "$HEAD_COMMIT" = "$TAG_COMMIT" ] || { echo "checkout HEAD $HEAD_COMMIT != $REF $TAG_COMMIT" >&2; exit 1; }
fi
echo "graphql-core $VERSION, tests from $REF at $HEAD_COMMIT"
export UPSTREAM_CHECKOUT="$DIR"
# A non-default run must not rewrite the tracked summary of the default one.
[ -z "$SPEC" ] || export UPSTREAM_SUMMARY="$RESULTS/summary.txt"

# The checkout uses a src/ layout, so its tests import the graphql installed in our venv.
[ -d "$DIR/src/graphql" ] && [ ! -e "$DIR/graphql" ] || { echo "checkout is not a src/ layout" >&2; exit 1; }

# Test dependencies exactly as the checkout declares them (its [dependency-groups].test),
# minus tooling the execution tests never use (tox, coverage, codspeed).
WITH=$(uv run --project "$ROOT" python - "$DIR/pyproject.toml" <<'PY'
import re, sys
try:
    import tomllib
except ImportError:  # Python 3.10: pytest pulls in tomli
    import tomli as tomllib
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
  eval "uv run --project '$ROOT' $CORE $WITH pytest -q -p no:cacheprovider --rootdir '$DIR' \
    --junitxml '$RESULTS/$name.xml' \"\$@\" tests/execution" || true
}
eval "uv run --project '$ROOT' $CORE $WITH python -c 'import graphql; print(\"graphql.__file__ =\", graphql.__file__)'"
echo "== baseline"; run baseline
echo "== fast"; PYTHONPATH="$ROOT" run fast -p tests.upstream.fast_default
cd "$ROOT"
eval "uv run --project '$ROOT' $CORE python -m tests.upstream.compare"
