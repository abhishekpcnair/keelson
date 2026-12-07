#!/usr/bin/env bash
# Attest each SBOM in <sbom-dir>/unique.txt to the chart <ref>, and skip the ones already
# attested, so a re-run of the release `sbom` job continues where it stopped (#278).
#
# Usage: hack/sbom_attest.sh <ref> <sbom-dir>
#        hack/sbom_attest.sh --oversized <sbom-dir>
# Env: COSIGN_ATTEST_FLAGS  extra flags for `cosign attest` (the dry run's throwaway key)
#      COSIGN_VERIFY_FLAGS  flags for `cosign verify-attestation`: the signing identity or key.
#                           Without them nothing is skipped.
#      SBOM_REF_BASE_URL    where the release serves an oversized SBOM (see below)
#      GITHUB_REPOSITORY    owner/repo, for the attester id of a reference
# The two flag vars are split on spaces (no eval), so no single flag value may contain a space.
#
# 1. One `cosign verify-attestation --type cyclonedx` lists what is already attested. An SBOM
#    counts as attested only when a verified CycloneDX payload has the same key as the file.
#    The key is "<metadata.component.name>@<version>" when the version is sha256:<64 hex>.
#    syft writes the tag as the version for an image scanned as name:tag@sha256:… (and could
#    write none), so otherwise the key is "<name>@<serialNumber>", for a serialNumber of the
#    form urn:uuid:<lowercase uuid>. syft writes a random one per scan, so this key skips only
#    the same file (the dry run's second pass); a real re-run rescans and attests it again.
#    Anything else (an error, a parse error, no name, neither field valid) means "not
#    attested": a duplicate attestation is harmless, a missing one is not.
# 2. Each other SBOM is attested through hack/cosign_retry.sh, with the same flags as before.
#    A failure does not stop the loop. 3 failures in a row stop it: Rekor is likely down.
# 3. The counts and each failure (file, bytes, last error line) go to stdout and to
#    $GITHUB_STEP_SUMMARY when set. Exit 1 if any SBOM is not attested, if unique.txt is
#    missing or empty, or if the counts do not add up to the lines of unique.txt.
# cosign never reads the list: it runs with stdin from /dev/null, and the loop reads fd 3.
#
# Oversized SBOMs (#278, Advisor decision). cosign sends the whole statement, base64 encoded,
# to Rekor. The public Rekor log answered 502 (an HTML body from its gateway) for the
# 23,466,818-byte SBOM of lmsysorg/sglang:v0.5.14 (at least 31.3 MB of request), on every
# try. It accepted the 10,586,385-byte jupyter-scipy_v1.11.1 SBOM (about 14.1 MB). Rekor does
# not publish this limit. See sigstore/cosign#3599 and sigstore/cosign#4914 (Rekor v2 only).
# So an SBOM file over SBOM_TLOG_MAX_BYTES (16 MiB, between the two sizes) gets a signed
# in-toto reference attestation (https://in-toto.io/attestation/reference/v0.1): its sha256
# and download URL (SBOM_REF_BASE_URL/<asset name>), not the full SBOM. This is a fixed rule,
# not a fallback on error: a file under the threshold that fails stays a failure.
# A reference counts as attested when a verified reference payload has the file's sha256.
# `--oversized` prints, for each file over the threshold, a tab-separated line: file, bytes,
# sha256, asset name. It calls no cosign. The workflow uploads those files before attesting.
# remove-when: the public Sigstore signing config writes attestations to Rekor v2
# (cosign #3599), and a dry run against it attests the sglang SBOM in full.
set -uo pipefail

max_bytes=${SBOM_TLOG_MAX_BYTES:-16777216}
[[ $max_bytes =~ ^[0-9]+$ ]] || { echo "sbom: SBOM_TLOG_MAX_BYTES must be a number" >&2; exit 1; }
ref_type=https://in-toto.io/attestation/reference/v0.1
# oversized <dir>: the lines described above.
oversized() {
  local f b h
  while IFS= read -r f || [ -n "$f" ]; do
    [ -n "$f" ] && [ -f "$1/$f" ] || continue
    b=$(wc -c < "$1/$f" | tr -d ' ')
    [ "$b" -gt "$max_bytes" ] || continue
    h=$(sha256sum "$1/$f" | cut -d ' ' -f 1)
    printf '%s\t%s\t%s\t%s\n' "$f" "$b" "$h" "sbom-ref-$(basename "$f" .cdx.json).${h:0:12}.cdx.json"
  done < "$1/unique.txt"
}
if [ "${1:-}" = --oversized ]; then
  dir=${2:?usage: sbom_attest.sh --oversized <sbom-dir>}
  [ -s "$dir/unique.txt" ] || { echo "sbom: $dir/unique.txt is missing or empty" >&2; exit 1; }
  oversized "$dir"
  exit
