#!/usr/bin/env bash
# Sourced by hack/kind-up.sh (#228). Not run on its own.
#
# public.ecr.aws returns 429 to anonymous pulls from GitHub runners, and the kubelet in Kind does
# not retry long enough. So kind-up pulls the images of the pinned, checksum-verified ArgoCD or
# Flux manifest (#384) inside each Kind node with `crictl pull`, with retries.
# Image names, tags and digests stay exactly as the manifest pins them (rule 2).
#
# Why not pull on the host and `kind load`: with Docker's containerd image store, the saved
# archive of a multi-arch image holds only the host platform's blobs, but its index lists every
# platform, so `ctr images import --all-platforms` in the node fails. `crictl pull` in the node
# pulls only the node's platform, and works the same for docker and podman (both `exec` into the
# node container).
#
# manifest_images <file>
#   Prints each distinct image in the manifest's `image:` fields, one per line, sorted.
# pull_with_retry <node> <image>
#   Returns 0 at once if the node already has the image (`crictl inspecti`): every image is
#   pinned to an immutable upstream tag, so a rerun does not ask the registry again. Then, when
#   IMAGE_CACHE_DIR is set, tries the image cache (hack/lib/image_cache.sh, #250). Otherwise
#   runs `$PREPULL_PROVIDER exec <node> crictl pull <image>` up to PREPULL_TRIES times (default 5).
#   Each try stops after PREPULL_PULL_TIMEOUT seconds (default 300). The `timeout` runs inside the
#   node (kindest/node has coreutils), so a stopped try also stops its crictl pull: pulls stay
#   one at a time (Advisor ruling on #228). Waits PREPULL_DELAY seconds (default 8)
#   after the first failure and doubles it each time: 8+16+32+64 = 120s of waits for 5 tries.
#   Returns non-zero if every try fails. After a pull that works, exports the image into the
#   image cache when IMAGE_CACHE_DIR is set; a failed export does not fail the pull.
# prepull_images <file> <cluster>
#   Pulls every image of the manifest into every node of the Kind cluster. If a pull fails after
#   all tries, it sets PREPULL_FAILED_IMAGE and PREPULL_FAILED_NODE and returns 1, and the caller
#   prints the error. It dies itself when the manifest has no images or the cluster no nodes.
#   It logs whether the image cache is on, and ends with one "image cache:" summary line, also
#   written to $GITHUB_STEP_SUMMARY in CI, so a cold run can be told from a cached one.
# prepull_workspace_images <tree> <upstream dir> <cluster>
#   Pulls the image of upstream's test Workspace (hack/workspace_images.py, #276) into the worker
#   nodes: no image cache, 2 tries of up to 600s. A subshell, so a die ends only this step. Returns 0,
#   1 when a pull failed (with a warning), or 2 when there is no image list (cache, python3, PyYAML).
# prefer_local_images <file>
#   Rewrites `imagePullPolicy: Always` to `IfNotPresent` in the (temporary) manifest file, so the
#   kubelet uses the pre-pulled image instead of asking the registry again.
#
# Needs: log() and die() (kind-up.sh defines them), and kind on PATH. PREPULL_PROVIDER is docker
# or podman (default docker). IMAGE_CACHE_DIR: see hack/lib/image_cache.sh (default empty: off).
# PREPULL_WORKERS_ONLY=1 pulls only on nodes named *-worker or *-workerN (all nodes when there is
# none). PREPULL_LABEL names the images in the summary lines (default "ArgoCD images"); when a
# caller sets it, each pull also logs "pulled <image> on <node> in <N>s".

PREPULL_PROVIDER="${PREPULL_PROVIDER:-docker}"
PREPULL_TRIES="${PREPULL_TRIES:-5}"
PREPULL_DELAY="${PREPULL_DELAY:-8}"
PREPULL_PULL_TIMEOUT="${PREPULL_PULL_TIMEOUT:-300}"
PREPULL_FAILED_IMAGE=""
PREPULL_FAILED_NODE=""
PREPULL_PULLED=0
[[ "$PREPULL_TRIES" =~ ^[1-9][0-9]*$ ]] || die "PREPULL_TRIES must be a whole number of 1 or more, not '$PREPULL_TRIES'"
# shellcheck source=hack/lib/image_cache.sh
source "$(dirname "${BASH_SOURCE[0]}")/image_cache.sh"

