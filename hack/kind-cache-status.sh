#!/usr/bin/env bash
# Say whether a Kind cluster's nodes use, or used, the image cache of `make kind-up KIND_CACHE=1`
# (#251, hack/lib/kind_cache.sh). tests/e2e/run.sh calls it, so each e2e log records whether it
# can be a proof run. A node that pulled through the cache keeps those images after the cache
# config is removed, so "used" also means "not a proof run".
#
# Usage: hack/kind-cache-status.sh [--proof] <cluster>
#   --proof  exit 1 unless every node is off (a proof run needs a cold cluster)
# Environment:
#   KIND_EXPERIMENTAL_PROVIDER  set to "podman" to use Podman instead of Docker
set -euo pipefail
proof=0
if [[ "${1:-}" == --proof ]]; then proof=1; shift; fi
cluster="${1:?usage: hack/kind-cache-status.sh [--proof] <cluster>}"
log() { printf '==> %s\n' "$*"; }
die() { printf 'error: %s\n' "$*" >&2; exit 1; }
KIND_CACHE_PROVIDER="${KIND_EXPERIMENTAL_PROVIDER:-docker}"
# shellcheck source=hack/lib/kind_cache.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib/kind_cache.sh"

if ! command -v kind >/dev/null || ! command -v "$KIND_CACHE_PROVIDER" >/dev/null \
    || ! status="$(kind_cache_status "$cluster")" || [[ -z "$status" ]]; then
  log "image cache: unknown (could not read the nodes of Kind cluster $cluster)"
  (( proof )) && die "a proof run needs a Kind cluster whose nodes can be checked"
  exit 0
fi
on="$(grep -c ' on$' <<<"$status" || true)"
used="$(grep -c ' used$' <<<"$status" || true)"
unknown="$(grep -vcE ' (on|used|off)$' <<<"$status" || true)"
if (( on > 0 )); then
  log "image cache: ON for $on node(s) (KIND_CACHE=1). Not a proof run."
elif (( used > 0 )); then
  log "image cache: off, but $used node(s) pulled through it earlier. Not a proof run; use 'make kind-down && make kind-up'."
elif (( unknown > 0 )); then
  log "image cache: unknown for $unknown node(s)."
else
  log "image cache: off"
  exit 0
fi
(( proof )) && die "E2E_PROOF=1: this cluster is not cold (see the line above)"
exit 0
