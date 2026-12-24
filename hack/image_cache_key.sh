#!/usr/bin/env bash
# Prints the actions/cache key of the engine image cache (#250), for .github/workflows/e2e.yaml.
#
# The key is made of what decides the cached bytes:
#   - the platform of the Kind nodes (linux/<arch of this host>; Kind nodes run on the host's arch),
#   - the engine (KEELSON_ENGINE, as in hack/kind-up.sh: argocd, the default, or flux),
#   - the sha256 of its pinned install.yaml (ARGOCD_INSTALL_SHA256 or FLUX_INSTALL_SHA256 there),
#   - the sha256 of its image references, one per line, sorted (manifest_images in prepull.sh),
#   - the month (UTC, YYYY-MM).
# A new engine version, a new image or another arch gives a new key, so a stale entry is never
# restored. The workflow restores by the exact key only (no restore-keys). Saved keys are never
# overwritten, and an upstream tag can be rebuilt under the same name (the Docker official redis
# image is). The month makes main save a fresh entry from an upstream pull at least once a month.
#
# Usage: hack/image_cache_key.sh [install.yaml]
#   With no file, downloads install.yaml at the pinned version and checks its sha256, like kind-up.
#   IMAGE_CACHE_HOST_ARCH overrides `uname -m`, IMAGE_CACHE_MONTH the month (tests only).
# Exits non-zero when the manifest does not match the pin or the arch has no cache. CI then runs
# without the cache: the cache is never the only path to an image.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
log() { printf '==> %s\n' "$*" >&2; }
die() { printf 'error: %s\n' "$*" >&2; exit 1; }
tmp=""
trap '[[ -z "$tmp" ]] || rm -rf "$tmp"' EXIT
# shellcheck source=hack/lib/prepull.sh
source "$ROOT/hack/lib/prepull.sh"

pin() { sed -n "s/^$1=\"\\([^\"]*\\)\".*/\\1/p" "$ROOT/hack/kind-up.sh" | head -n1; }
engine="${KEELSON_ENGINE:-argocd}"
case "$engine" in
  argocd) label=ArgoCD var=ARGOCD ;;
  flux) label=Flux var=FLUX ;;
  *) die "KEELSON_ENGINE must be argocd or flux, not '$engine'" ;;
esac
version="$(pin "${var}_VERSION")"
want="$(pin "${var}_INSTALL_SHA256")"
[[ -n "$version" && "$want" =~ ^[0-9a-f]{64}$ ]] || die "could not read ${var}_VERSION and ${var}_INSTALL_SHA256 from hack/kind-up.sh"
if [[ "$engine" == flux ]]; then
  url="https://github.com/fluxcd/flux2/releases/download/${version}/install.yaml"
else
  url="https://raw.githubusercontent.com/argoproj/argo-cd/${version}/manifests/install.yaml"
fi

file="${1:-}"
if [[ -z "$file" ]]; then
  tmp="$(mktemp -d)"
  file="$tmp/install.yaml"
  curl -fsSL --retry 5 --retry-all-errors --retry-delay 5 --connect-timeout 20 --max-time 300 "$url" -o "$file" \
    || die "could not download $label $version install.yaml"
fi
got="$(_image_cache_sha256_file "$file")"
[[ "$got" == "$want" ]] || die "$label $version install.yaml sha256 is $got, expected $want"

platform="$(image_cache_platform_of_arch "${IMAGE_CACHE_HOST_ARCH:-$(uname -m)}")" \
  || die "no image cache for arch ${IMAGE_CACHE_HOST_ARCH:-$(uname -m)}"
images="$(manifest_images "$file")"
[[ -n "$images" ]] || die "no image: fields found in $file"
refs="$(_image_cache_sha256 "$images")"
month="${IMAGE_CACHE_MONTH:-$(date -u +%Y-%m)}"
[[ "$month" =~ ^[0-9]{4}-[0-9]{2}$ ]] || die "IMAGE_CACHE_MONTH must be YYYY-MM, not '$month'"
echo "kind-up-${engine}-images-v1-${month}-${platform//\//-}-${want}-${refs}"
