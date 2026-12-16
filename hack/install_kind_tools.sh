#!/usr/bin/env bash
# Install kind and kubectl for the CI e2e jobs (#259), in place of helm/kind-action.
# Each binary is downloaded with the #208 retry flags and checked against a sha256 pinned here.
# A download that fails, or comes back empty or short (an HTTP 200 that curl --retry does not
# retry), counts as one attempt. After 3 failed attempts for a binary the script exits 1, and it
# installs nothing: both binaries are verified before either is installed.
#
# Time bound: --retry-max-time 300 stops new curl retries after 300 s, and --max-time 120 caps the
# try in flight, so one curl call takes at most about 420 s. In the very worst case (every try
# hangs) that is 3 attempts x 420 s + 2 pauses per binary, about 43 minutes for both. A normal
# run takes a few seconds.
#
# Usage: hack/install_kind_tools.sh <dest-dir>
# Then put <dest-dir> first on PATH. Linux x86_64 only. Local runs do not need this script:
# hack/kind-up.sh uses the kind and kubectl already on PATH.
set -euo pipefail

# Follow KIND_VERSION and the kindest/node image tag (kubectl is derived from it) in upstream's
# tests/install_KinD_create_KinD_cluster_install_kustomize.sh at the pinned tag.
# hack/test_install_kind_tools.sh fails when they drift, if .cache/upstream is present (locally and
# in /upstream-bump; CI skips it). The sha256 values come from the release
# files kind-linux-amd64.sha256sum and kubectl.sha256, checked against the downloaded binaries.
KIND_VERSION=v0.33.0
KIND_SHA256=aee6151561422756b764a4ae28e7f44cda5af5a9eead3cc9985112b1de8d8e0d
KUBECTL_VERSION=v1.37.0
KUBECTL_SHA256=6129359f4e1f3848a5572ccb0b26cf28b8ca08cef38c95a765b2f64a2c961a2f

KIND_URL="https://github.com/kubernetes-sigs/kind/releases/download/${KIND_VERSION}/kind-linux-amd64"
KUBECTL_URL="https://dl.k8s.io/release/${KUBECTL_VERSION}/bin/linux/amd64/kubectl"
ATTEMPTS=3
# Seconds between attempts. The offline test sets it to 0.
PAUSE="${INSTALL_KIND_TOOLS_PAUSE:-10}"

log() { printf 'install_kind_tools: %s\n' "$*" >&2; }
die() { log "error: $*"; exit 1; }

if [[ $# -ne 1 || -z "${1:-}" ]]; then
  echo "usage: $0 <dest-dir>" >&2
  exit 2
fi
dest="$1"

os="$(uname -s)"
machine="$(uname -m)"
if [[ "$os" != Linux || "$machine" != x86_64 ]]; then
  die "only Linux x86_64 is supported; this machine is $os $machine"
fi

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

# fetch <bin> <url> <sha256>: download to $work/<bin> and verify it, or exit 1.
fetch() {
  local bin="$1" url="$2" sha="$3" n rc got
  for ((n = 1; n <= ATTEMPTS; n++)); do
    rm -f "$work/$bin"
    rc=0
    curl -fsSL --retry 5 --retry-all-errors --retry-delay 5 --retry-max-time 300 --connect-timeout 20 --max-time 120 "$url" -o "$work/$bin" || rc=$?
    if [[ "$rc" -eq 0 ]]; then
      if echo "$sha  $work/$bin" | sha256sum -c --status -; then
        log "$bin: checksum OK"
        return 0
      fi
      # A missing -o file (curl exit 0 with no output) is one failed attempt, not a script exit.
      got="$(sha256sum "$work/$bin" 2>/dev/null | cut -d' ' -f1)" || got=missing
      log "attempt $n/$ATTEMPTS: sha256 mismatch for $bin (got $got)"
    else
      printf 'install_kind_tools: attempt %d/%d: download failed for %s (curl exit %d)\n' \
        "$n" "$ATTEMPTS" "$bin" "$rc" >&2
    fi
    rm -f "$work/$bin"
    if [[ "$n" -lt "$ATTEMPTS" ]]; then
      sleep "$PAUSE"
    fi
  done
  die "$bin: no verified download after $ATTEMPTS attempts from $url; nothing installed"
}

fetch kind "$KIND_URL" "$KIND_SHA256"
fetch kubectl "$KUBECTL_URL" "$KUBECTL_SHA256"

mkdir -p "$dest"
install -m 0755 "$work/kind" "$dest/kind"
install -m 0755 "$work/kubectl" "$dest/kubectl"
log "installed kind $KIND_VERSION and kubectl $KUBECTL_VERSION into $dest"
