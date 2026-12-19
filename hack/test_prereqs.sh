#!/usr/bin/env bash
# Offline test for upstream_node_image in hack/lib/prereqs.sh (#284): it reads upstream's pinned
# KIND_NODE_IMAGE line with or without the ${KIND_NODE_IMAGE:-...} default. Needs no cluster.
# Run: hack/test_prereqs.sh
set -euo pipefail
cd "$(dirname "$0")/.."
# shellcheck source=hack/lib/prereqs.sh
source hack/lib/prereqs.sh
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
fails=0
check() { if eval "$2"; then echo "ok   $1"; else echo "FAIL $1"; fails=1; fi; }

img='kindest/node:v1.37.0@sha256:a1ed56cfb0e7b93589bdf97c8cd566405a265939e3620fc4f5de89adff580ae5'
printf '%s\n' '#!/bin/bash' 'KIND_VERSION="v0.33.0"' "KIND_NODE_IMAGE=\"\${KIND_NODE_IMAGE:-$img}\"" \
  'KUBECTL_VERSION="${KUBECTL_VERSION:-$(echo "${KIND_NODE_IMAGE}")}"' '  image: ${KIND_NODE_IMAGE}' > "$tmp/default.sh"
printf '%s\n' '#!/bin/bash' 'KIND_VERSION="v0.31.0"' "KIND_NODE_IMAGE=\"$img\" # pinned" \
  '  image: ${KIND_NODE_IMAGE}' > "$tmp/plain.sh"
printf '%s\n' 'KIND_NODE_IMAGE="kindest/node:v1.37.0"' > "$tmp/tag-only.sh"
printf '%s\n' 'KIND_NODE_IMAGE="${KIND_NODE_IMAGE:-kindest/node:v1.37.0}"' > "$tmp/tag-only-default.sh"
printf '%s\n' '#!/bin/bash' 'NODE="kindest/node:v1.37.0"' '  image: ${KIND_NODE_IMAGE}' > "$tmp/none.sh"
printf '%s\n' 'KIND_NODE_IMAGE="${KIND_NODE_IMAGE}"' > "$tmp/self.sh"

check "the \${KIND_NODE_IMAGE:-...} form gives the pinned image" '[[ "$(upstream_node_image "$tmp/default.sh")" == "$img" ]]'
check "the plain form gives the same image" '[[ "$(upstream_node_image "$tmp/plain.sh")" == "$img" ]]'
check "a tag without a digest comes back as is (plain form)" '[[ "$(upstream_node_image "$tmp/tag-only.sh")" == kindest/node:v1.37.0 ]]'
check "a tag without a digest comes back as is (default form)" '[[ "$(upstream_node_image "$tmp/tag-only-default.sh")" == kindest/node:v1.37.0 ]]'
check "no KIND_NODE_IMAGE line gives nothing" '[[ -z "$(upstream_node_image "$tmp/none.sh")" ]]'
check "a line that only expands the variable gives nothing" '[[ -z "$(upstream_node_image "$tmp/self.sh")" ]]'
tag_only="$(upstream_node_image "$tmp/tag-only.sh")"
check "kind-up's digest test refuses the tag-only image" '[[ "$tag_only" != *@sha256:* ]]'
check "kind-up's digest test accepts the pinned image" '[[ "$(upstream_node_image "$tmp/plain.sh")" == *@sha256:* ]]'
# kind-up.sh refuses a node image without a digest; keep the reader and that guard together.
check "kind-up.sh reads the image with upstream_node_image" 'grep -q "upstream_node_image \"\$upstream_script\"" hack/kind-up.sh'
check "kind-up.sh still refuses an image without @sha256:" "grep -qF '[[ \"\$KIND_NODE_IMAGE\" == *@sha256:* ]] || die' hack/kind-up.sh"
exit "$fails"
