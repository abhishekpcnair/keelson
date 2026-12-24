#!/usr/bin/env bash
# Call one engine function from a test that is not a shell script (#383).
# Usage: tests/e2e/lib/engine_cli.sh <function> [args...]   for example: engine_cli.sh engine_status dashboard
set -euo pipefail
# shellcheck source=tests/e2e/lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/../lib.sh"
fn="${1:-}"
[[ "$fn" == engine_* && "$(type -t "$fn")" == function ]] || fail "usage: engine_cli.sh <engine function> [args...] (got '$fn')"
shift
"$fn" "$@"
