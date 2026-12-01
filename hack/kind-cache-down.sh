#!/usr/bin/env bash
# Delete the local image cache of `make kind-up KIND_CACHE=1` (#251): every proxy container and
# its volume, found by label (hack/lib/kind_cache.sh). The Kind cluster is not touched; its nodes
# fall back to upstream. Safe to rerun.
#
# Environment:
#   KIND_EXPERIMENTAL_PROVIDER  set to "podman" to use Podman instead of Docker
set -euo pipefail
p="${KIND_EXPERIMENTAL_PROVIDER:-docker}"
label="io.keelson.kind-cache=251"
command -v "$p" >/dev/null || { echo "error: missing '$p' on PATH" >&2; exit 1; }
containers="$("$p" ps -aq --filter "label=$label")"
volumes="$("$p" volume ls -q --filter "label=$label")"
if [[ -z "$containers" && -z "$volumes" ]]; then
  echo "==> no image cache found; nothing to delete"
  exit 0
fi
# shellcheck disable=SC2086 # one ID or name per word
[[ -z "$containers" ]] || "$p" rm -f $containers >/dev/null
# shellcheck disable=SC2086
[[ -z "$volumes" ]] || "$p" volume rm $volumes >/dev/null
echo "==> deleted the image cache: $(wc -w <<<"$containers") proxy container(s), $(wc -w <<<"$volumes") volume(s)"