fi

ref=${1:?usage: sbom_attest.sh <ref> <sbom-dir>}
dir=${2:?usage: sbom_attest.sh <ref> <sbom-dir>}
retry="$(cd "$(dirname "$0")" && pwd)/cosign_retry.sh"
# Split on purpose (see above).
read -r -a attest_flags <<< "${COSIGN_ATTEST_FLAGS:-}"
read -r -a verify_flags <<< "${COSIGN_VERIFY_FLAGS:-}"
[ -s "$dir/unique.txt" ] || { echo "sbom: $dir/unique.txt is missing or empty" >&2; exit 1; }
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
: > "$work/done"
: > "$work/refs"
oversized "$dir" > "$work/over"

# The skip key of a CycloneDX SBOM (see 1. above); prints nothing without a valid one. Both
# the verify side and the attest side use it.
component='select(type == "object") | .serialNumber as $s | .metadata.component
  | select(type == "object" and (.name | type) == "string" and (.name | length) > 0)
  | if (.version | type) == "string" and (.version | test("^sha256:[0-9a-f]{64}$"))
      then "\(.name)@\(.version)"
    elif ($s | type) == "string"
      and ($s | test("^urn:uuid:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"))
      then "\(.name)@\($s)"
    else empty end'

# verified <type> <what> <out>: the decoded statements of the verified <type> attestations on
# <ref>, one per line, in <out>. One JSON line per attestation: the legacy shape (.payload) or
# a bundle (.dsseEnvelope.payload). cosign says "no matching attestations" when there is no
# attestation at all, and "none of the attestations matched the predicate type" when there
# are only others (images.json).
verified() {
  : > "$3"
  if "$retry" verify-attestation "${verify_flags[@]}" --type "$1" "$ref" \
    < /dev/null > "$work/verified" 2> "$work/verr"; then
    jq -R -c 'try (fromjson | (.payload // .dsseEnvelope.payload) | @base64d | fromjson) catch empty' \
      "$work/verified" > "$3"
  elif grep -qE "no matching attestations|none of the attestations matched the predicate type" "$work/verr"; then
    echo "sbom: no $2 is attested yet"
  else
    cat "$work/verr" >&2
    echo "sbom: warning: could not list the attested ${2}s, so every $2 is attested" >&2
  fi
}

if [ ${#verify_flags[@]} -eq 0 ]; then
  echo "sbom: warning: no COSIGN_VERIFY_FLAGS, so nothing is skipped" >&2
else
  verified cyclonedx SBOM "$work/stmts"
  jq -r "try (select(.predicateType | type == \"string\" and test(\"^https://cyclonedx.org/bom\"))
    | .predicate | $component) catch empty" "$work/stmts" | sort -u > "$work/done"
  if [ -s "$work/over" ]; then
    verified "$ref_type" reference "$work/stmts"
    jq -r --arg t "$ref_type" 'try (select(.predicateType == $t) | .predicate.references[]
      | .digest.sha256 | select(type == "string" and test("^[0-9a-f]{64}$"))) catch empty' \
      "$work/stmts" | sort -u > "$work/refs"
  fi
fi

