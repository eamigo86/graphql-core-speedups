#!/bin/sh
# Profile the large-response benchmark with `py-spy record --native`.
#
# py-spy cannot unwind native frames on macOS (and needs root there), so this runs in a
# linux/arm64 container. Container timings are never reported; only the profile shape is.
#
# Usage, from the repo root: bench/pyspy_docker.sh
set -eu
OUT=docs/spike/profile
mkdir -p "$OUT"
docker run --rm --platform linux/arm64 --cap-add SYS_PTRACE -e PYTHONDONTWRITEBYTECODE=1 \
  -v "$PWD":/work -w /work python:3.12.11-slim sh -euc "
    pip install -q --root-user-action=ignore graphql-core==3.3.2 py-spy==0.4.4
    python -c 'import graphql, sys; print(\"graphql-core\", graphql.__version__, \"Python\", sys.version)'
    py-spy record --native --rate 500 --nolineno --format raw -o $OUT/pyspy-large.raw \
      -- python -m bench.large_response --loops 20
    py-spy record --native --rate 500 --format flamegraph -o $OUT/pyspy-large.svg \
      -- python -m bench.large_response --loops 20
    python -m bench.pyspy_top $OUT/pyspy-large.raw --within Case.execute --out $OUT/pyspy-large-top.txt
  "
