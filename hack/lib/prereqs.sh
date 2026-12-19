#!/usr/bin/env bash
# Sourced by hack/kind-up.sh and hack/doctor.sh (#195). Not run on its own.
# Shared prerequisite facts, so both scripts check the same versions and limits.

# Upstream's inotify values: kubeflow/manifests README prerequisites and
# tests/install_KinD_create_KinD_cluster_install_kustomize.sh. Below them istio-cni-node crash-loops on Kind.
INOTIFY_MIN_INSTANCES=2280
INOTIFY_MIN_WATCHES=1255360
# shellcheck disable=SC2034  # used by the scripts that source this file
UPSTREAM_SCRIPT_REL="tests/install_KinD_create_KinD_cluster_install_kustomize.sh"

# upstream_tag <root>: upstream.manifestsRef from values.yaml (the same key the Makefile reads).
upstream_tag() {
  awk '/^upstream:/{u=1; next} /^[^[:space:]#]/{u=0} u && $1=="manifestsRef:"{gsub(/"/,"",$2); print $2; exit}' \
    "$1/charts/keelson/values.yaml"
}

# upstream_kind_version <upstream test script>: its KIND_VERSION, for example v0.33.0.
upstream_kind_version() {
  sed -nE 's/^KIND_VERSION="(v[0-9.]+)".*/\1/p' "$1" | head -n1
}

# upstream_node_image <upstream test script>: the image of its KIND_NODE_IMAGE line, in either form
# upstream has used (upstream-fact: 26.10.0 uses the first): KIND_NODE_IMAGE="${KIND_NODE_IMAGE:-kindest/node:...}" or
# KIND_NODE_IMAGE="kindest/node:..." (26.03.1) (#284). First match only; empty if neither.
# It does not check the digest: hack/kind-up.sh refuses an image without @sha256: itself.
upstream_node_image() {
  sed -nE -e 's/^KIND_NODE_IMAGE="\$\{KIND_NODE_IMAGE:-([^}"]+)\}".*/\1/p;t' \
    -e 's/^KIND_NODE_IMAGE="([^$"]+)".*/\1/p' "$1" | head -n1
}

# installed_kind_version: the vX.Y.Z of the kind on PATH, empty if it can't be parsed.
installed_kind_version() {
  kind version | sed -nE 's/^kind (v[0-9]+\.[0-9]+\.[0-9]+).*/\1/p'
}

# version_at_least <want> <have>: true when have >= want (sort -V).
version_at_least() {
  [[ "$(printf '%s\n' "$1" "$2" | sort -V | head -n1)" == "$1" ]]
}

# read_inotify: sets inotify_instances and inotify_watches (0 when unreadable).
# inotify_low: true when either is below upstream's value. Linux only.
read_inotify() {
  inotify_instances="$(sysctl -n fs.inotify.max_user_instances 2>/dev/null || echo 0)"
  inotify_watches="$(sysctl -n fs.inotify.max_user_watches 2>/dev/null || echo 0)"
}
inotify_low() {
  (( inotify_instances < INOTIFY_MIN_INSTANCES || inotify_watches < INOTIFY_MIN_WATCHES ))
}
