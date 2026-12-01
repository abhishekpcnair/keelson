#!/usr/bin/env bash
# Sourced by hack/kind-up.sh (#228). Not run on its own.
#
# public.ecr.aws returns 429 to anonymous pulls from GitHub runners, and the kubelet in Kind does
# not retry long enough. So kind-up pulls the images of the pinned, checksum-verified ArgoCD
# manifest inside each Kind node with `crictl pull`, with retries.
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
#   pinned to an immutable upstream tag, so a rerun does not ask the registry again. Otherwise
#   runs `$PREPULL_PROVIDER exec <node> crictl pull <image>` up to PREPULL_TRIES times (default 5).
#   Each try stops after PREPULL_PULL_TIMEOUT seconds (default 300). The `timeout` runs inside the
#   node (kindest/node has coreutils), so a stopped try also stops its crictl pull: pulls stay
#   one at a time (Advisor ruling on #228). Waits PREPULL_DELAY seconds (default 8)
#   after the first failure and doubles it each time: 8+16+32+64 = 120s of waits for 5 tries.
#   Returns non-zero if every try fails.
# prepull_images <file> <cluster>
#   Pulls every image of the manifest into every node of the Kind cluster. If a pull fails after
#   all tries, it sets PREPULL_FAILED_IMAGE and PREPULL_FAILED_NODE and returns 1, and the caller
#   prints the error. It dies itself when the manifest has no images or the cluster no nodes.
# prefer_local_images <file>
#   Rewrites `imagePullPolicy: Always` to `IfNotPresent` in the (temporary) manifest file, so the
#   kubelet uses the pre-pulled image instead of asking the registry again.
#
# Needs: log() and die() (kind-up.sh defines them), and kind on PATH. PREPULL_PROVIDER is docker
# or podman (default docker).

PREPULL_PROVIDER="${PREPULL_PROVIDER:-docker}"
PREPULL_TRIES="${PREPULL_TRIES:-5}"
PREPULL_DELAY="${PREPULL_DELAY:-8}"
PREPULL_PULL_TIMEOUT="${PREPULL_PULL_TIMEOUT:-300}"
PREPULL_FAILED_IMAGE=""
PREPULL_FAILED_NODE=""
[[ "$PREPULL_TRIES" =~ ^[1-9][0-9]*$ ]] || die "PREPULL_TRIES must be a whole number of 1 or more, not '$PREPULL_TRIES'"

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
  for (( try = 1; try <= PREPULL_TRIES; try++ )); do
    if pull_once "$node" "$image"; then return 0; fi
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
  local file="$1" cluster="$2" image images node nodes
  PREPULL_FAILED_IMAGE=""
  PREPULL_FAILED_NODE=""
  images="$(manifest_images "$file")"
  [[ -n "$images" ]] || die "no image: fields found in $file; cannot pre-pull its images"
  nodes="$(kind get nodes --name "$cluster")" || die "could not list the nodes of Kind cluster $cluster"
  [[ -n "$nodes" ]] || die "Kind cluster $cluster has no nodes; cannot pre-pull its images"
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
}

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
