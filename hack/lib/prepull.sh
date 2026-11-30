#!/usr/bin/env bash
# Sourced by hack/kind-up.sh (#228). Not run on its own.
#
# Registries rate-limit anonymous pulls (public.ecr.aws returns 429 to GitHub runners), and the
# kubelet in Kind does not retry long enough. So kind-up pulls the images of a pinned,
# checksum-verified manifest on the host, with retries, and loads them into the Kind nodes.
# Image names, tags and digests stay exactly as the manifest pins them (rule 2).
#
# manifest_images <file>
#   Prints each distinct image in the manifest's `image:` fields, one per line, sorted.
# pull_with_retry <image>
#   Runs `$PREPULL_PROVIDER pull <image>` up to PREPULL_TRIES times (default 5). Waits
#   PREPULL_DELAY seconds (default 8) after the first failure and doubles it each time:
#   8+16+32+64 = 120s at most. Returns non-zero if every try fails.
# prepull_images <file> <cluster>
#   Pulls every image of the manifest and loads it into the Kind cluster. Stops kind-up with a
#   clear message if a pull fails after all tries.
# prefer_local_images <file>
#   Rewrites `imagePullPolicy: Always` to `IfNotPresent` in the (temporary) manifest file, so the
#   kubelet uses the loaded image instead of asking the registry again.
#
# Needs: log() and die() (kind-up.sh defines them). PREPULL_PROVIDER is docker or podman
# (default docker). If hack/lib/ksn.sh was sourced (#212), the failure carries KSN-002.

PREPULL_PROVIDER="${PREPULL_PROVIDER:-docker}"
PREPULL_TRIES="${PREPULL_TRIES:-5}"
PREPULL_DELAY="${PREPULL_DELAY:-8}"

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

pull_with_retry() {
  local image="$1" try delay="$PREPULL_DELAY"
  for (( try = 1; try <= PREPULL_TRIES; try++ )); do
    if "$PREPULL_PROVIDER" pull "$image" >/dev/null; then return 0; fi
    if (( try < PREPULL_TRIES )); then
      log "pull of $image failed (try $try of $PREPULL_TRIES); retrying in ${delay}s"
      sleep "$delay"
      delay=$(( delay * 2 ))
    fi
  done
  return 1
}

prepull_images() {
  local file="$1" cluster="$2" image images msg archive
  images="$(manifest_images "$file")"
  [[ -n "$images" ]] || die "no image: fields found in $file; cannot pre-pull its images"
  while IFS= read -r image; do
    log "Pre-pulling $image"
    if ! pull_with_retry "$image"; then
      msg="could not pull $image after $PREPULL_TRIES tries (registry rate limit or network?). Wait a few minutes and rerun 'make kind-up'; it is safe to rerun."
      if declare -F ksn >/dev/null; then msg="$(ksn KSN-002 "$msg")"; fi
      die "$msg"
    fi
    if [[ "$PREPULL_PROVIDER" == "docker" ]]; then
      kind load docker-image --name "$cluster" "$image" >/dev/null
    else
      # kind load docker-image needs docker; other providers go through an archive.
      archive="$(mktemp)"
      "$PREPULL_PROVIDER" save -o "$archive" "$image" >/dev/null
      kind load image-archive --name "$cluster" "$archive" >/dev/null
      rm -f "$archive"
    fi
  done <<<"$images"
}

prefer_local_images() {
  local file="$1"
  # purpose: the kubelet must use the images kind-up loaded, not ask the rate-limited registry again.
  # upstream: none
  # remove-when: the registries in the pinned ArgoCD and metrics-server manifests stop rate-limiting CI.
  sed -E 's/^([[:space:]]*)imagePullPolicy:[[:space:]]*Always[[:space:]]*$/\1imagePullPolicy: IfNotPresent/' \
    "$file" >"$file.prefer-local"
  mv "$file.prefer-local" "$file"
}
