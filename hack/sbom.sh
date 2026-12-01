#!/usr/bin/env bash
# Make one CycloneDX SBOM for each upstream image in images.json (from hack/list_images.py).
# It scans each image by its linux/amd64 digest: `repo@digest` from the images.json
# `digests` map, or the image as it is when upstream already pins it by digest (#141).
# A tag with no digest, or with a value that is not a sha256 digest, fails before any scan.
#
# Usage: hack/sbom.sh <images.json> <out-dir> [parallel]
# Writes <out-dir>/<module>/<image-name>.cdx.json. An image that several modules use is
# scanned once and copied. <out-dir>/unique.txt lists one SBOM file for each unique image
# (for attesting each image once). It scans the registry copy, so no image is pulled into Docker. Needs `syft` (pinned in the release workflow) and `jq`.
# Each scan uses its own dir under $TMPDIR; on failure it prints syft's exit code, its last
# 20 stderr lines and df. syft 1.57.0 with -q writes no stderr, even on a failure (#266).
# Fails, with the image names, when an image cannot be scanned. It never skips an image in
# `modules`. Images under `unpublished` (no registry serves them, #179) and `unpinned` (a floating tag, #180) are not scanned.
set -euo pipefail

json=${1:?usage: sbom.sh <images.json> <out-dir> [parallel]}
out=${2:?usage: sbom.sh <images.json> <out-dir> [parallel]}
parallel=${3:-4}
mkdir -p "$out"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

name_of() { local n=$1; n=${n//\//_}; n=${n//:/_}; echo "${n//@/_}"; }

# "<module> <image> <ref>" lines; <ref> is what syft scans. The first module of an image
# does the scan. The SBOM file is named after the image as upstream writes it.
jq -r '(.digests // {}) as $d | (.modules // {}) | to_entries[] | .key as $m | .value[]
  | . as $i
  | (if test("@sha256:") then $i
     elif ($d[$i] | type) == "string" and ($d[$i] | test("^sha256:[0-9a-f]{64}$"))
       then ($i | sub(":[^:/]+$"; "")) + "@" + $d[$i]
     elif $d[$i] then "BAD"
     else "MISSING" end) as $ref
  | "\($m) \($i) \($ref)"' "$json" | sort -u > "$work/pairs"
[ -s "$work/pairs" ] || { echo "sbom: $json lists no images" >&2; exit 1; }
if missing=$(awk '$3 == "MISSING" {print $2}' "$work/pairs" | sort -u) && [ -n "$missing" ]; then
  echo "sbom: no digest in $json for: $(tr "\n" " " <<< "$missing")" >&2
  echo "sbom: run hack/list_images.py with --resolve-digests" >&2
  exit 1
fi
if bad=$(awk '$3 == "BAD" {print $2}' "$work/pairs" | sort -u) && [ -n "$bad" ]; then
  echo "sbom: digest in $json is not sha256:<64 hex> for: $(tr "\n" " " <<< "$bad")" >&2
  exit 1
fi
sort -u -k2,2 "$work/pairs" > "$work/scans"

# Free space where syft unpacks layers (#266): the workflow points TMPDIR at the freed disk.
disk() { echo "sbom: disk of ${TMPDIR:-/tmp}:"; df -h "${TMPDIR:-/tmp}"; }

scan() {   # scan <module> <out-dir> <image> <ref>
  local dir="$2/$1" file tmp rc
  mkdir -p "$dir"
  file="$dir/$(name_of "$3").cdx.json"
  # Its own temp dir, removed when the scan ends. -q keeps stdout quiet; stderr is kept for a failure.
  tmp=$(mktemp -d "${TMPDIR:-/tmp}/sbom-scan.XXXXXX") && mkdir "$tmp/syft" || {
    echo "FAIL sbom: $3 ($4)" >&2; echo "  $3: no temp dir" >&2; disk 2>&1 | sed "s|^|  $3: |" >&2; return 1; }
  if TMPDIR="$tmp/syft" syft "registry:$4" --platform linux/amd64 -o cyclonedx-json="$file" -q 2> "$tmp/stderr"; then
    echo "sbom: $3 ($4)"; rm -rf "$tmp"
  else
    rc=$?   # 137 is a SIGKILL (often out of memory), which writes no stderr
    echo "FAIL sbom: $3 ($4)" >&2
    echo "  $3: syft exited $rc" >&2
    if [ -s "$tmp/stderr" ]; then tail -n 20 "$tmp/stderr" | sed "s|^|  $3: |" >&2; else echo "  $3: (syft wrote no stderr)" >&2; fi
    rm -rf "$tmp"; disk 2>&1 | sed "s|^|  $3: |" >&2; rm -f "$file"; return 1
  fi
}
export -f scan name_of disk

# Time is the risk (#61): log it, so the release notes can record it.
start=$SECONDS
disk >&2   # the job log, not the step summary
failed=0
xargs -P "$parallel" -L 1 bash -c 'scan "$0" "'"$out"'" "$1" "$2"' < "$work/scans" || failed=1
disk >&2
[ "$failed" = 0 ] || { echo "sbom: some images failed" >&2; exit 1; }

# Copy each SBOM to the other modules that use the same image.
while read -r module image _; do
  dest="$out/$module/$(name_of "$image").cdx.json"
  [ -f "$dest" ] && continue
  src=$(find "$out" -name "$(name_of "$image").cdx.json" | head -n1)
  mkdir -p "$out/$module" && cp "$src" "$dest"
done < "$work/pairs"

# One file for each unique image.
while read -r module image _; do echo "$module/$(name_of "$image").cdx.json"; done < "$work/scans" | sort > "$out/unique.txt"

echo "sbom: $(wc -l < "$work/scans" | tr -d ' ') image(s) scanned in $((SECONDS - start))s"
