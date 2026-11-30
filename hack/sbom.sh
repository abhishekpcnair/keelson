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
# Fails, with the image names, when an image cannot be scanned. It never skips an image in
# `modules`. Images under `unpublished` are not scanned: no registry serves them (#179).
# An image that fails in the parallel pass is retried once, alone, after that pass. A FAIL
# line carries the last lines of syft's output. Each scan unpacks layers into its own
# directory under $TMPDIR, which is deleted after the scan; point TMPDIR at a large disk (#221).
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

scan() {   # scan <module> <out-dir> <image> <ref> <work-dir>
  local dir="$2/$1" file tmp rc=0
  mkdir -p "$dir"
  file="$dir/$(name_of "$3").cdx.json"
  # Layers unpack under TMPDIR; give each scan its own directory and delete it after (#221).
  tmp=$(mktemp -d "$5/scan.XXXXXX")
  TMPDIR="$tmp" syft "registry:$4" --platform linux/amd64 -o cyclonedx-json="$file" < /dev/null > "$tmp.log" 2>&1 || rc=$?
  rm -rf "$tmp"
  if [ "$rc" = 0 ]; then
    echo "sbom: $3 ($4)"; rm -f "$tmp.log"
  else
    # syft's own error, on one line (#221).
    echo "FAIL sbom: $3 ($4): exit $rc: $(tail -n 5 "$tmp.log" | tr -s '\n\t' '  ')" >&2
    echo "$1 $3 $4" >> "$5/failed"
    rm -f "$file" "$tmp.log"; return 1
  fi
}
export -f scan name_of

# Time is the risk (#61): log it, so the release notes can record it.
start=$SECONDS
xargs -P "$parallel" -L 1 bash -c 'scan "$0" "'"$out"'" "$1" "$2" "'"$work"'"' < "$work/scans" || xrc=$?
# A failed scan writes a line to $work/failed; any other xargs failure is fatal.
if [ "${xrc:-0}" != 0 ] && [ ! -s "$work/failed" ]; then echo "sbom: the parallel pass failed (exit $xrc)" >&2; exit 1; fi

# Retry each failed image once, alone, so a large image has the disk to itself (#221).
if [ -s "$work/failed" ]; then
  mv "$work/failed" "$work/retry"
  echo "sbom: retrying $(wc -l < "$work/retry" | tr -d ' ') image(s) one at a time" >&2
  while read -r module image ref; do scan "$module" "$out" "$image" "$ref" "$work" || true; done < "$work/retry"
  if [ -s "$work/failed" ]; then
    echo "sbom: some images failed after a retry: $(awk '{print $2}' "$work/failed" | sort -u | tr '\n' ' ')" >&2
    exit 1
  fi
fi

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