attested=0 referenced=0 skipped=0 streak=0
failed=() not_tried=() references=()
# size <file>: its size in bytes, or "missing".
size() { if [ -f "$dir/$1" ]; then wc -c < "$dir/$1" | tr -d ' '; else echo missing; fi; }
# attest <file> <type> <predicate>: one attestation through the retry wrapper. A failure is
# recorded with the file's size and the last error line.
attest() {
  if "$retry" attest --yes "${attest_flags[@]}" --type "$2" --predicate "$3" "$ref" \
    < /dev/null 2> "$work/err"; then
    cat "$work/err" >&2
    streak=0
  else
    cat "$work/err" >&2
    last=$(grep -v '^cosign: ' "$work/err" | grep . | tail -n 1)
    failed+=("$1 ($(size "$1") bytes): ${last:-no error text}")
    streak=$((streak + 1))
    return 1
  fi
}
while IFS= read -r -u 3 f || [ -n "$f" ]; do
  [ -n "$f" ] || continue
  if [ "$streak" -ge 3 ]; then
    not_tried+=("$f")
    continue
  fi
  key=$(jq -r "$component" "$dir/$f" 2> /dev/null) || key=""
  over=$(awk -F '\t' -v f="$f" '$1 == f' "$work/over")
  if [ -n "$over" ]; then
    IFS=$'\t' read -r _ bytes sha asset <<< "$over"
    line="REFERENCE: $f $bytes sha256:$sha $asset"
    # This skip fires only for the same bytes: the dry run's second pass. syft writes a random
    # serialNumber and a timestamp into each SBOM, so a real re-run of the job makes a new
    # sha256, and attests one more reference (and uploads one more sbom-ref-* asset).
    if grep -Fxq -- "$sha" "$work/refs"; then
      echo "sbom: skip $f: a reference to sha256:$sha is already attested"
      skipped=$((skipped + 1))
      references+=("$line")
      continue
    fi
    if [ -z "${SBOM_REF_BASE_URL:-}" ] || [ -z "${GITHUB_REPOSITORY:-}" ]; then
      failed+=("$f ($bytes bytes): over $max_bytes bytes, and SBOM_REF_BASE_URL or GITHUB_REPOSITORY is not set")
      streak=$((streak + 1))
      continue
    fi
    # The reference name is the skip key (see 1. above). An SBOM without a valid
    # key still gets its reference, named by its file path: the sha256 is what is checked.
    jq -n --arg id "https://github.com/$GITHUB_REPOSITORY/.github/workflows/release.yaml" \
      --arg name "${key:-$f}" --arg url "$SBOM_REF_BASE_URL/$asset" --arg sha "$sha" --arg bytes "$bytes" \
      '{attester: {id: $id}, references: [{name: $name, downloadLocation: $url, digest: {sha256: $sha},
        mediaType: "application/vnd.cyclonedx+json", annotations: {bytes: $bytes}}]}' > "$work/ref.json"
    if attest "$f" "$ref_type" "$work/ref.json"; then
      referenced=$((referenced + 1))
      references+=("$line")
      echo "$sha" >> "$work/refs"
    fi
    continue
  fi
  if [ -n "$key" ] && grep -Fxq -- "$key" "$work/done"; then
    echo "sbom: skip $key: already attested"
    skipped=$((skipped + 1))
    continue
  fi
  if attest "$f" cyclonedx "$dir/$f"; then
    attested=$((attested + 1))
    [ -z "$key" ] || echo "$key" >> "$work/done"
  fi
done 3< "$dir/unique.txt"

report() {
  echo "sbom: attested=$attested referenced=$referenced skipped=$skipped failed=${#failed[@]} not-tried=${#not_tried[@]}"
  for x in "${references[@]}"; do echo "$x"; done
  for x in "${failed[@]}"; do echo "FAIL attest: $x"; done
  [ ${#not_tried[@]} -eq 0 ] || echo "sbom: stopped after 3 failures in a row; not tried: ${not_tried[*]}"
  echo "sbom: largest SBOMs (bytes):"
  while IFS= read -r f || [ -n "$f" ]; do
    [ -n "$f" ] && echo "$(size "$f") $f"
  done < "$dir/unique.txt" | sort -rn | head -n 5
}
report
[ -z "${GITHUB_STEP_SUMMARY:-}" ] || { echo '```'; report; echo '```'; } >> "$GITHUB_STEP_SUMMARY"
lines=$(grep -c . "$dir/unique.txt")
handled=$((attested + referenced + skipped + ${#failed[@]} + ${#not_tried[@]}))
if [ "$handled" -ne "$lines" ]; then
  echo "sbom: handled $handled SBOMs, but unique.txt lists $lines" >&2
  exit 1
fi
[ ${#failed[@]} -eq 0 ] && [ ${#not_tried[@]} -eq 0 ]
