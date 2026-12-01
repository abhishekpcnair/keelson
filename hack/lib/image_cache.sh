#!/usr/bin/env bash
# Sourced by hack/lib/prepull.sh (#250). Not run on its own.
#
# A byte-for-byte cache of the ArgoCD images that kind-up pre-pulls, for CI. Some GitHub runners get
# `429 toomanyrequests: Data limit exceeded` from public.ecr.aws for every retry (#233), and retries
# cannot get past a per-IP data quota. CI keeps the image bytes between runs with actions/cache
# (.github/workflows/e2e.yaml) and imports them into each Kind node.
#
# Rules (Advisor ruling on #228, amended condition 4; binding conditions of #250):
# - No image reference changes. The cache holds images pulled from the upstream reference, under
#   that same reference, and checks them by digest. No mirror, no cache registry.
# - The cache is never the only path. A miss, a failed import or a digest mismatch falls back to
#   the pull with retries in prepull.sh. A cache problem never fails kind-up.
# - Off unless IMAGE_CACHE_DIR is set. The release matrix used as tag proof leaves it unset (cold).
#
# Multi-arch. argocd, dex and redis are multi-arch images: their reference points to an index
# that lists one manifest per platform. `crictl pull` in a node fetches the index and the blobs of
# the node's platform only. So the export asks for that platform only
# (`ctr images export --platform <node platform>`): the archive holds the index, the node
# platform's manifest, config and layers, and nothing for other platforms. The import asks for the
# same platform (`ctr images import --platform <node platform>`), so containerd does not look for
# the other platforms' blobs (`--all-platforms` would fail on them, as `kind load` does; see
# prepull.sh). The image keeps the index digest, which is the digest the registry served for the
# tag when the entry was saved, so the digest check compares like with like. containerd checks each
# blob against its own sha256 when it writes it, so a matching index digest means the same bytes the
# registry served then. It does not ask the registry again: a tag that upstream rebuilt since (the
# Docker official redis image is rebuilt under the same tag) is not seen until the entry expires.
# The CI key carries the month (hack/image_cache_key.sh), so main saves a fresh entry from an
# upstream pull at least once a month.
#
# Snapshotter. The import unpacks the image with the snapshotter the node's CRI uses, read once per
# node from `containerd config dump` (default overlayfs), as `kind load` does. Kind can run nodes
# with another snapshotter (for example on rootless Podman); an image unpacked into the wrong one
# would be listed by the CRI but fail when the container is created.
# The node platform is linux/<arch of the node>; Kind nodes run on the host's arch. The cache entry
# name and the CI cache key both carry the platform, so an arm64 entry is never imported on amd64.
#
# Layout of IMAGE_CACHE_DIR, one entry per image and platform:
#   <name>.tar     the `ctr images export` archive
#   <name>.digest  one line: "<image reference> <platform> <digest>"
#   complete       written when every image of the last prepull_images run has an entry
# <name> is the sha256 of "<image reference> <platform>".
#
# image_cache_platform_of_arch <uname -m>
#   Prints linux/amd64 or linux/arm64. Returns 1 for another arch (no cache: pull).
# image_cache_platform <node>
#   The same, for the arch of a Kind node.
# image_cache_check_dir
#   Dies when IMAGE_CACHE_DIR is set but not an absolute path (prepull_images calls it).
# image_cache_reset
#   Clears the per-run counters and state (prepull_images calls it).
# image_cache_restore <node> <image>
#   Returns 0 when it imported the image from the cache into the node and the node now has it with
#   the recorded digest. Returns 1 on a miss, a failed import or a digest mismatch, after removing
#   the bad entry (and, on a mismatch, the imported image); the caller then pulls. When the CRI does
#   not see an imported image, it keeps the entry (its bytes are fine) and stops using the cache
#   for the rest of the run, so later nodes pull at once.
# image_cache_save <node> <image>
#   After a pull: fetches the image's layer blobs again (see the comment in the function), then
#   exports the image from the node into the cache, with its digest. Does nothing when the entry
#   exists. Always returns 0; a failure is logged with its error and leaves no partial entry.
# image_cache_mark_complete <node> <images>
#   Writes <dir>/complete when every image (one per line) has an entry for the node's platform.
#   CI saves the cache only when this file exists, so a partial cache is never saved.
#
# Needs: log() and PREPULL_PROVIDER (prepull.sh). IMAGE_CACHE_DIR: absolute path, or empty for off.

IMAGE_CACHE_DIR="${IMAGE_CACHE_DIR:-}"
IMAGE_CACHE_RESTORED=0
IMAGE_CACHE_EXPORTED=0
# Set to 1 for the rest of a run when the CRI does not see an imported image.
IMAGE_CACHE_DIR_BROKEN=0
# "<node> <snapshotter>" lines, one per node already asked.
_IMAGE_CACHE_SNAPSHOTTERS=""
# Where the export is written inside the node before it is copied out.
IMAGE_CACHE_NODE_TMP="/tmp/keelson-image-cache.tar"

