#!/usr/bin/env bash
# Sourced by hack/kind-up.sh (#228). Not run on its own.
#
# public.ecr.aws returns 429 to anonymous pulls from GitHub runners, and the kubelet in Kind does
# not retry long enough. So kind-up pulls the images of the pinned, checksum-verified ArgoCD
# manifest on the host, with retries, and loads them into the Kind nodes.
# Image names, tags and digests stay exactly as the manifest pins them (rule 2).
#
# manifest_images <file>
#   Prints each distinct image in the manifest's `image:` fields, one per line, sorted.
# pull_with_retry <image>
#   Returns 0 at once if the image is already local: every image is pinned to an immutable
#   upstream tag, so a rerun does not ask the registry again. Otherwise runs
#   `$PREPULL_PROVIDER pull <image>` up to PREPULL_TRIES times (default 5). Each try stops after
#   PREPULL_PULL_TIMEOUT seconds (default 300) when `timeout` exists. macOS has none by default;
#   there a try has no time limit. Waits PREPULL_DELAY seconds (default 8) after the first failure
#   and doubles it each time: 8+16+32+64 = 120s of waits for 5 tries. Returns non-zero if every
#   try fails.
# prepull_images <file> <cluster>
#   Pulls every image of the manifest and loads it into the Kind cluster. If a pull fails after
#   all tries, it sets PREPULL_FAILED_IMAGE and returns 1. The caller prints the error.
# prefer_local_images <file>
#   Rewrites `imagePullPolicy: Always` to `IfNotPresent` in the (temporary) manifest file, so the
#   kubelet uses the loaded image instead of asking the registry again.
#
# Needs: log() and die() (kind-up.sh defines them). PREPULL_PROVIDER is docker or podman
# (default docker). Image archives for podman go in PREPULL_TMPDIR (default $TMPDIR or /tmp).

PREPULL_PROVIDER="${PREPULL_PROVIDER:-docker}"
PREPULL_TRIES="${PREPULL_TRIES:-5}"
PREPULL_DELAY="${PREPULL_DELAY:-8}"
PREPULL_PULL_TIMEOUT="${PREPULL_PULL_TIMEOUT:-300}"
PREPULL_FAILED_IMAGE=""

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

pull_once() {
  if command -v timeout >/dev/null 2>&1; then
    timeout "$PREPULL_PULL_TIMEOUT" "$PREPULL_PROVIDER" pull "$1" >/dev/null
  else
    "$PREPULL_PROVIDER" pull "$1" >/dev/null
  fi
}

pull_with_retry() {
  local image="$1" try delay="$PREPULL_DELAY"
  if "$PREPULL_PROVIDER" image inspect "$image" >/dev/null 2>&1; then
    log "$image is already local; not pulling it again"
    return 0
  fi
  for (( try = 1; try <= PREPULL_TRIES; try++ )); do
    if pull_once "$image"; then return 0; fi
    if (( try < PREPULL_TRIES )); then
      log "pull of $image failed or timed out (try $try of $PREPULL_TRIES); retrying in ${delay}s"
      sleep "$delay"
      delay=$(( delay * 2 ))
    fi
  done
  return 1
}

# The caller runs `prepull_images ... || die ...`, which turns off `set -e` in here, so each step
# checks its own result.
prepull_images() {
  local file="$1" cluster="$2" image images archive
  PREPULL_FAILED_IMAGE=""
  images="$(manifest_images "$file")"
  [[ -n "$images" ]] || die "no image: fields found in $file; cannot pre-pull its images"
  while IFS= read -r image; do
    log "Pre-pulling $image"
    if ! pull_with_retry "$image"; then
      PREPULL_FAILED_IMAGE="$image"
      return 1
    fi
    if [[ "$PREPULL_PROVIDER" == "docker" ]]; then
      kind load docker-image --name "$cluster" "$image" >/dev/null \
        || die "could not load $image into Kind cluster $cluster"
    else
      # kind load docker-image needs docker; other providers go through an archive.
      archive="$(mktemp "${PREPULL_TMPDIR:-${TMPDIR:-/tmp}}/prepull.XXXXXX")" \
        || die "could not create a temporary archive for $image"
      if ! "$PREPULL_PROVIDER" save -o "$archive" "$image" >/dev/null \
         || ! kind load image-archive --name "$cluster" "$archive" >/dev/null; then
        rm -f "$archive"
        die "could not load $image into Kind cluster $cluster"
      fi
      rm -f "$archive"
    fi
  done <<<"$images"
}

prefer_local_images() {
  local file="$1"
  # purpose: the kubelet must use the images kind-up loaded, not ask the rate-limited registry again.
  # upstream: none
  # remove-when: public.ecr.aws stops rate-limiting the images of the pinned ArgoCD manifest in CI.
  sed -E 's/^([[:space:]]*)imagePullPolicy:[[:space:]]*Always[[:space:]]*$/\1imagePullPolicy: IfNotPresent/' \
    "$file" >"$file.prefer-local" || die "could not rewrite imagePullPolicy in $file"
  mv "$file.prefer-local" "$file"
  # A quoted value or a trailing comment would slip past the sed and bring the 429 back unnoticed.
  ! grep -Eq "imagePullPolicy:[[:space:]]*[\"']?Always" "$file" \
    || die "$file still sets imagePullPolicy: Always in a form kind-up cannot rewrite; update prefer_local_images in hack/lib/prepull.sh"
}