manifest_images() {
  local file="$1"
  awk '
    { line = $0; sub(/^[[:space:]]*(-[[:space:]]+)?/, "", line) }
    line ~ /^image:[[:space:]]*[^[:space:]#]/ {
      sub(/^image:[[:space:]]*/, "", line); sub(/[[:space:]]+#.*$/, "", line); sub(/[[:space:]]+$/, "", line)
      gsub(/^["\047]|["\047]$/, "", line)
      if (line != "") print line
    }' "$file" | sort -u
}

# pull_once <node> <image>. stdin is /dev/null so an exec never reads the node list of the caller's loop.
pull_once() {
  "$PREPULL_PROVIDER" exec "$1" timeout "$PREPULL_PULL_TIMEOUT" crictl pull "$2" >/dev/null </dev/null
}

pull_with_retry() {
  local node="$1" image="$2" try delay="$PREPULL_DELAY"
  if "$PREPULL_PROVIDER" exec "$node" crictl inspecti "$image" >/dev/null 2>&1 </dev/null; then
    log "$image is already on $node; not pulling it again"
    return 0
  fi
  if image_cache_restore "$node" "$image"; then return 0; fi
  local t0=$SECONDS
  for (( try = 1; try <= PREPULL_TRIES; try++ )); do
    if pull_once "$node" "$image"; then
      PREPULL_PULLED=$(( PREPULL_PULLED + 1 ))
      [[ -z "${PREPULL_LABEL:-}" ]] || log "pulled $image on $node in $(( SECONDS - t0 ))s"
      image_cache_save "$node" "$image"
      return 0
    fi
    if (( try < PREPULL_TRIES )); then
      log "pull of $image on $node failed or timed out (try $try of $PREPULL_TRIES); retrying in ${delay}s"
      sleep "$delay"
      delay=$(( delay * 2 ))
    fi
  done
  return 1
}

# The caller runs `prepull_images ... || die ...`, which turns off `set -e` in here, so each step
# checks its own result.
prepull_images() {
  local file="$1" cluster="$2" image images node nodes summary
  PREPULL_FAILED_IMAGE=""
  PREPULL_FAILED_NODE=""
  PREPULL_PULLED=0
  image_cache_check_dir
  image_cache_reset
  images="$(manifest_images "$file")"
  [[ -n "$images" ]] || die "no image: fields found in $file; cannot pre-pull its images"
  nodes="$(kind get nodes --name "$cluster")" || die "could not list the nodes of Kind cluster $cluster"
  [[ -n "$nodes" ]] || die "Kind cluster $cluster has no nodes; cannot pre-pull its images"
  if [[ "${PREPULL_WORKERS_ONLY:-0}" == 1 ]]; then
    if grep -Eq -- '-worker[0-9]*$' <<<"$nodes"; then
      nodes="$(grep -E -- '-worker[0-9]*$' <<<"$nodes")"
    else
      log "no worker node in Kind cluster $cluster; pulling on every node"
    fi
  fi
  if [[ -n "$IMAGE_CACHE_DIR" ]]; then
    log "image cache: on ($IMAGE_CACHE_DIR)"
  else
    log "image cache: off (cold run); every node pulls from the upstream registries"
  fi
  while IFS= read -r image; do
    while IFS= read -r node; do
      log "Pre-pulling $image on $node"
      if ! pull_with_retry "$node" "$image"; then
        PREPULL_FAILED_IMAGE="$image"
        PREPULL_FAILED_NODE="$node"
        return 1
      fi
    done <<<"$nodes"
  done <<<"$images"
  image_cache_mark_complete "${nodes%%$'\n'*}" "$images"
  if [[ -n "$IMAGE_CACHE_DIR" ]]; then
    summary="image cache: on; $IMAGE_CACHE_RESTORED restored from the cache, $PREPULL_PULLED pulled, $IMAGE_CACHE_EXPORTED exported"
  else
    summary="image cache: off (cold run); $PREPULL_PULLED pulled from the upstream registries"
  fi
  log "${PREPULL_LABEL:+$PREPULL_LABEL, }$summary"
  if [[ -n "${GITHUB_STEP_SUMMARY:-}" ]]; then
    printf -- '- %s, %s\n' "${PREPULL_LABEL:-ArgoCD images}" "$summary" >>"$GITHUB_STEP_SUMMARY" 2>/dev/null || true
  fi
}

prepull_workspace_images() (
  local tree="$1" upstream="$2" cluster="$3" list python="${PREPULL_PYTHON:-python3}"
  [[ -d "$upstream" ]] || { log "warning: $upstream not found; run 'make upstream-cache'"; exit 2; }
  "$python" -c 'import yaml' 2>/dev/null || { log "warning: $python with PyYAML not found"; exit 2; }
  list="$(mktemp)" || exit 2
  trap 'rm -f "$list"' EXIT
  if ! "$python" "$(dirname "${BASH_SOURCE[0]}")/../workspace_images.py" --tree "$tree" --upstream "$upstream" >"$list"; then
    log "warning: hack/workspace_images.py failed (message above)"; exit 2
  fi
  if ! IMAGE_CACHE_DIR="" PREPULL_WORKERS_ONLY=1 PREPULL_TRIES=2 PREPULL_PULL_TIMEOUT=600 \
      PREPULL_LABEL="Workspace test images" prepull_images "$list" "$cluster"; then
    log "warning: could not pull $PREPULL_FAILED_IMAGE on node $PREPULL_FAILED_NODE after 2 tries; the kubelet pulls it when the Workspace starts"
    exit 1
  fi
)

# purpose: the kubelet must use the images kind-up pre-pulled, not ask the rate-limited registry again.
# upstream: none
# remove-when: ArgoCD's pinned install.yaml uses IfNotPresent, or kind-up gets authenticated pulls.
prefer_local_images() {
  local file="$1"
  sed -E 's/^([[:space:]]*)imagePullPolicy:[[:space:]]*Always[[:space:]]*$/\1imagePullPolicy: IfNotPresent/' \
    "$file" >"$file.prefer-local" || die "could not rewrite imagePullPolicy in $file"
  mv "$file.prefer-local" "$file"
  # A quoted value or a trailing comment would slip past the sed and bring the 429 back unnoticed.
  ! grep -Eq "imagePullPolicy:[[:space:]]*[\"']?Always" "$file" \
    || die "$file still sets imagePullPolicy: Always in a form kind-up cannot rewrite; update prefer_local_images in hack/lib/prepull.sh"
}