_image_cache_sha256() {
  if command -v sha256sum >/dev/null; then
    printf '%s' "$1" | sha256sum | cut -d' ' -f1
  else
    printf '%s' "$1" | shasum -a 256 | cut -d' ' -f1
  fi
}

# _image_cache_sha256_file <file>: the sha256 of a file's bytes.
_image_cache_sha256_file() {
  if command -v sha256sum >/dev/null; then
    sha256sum "$1" | cut -d' ' -f1
  else
    shasum -a 256 "$1" | cut -d' ' -f1
  fi
}

image_cache_check_dir() {
  [[ -z "$IMAGE_CACHE_DIR" || "$IMAGE_CACHE_DIR" == /* ]] \
    || die "IMAGE_CACHE_DIR must be an absolute path, not '$IMAGE_CACHE_DIR'"
}

image_cache_reset() {
  IMAGE_CACHE_RESTORED=0
  IMAGE_CACHE_EXPORTED=0
  IMAGE_CACHE_DIR_BROKEN=0
  _IMAGE_CACHE_SNAPSHOTTERS=""
}

# _image_cache_parse_snapshotter: reads `containerd config dump` on stdin and prints the CRI
# snapshotter. containerd 2 (config version 3) has it in [plugins.'io.containerd.cri.v1.images'];
# containerd 1.x (version 2) in [plugins."io.containerd.grpc.v1.cri".containerd]. Default overlayfs.
_image_cache_parse_snapshotter() {
  awk -v q="'" '
    /^[[:space:]]*\[/ { sec = $0; gsub("[[:space:]\"" q "]", "", sec); next }
    (sec == "[plugins.io.containerd.cri.v1.images]" || sec == "[plugins.io.containerd.grpc.v1.cri.containerd]") \
      && $1 == "snapshotter" && $2 == "=" {
      v = $3; gsub("[\"" q "]", "", v)
      if (v != "") { print v; found = 1; exit }
    }
    END { if (!found) print "overlayfs" }
  '
}

# _image_cache_snapshotter <node>: sets IMAGE_CACHE_SNAPSHOTTER to the CRI snapshotter of a node,
# asked once per node per run. Not called in $(...), so that the memo survives.
_image_cache_snapshotter() {
  local snap
  snap="$(awk -v n="$1" '$1 == n { print $2; exit }' <<<"$_IMAGE_CACHE_SNAPSHOTTERS")"
  if [[ -z "$snap" ]]; then
    snap="$("$PREPULL_PROVIDER" exec "$1" containerd config dump </dev/null 2>/dev/null \
      | _image_cache_parse_snapshotter)"
    [[ "$snap" =~ ^[A-Za-z0-9._-]+$ ]] || snap=overlayfs
    _IMAGE_CACHE_SNAPSHOTTERS+="$1 $snap"$'\n'
  fi
  IMAGE_CACHE_SNAPSHOTTER="$snap"
}

image_cache_platform_of_arch() {
  case "$1" in
    x86_64 | amd64) echo linux/amd64 ;;
    aarch64 | arm64) echo linux/arm64 ;;
    *) return 1 ;;
  esac
}

image_cache_platform() {
  local arch
  arch="$("$PREPULL_PROVIDER" exec "$1" uname -m </dev/null 2>/dev/null)" || return 1
  image_cache_platform_of_arch "$arch"
}

# _image_cache_digest <node> <image>: the digest containerd records for the image in the node.
_image_cache_digest() {
  "$PREPULL_PROVIDER" exec "$1" ctr -n k8s.io images ls </dev/null 2>/dev/null \
    | awk -v r="$2" '$1 == r { print $3; exit }'
}

# _image_cache_entry <image> <platform>: prints the entry path without its extension.
_image_cache_entry() {
  printf '%s/%s\n' "$IMAGE_CACHE_DIR" "$(_image_cache_sha256 "$1 $2")"
}

image_cache_restore() {
  local node="$1" image="$2" platform entry want ref plat got snap
  [[ -n "$IMAGE_CACHE_DIR" ]] || return 1
  [[ "$IMAGE_CACHE_DIR_BROKEN" == 1 ]] && return 1
  if ! platform="$(image_cache_platform "$node")"; then
    log "image cache: cannot tell the platform of $node; pulling $image"
    return 1
  fi
  entry="$(_image_cache_entry "$image" "$platform")"
  if [[ ! -s "$entry.tar" || ! -s "$entry.digest" ]]; then
    log "image cache: miss for $image ($platform); pulling it on $node"
    return 1
  fi
  read -r ref plat want _ <"$entry.digest" || true
  if [[ "$ref" != "$image" || "$plat" != "$platform" || ! "$want" =~ ^sha256:[0-9a-f]{64}$ ]] \
    || [[ "$image" == *@sha256:* && "$want" != "${image##*@}" ]]; then
    log "image cache: the entry for $image ($platform) is not valid; removing it and pulling on $node"
    rm -f "$entry.tar" "$entry.digest"
    return 1
  fi
  _image_cache_snapshotter "$node"
  snap="$IMAGE_CACHE_SNAPSHOTTER"
  if ! "$PREPULL_PROVIDER" exec -i "$node" ctr -n k8s.io images import --platform "$platform" \
    --snapshotter "$snap" - <"$entry.tar" >/dev/null 2>&1; then
    log "image cache: import of $image into $node failed; removing the entry and pulling"
    rm -f "$entry.tar" "$entry.digest"
    return 1
  fi
  got="$(_image_cache_digest "$node" "$image")"
  if [[ "$got" != "$want" ]]; then
    log "image cache: $image on $node has digest '${got:-none}' after the import, expected $want; deleting it and pulling"
    "$PREPULL_PROVIDER" exec "$node" ctr -n k8s.io images rm "$image" >/dev/null 2>&1 </dev/null || true
    rm -f "$entry.tar" "$entry.digest"
    return 1
  fi
  # The kubelet asks the CRI, not ctr; make sure the CRI sees the imported image.
  if ! "$PREPULL_PROVIDER" exec "$node" crictl inspecti "$image" >/dev/null 2>&1 </dev/null; then
    log "image cache: the CRI on $node does not see the imported $image; pulling, and not using the cache for the rest of this run"
    IMAGE_CACHE_DIR_BROKEN=1
    return 1
  fi
  log "image cache: restored $image on $node ($want)"
  IMAGE_CACHE_RESTORED=$(( IMAGE_CACHE_RESTORED + 1 ))
  return 0
}

image_cache_save() {
  local node="$1" image="$2" platform entry digest err=""
  [[ -n "$IMAGE_CACHE_DIR" ]] || return 0
  platform="$(image_cache_platform "$node")" || return 0
  entry="$(_image_cache_entry "$image" "$platform")"
  [[ -s "$entry.tar" && -s "$entry.digest" ]] && return 0
  digest="$(_image_cache_digest "$node" "$image")"
  if [[ ! "$digest" =~ ^sha256:[0-9a-f]{64}$ ]]; then
    log "image cache: warning: no digest for $image on $node; not caching it"
    return 0
  fi
  # Kind's containerd config sets discard_unpacked_layers = true: after `crictl pull` the node keeps
  # the unpacked snapshots but deletes the compressed layer blobs, and `ctr images export` needs
  # them. So fetch the node platform's content again first (one try; a failure only skips the
  # cache). On a miss this asks the registry for the layers twice on this node, and not at all on
  # the other nodes, which import the export.
  if ! mkdir -p "$IMAGE_CACHE_DIR"; then
    err="cannot create $IMAGE_CACHE_DIR"
  elif ! err="$("$PREPULL_PROVIDER" exec "$node" timeout "$PREPULL_PULL_TIMEOUT" \
    ctr -n k8s.io content fetch --platform "$platform" "$image" 2>&1 >/dev/null </dev/null)"; then
    err="content fetch: $err"
  elif ! err="$("$PREPULL_PROVIDER" exec "$node" ctr -n k8s.io images export --platform "$platform" \
    "$IMAGE_CACHE_NODE_TMP" "$image" 2>&1 >/dev/null </dev/null)"; then
    err="export: $err"
  elif ! "$PREPULL_PROVIDER" exec "$node" cat "$IMAGE_CACHE_NODE_TMP" >"$entry.tar.part" 2>/dev/null </dev/null \
    || [[ ! -s "$entry.tar.part" ]]; then
    err="could not copy the archive out of the node"
  elif ! mv "$entry.tar.part" "$entry.tar" \
    || ! printf '%s %s %s\n' "$image" "$platform" "$digest" >"$entry.digest"; then
    err="could not write the entry"
  else
    err=""
  fi
  if [[ -z "$err" ]]; then
    log "image cache: exported $image ($platform, $digest)"
    IMAGE_CACHE_EXPORTED=$(( IMAGE_CACHE_EXPORTED + 1 ))
  else
    err="${err//$'\n'/ }"
    log "image cache: warning: export of $image from $node failed; not caching it (${err:0:300})"
    rm -f "$entry.tar.part" "$entry.tar" "$entry.digest" 2>/dev/null || true
  fi
  "$PREPULL_PROVIDER" exec "$node" rm -f "$IMAGE_CACHE_NODE_TMP" >/dev/null 2>&1 </dev/null || true
  return 0
}

image_cache_mark_complete() {
  local node="$1" images="$2" platform image entry
  [[ -n "$IMAGE_CACHE_DIR" ]] || return 0
  rm -f "$IMAGE_CACHE_DIR/complete" 2>/dev/null || true
  platform="$(image_cache_platform "$node")" || return 0
  while IFS= read -r image; do
    entry="$(_image_cache_entry "$image" "$platform")"
    [[ -s "$entry.tar" && -s "$entry.digest" ]] || return 0
  done <<<"$images"
  : >"$IMAGE_CACHE_DIR/complete" 2>/dev/null || true
}
