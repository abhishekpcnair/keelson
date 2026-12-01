#!/usr/bin/env bash
# Sourced by hack/kind-up.sh (#251). Not run on its own.
#
# An opt-in local pull-through image cache for Kind, for a developer's laptop. `make kind-down`
# deletes the nodes and every image in them, so each `make kind-up` and `make e2e` downloads many
# GB again. With KIND_CACHE=1, kind-up starts one `registry:2` proxy container per upstream
# registry and points each node's containerd at it. The proxies keep the image bytes in a Docker
# volume, and they survive `make kind-down`. `make kind-cache-down` deletes them and their volumes.
#
# Rules (Advisor ruling B on #228, amended condition 4; binding conditions of #251):
# - Off unless KIND_CACHE=1. Dev only: KIND_CACHE lives in hack/ and the Makefile only. The chart,
#   the modules, the golden tests, rendered output and the CI workflows never mention it
#   (hack/check_rules.py K1).
# - No image reference changes. Manifests keep the upstream registry, repository, tag and digest.
#   containerd sends the pull to the proxy through its registry host config, and the proxy fetches
#   from that same upstream registry. containerd checks every blob against its digest.
# - Upstream stays the fallback. Each hosts.toml lists the proxy first and the upstream registry as
#   `server`. When the proxy is stopped or fails, containerd pulls from upstream. A cache problem
#   never fails kind-up: it logs a warning and that registry is pulled from upstream.
# - Proof runs have the cache off (the owner's laptop proof and any release proof). With the cache
#   off, kind-up removes the cache config that an earlier KIND_CACHE=1 run left in an existing
#   cluster, and says that the images already in its nodes came from the cache.
#
# One proxy per registry, because a registry:2 proxy serves one upstream (proxy.remoteurl). The
# registries are in hack/kind_cache_registries.txt (hack/kind_cache.py, from hack/list_images.py).
# A registry not listed there is pulled from upstream, as without the cache.
#
# containerd config. Kind node images from kind v0.27.0 on set containerd's registry
# `config_path` to /etc/containerd/certs.d, so kind-up does not patch the cluster config: the
# cluster is created the same way with the cache on or off. kind-up checks the setting in each
# node (`containerd config dump`) and skips the cache on a node without it. containerd reads
# hosts.toml on each pull, so no restart is needed.
#
# kind_cache_enabled
#   Returns 0 when KIND_CACHE is 1, 1 when it is empty or 0. Dies on any other value.
# kind_cache_name <registry>
#   The proxy's container and volume name: keelson-cache-<registry, dots as dashes>.
# kind_cache_upstream <registry>
#   The URL the proxy and the fallback use: https://registry-1.docker.io for docker.io,
#   https://<registry> otherwise.
# kind_cache_hosts_toml <registry>
#   Prints the node's /etc/containerd/certs.d/<registry>/hosts.toml: the proxy, then upstream.
# kind_cache_start
#   Starts (or keeps) one proxy per listed registry and sets KIND_CACHE_ACTIVE to the registries
#   whose proxy runs. Recreates a proxy whose image is not KIND_CACHE_IMAGE; keeps its volume.
# kind_cache_configure <cluster>
#   Connects each running proxy to the `kind` network, then writes the hosts.toml of each active
#   registry into each node. Sets KIND_CACHE_NODES to the number of nodes that use the cache.
# kind_cache_clear <cluster>
#   Removes the hosts.toml files that this file wrote (first line KIND_CACHE_MARKER) from each node.
#   Prints the node and path of each one removed.
#
# Needs: log() and die() (kind-up.sh defines them), and kind on PATH. KIND_CACHE_PROVIDER is
# docker or podman (default docker).

KIND_CACHE_PROVIDER="${KIND_CACHE_PROVIDER:-docker}"
# Upstream registry 2.8.3, pinned by tag and digest (rule 3; `registry:2` floats). The same pin as
# tests/e2e/registry.yaml; bump both together (hack/test_kind_cache.sh checks it).
KIND_CACHE_IMAGE="docker.io/library/registry:2.8.3@sha256:a3d8aaa63ed8681a604f1dea0aa03f100d5895b6a58ace528858a7b332415373"
KIND_CACHE_LABEL="io.keelson.kind-cache=251"
KIND_CACHE_MARKER="# keelson-kind-cache (hack/lib/kind_cache.sh, #251)"
KIND_CACHE_CERTS_D="/etc/containerd/certs.d"
KIND_CACHE_REGISTRIES_FILE="${KIND_CACHE_REGISTRIES_FILE:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/kind_cache_registries.txt}"
KIND_CACHE_ACTIVE=""
KIND_CACHE_NODES=0

kind_cache_enabled() {
  case "${KIND_CACHE:-}" in
    1) return 0 ;;
    ""|0) return 1 ;;
    *) die "KIND_CACHE must be 1 (cache on) or empty or 0 (off), got '${KIND_CACHE}'" ;;
  esac
}

kind_cache_name() { printf 'keelson-cache-%s\n' "${1//./-}"; }

kind_cache_upstream() {
  if [[ "$1" == "docker.io" ]]; then echo "https://registry-1.docker.io"; else echo "https://$1"; fi
}

kind_cache_hosts_toml() {
  cat <<EOF
$KIND_CACHE_MARKER
# The proxy first. containerd falls back to server (upstream) when the proxy fails.
server = "$(kind_cache_upstream "$1")"

[host."http://$(kind_cache_name "$1"):5000"]
  capabilities = ["pull", "resolve"]
EOF
}

kind_cache_registries() {
  [[ -f "$KIND_CACHE_REGISTRIES_FILE" ]] || return 0
  sed -e 's/#.*//' -e 's/[[:space:]]//g' "$KIND_CACHE_REGISTRIES_FILE" | grep -v '^$' || true
}

# _kind_cache_ensure <registry>: returns 0 when the registry's proxy runs.
_kind_cache_ensure() {
  local reg="$1" name image state p="$KIND_CACHE_PROVIDER"
  name="$(kind_cache_name "$reg")"
  image="$("$p" inspect -f '{{.Config.Image}}' "$name" 2>/dev/null || true)"
  if [[ -n "$image" && "$image" != "$KIND_CACHE_IMAGE" ]]; then
    log "image cache: recreating $name (image $image is not the pinned one; its volume is kept)"
    "$p" rm -f "$name" >/dev/null 2>&1 || true
    image=""
  fi
  if [[ -z "$image" ]]; then
    "$p" volume inspect "$name" >/dev/null 2>&1 \
      || "$p" volume create --label "$KIND_CACHE_LABEL" "$name" >/dev/null 2>&1 || return 1
    "$p" run -d --name "$name" --label "$KIND_CACHE_LABEL" --restart unless-stopped \
      -v "$name:/var/lib/registry" \
      -e "REGISTRY_PROXY_REMOTEURL=$(kind_cache_upstream "$reg")" \
      "$KIND_CACHE_IMAGE" >/dev/null 2>&1 || return 1
  fi
  state="$("$p" inspect -f '{{.State.Running}}' "$name" 2>/dev/null || true)"
  if [[ "$state" != "true" ]]; then
    "$p" start "$name" >/dev/null 2>&1 || return 1
  fi
}

kind_cache_start() {
  local reg
  KIND_CACHE_ACTIVE=""
  for reg in $(kind_cache_registries); do
    if _kind_cache_ensure "$reg"; then
      KIND_CACHE_ACTIVE+="${KIND_CACHE_ACTIVE:+ }$reg"
    else
      log "warning: image cache: could not start the proxy for $reg; its images are pulled from upstream"
    fi
  done
  [[ -n "$KIND_CACHE_ACTIVE" ]] \
    || log "warning: image cache: no proxy runs (is $KIND_CACHE_REGISTRIES_FILE empty?); every image is pulled from upstream"
}

kind_cache_configure() {
  local cluster="$1" p="$KIND_CACHE_PROVIDER" reg name nets node nodes active="" path
  for reg in $KIND_CACHE_ACTIVE; do
    name="$(kind_cache_name "$reg")"
    nets="$("$p" inspect -f '{{range $k, $v := .NetworkSettings.Networks}}{{$k}} {{end}}' "$name" 2>/dev/null || true)"
    if [[ " $nets " != *" kind "* ]] && ! "$p" network connect kind "$name" >/dev/null 2>&1; then
      log "warning: image cache: could not connect $name to the 'kind' network; $reg is pulled from upstream"
      continue
    fi
    active+="${active:+ }$reg"
  done
  KIND_CACHE_ACTIVE="$active"
  KIND_CACHE_NODES=0
  [[ -n "$active" ]] || return 0
  nodes="$(kind get nodes --name "$cluster")" || die "could not list the nodes of Kind cluster $cluster"
  for node in $nodes; do
    if ! "$p" exec "$node" containerd config dump 2>/dev/null </dev/null \
        | grep -qE "^[[:space:]]*config_path = \"$KIND_CACHE_CERTS_D\""; then
      log "warning: image cache: node $node has no containerd config_path $KIND_CACHE_CERTS_D (kind older than v0.27.0?); it pulls from upstream"
      continue
    fi
    for reg in $active; do
      path="$KIND_CACHE_CERTS_D/$reg/hosts.toml"
      # Never replace a hosts.toml that this file did not write.
      if "$p" exec "$node" sh -c 'test -f "$1" && ! head -n1 "$1" | grep -qF "$2"' _ "$path" "$KIND_CACHE_MARKER" </dev/null; then
        log "warning: image cache: node $node already has $path (not ours); $reg is pulled as it says"
        continue
      fi
      kind_cache_hosts_toml "$reg" | "$p" exec -i "$node" sh -c 'mkdir -p "$(dirname "$1")" && cat > "$1"' _ "$path" \
        || log "warning: image cache: could not write $path in node $node; $reg is pulled from upstream there"
    done
    KIND_CACHE_NODES=$((KIND_CACHE_NODES + 1))
  done
}

kind_cache_clear() {
  local cluster="$1" p="$KIND_CACHE_PROVIDER" node nodes
  nodes="$(kind get nodes --name "$cluster" 2>/dev/null)" || return 0
  for node in $nodes; do
    "$p" exec "$node" sh -c 'for f in "$1"/*/hosts.toml; do
        [ -f "$f" ] && head -n1 "$f" | grep -qF "$2" && rm -f "$f" && echo "$f"
      done; true' _ "$KIND_CACHE_CERTS_D" "$KIND_CACHE_MARKER" </dev/null 2>/dev/null \
      | sed "s|^|$node |" || true
  done
}
