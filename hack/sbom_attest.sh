#!/usr/bin/env bash
# Attest each SBOM in <sbom-dir>/unique.txt to the chart <ref>, and skip the ones already
# attested, so a re-run of the release `sbom` job continues where it stopped (#278).
#
# Usage: hack/sbom_attest.sh <ref> <sbom-dir>
# Env: COSIGN_ATTEST_FLAGS  extra flags for `cosign attest` (the dry run's throwaway key)
#      COSIGN_VERIFY_FLAGS  flags for `cosign verify-attestation`: the signing identity or key.
#                           Without them nothing is skipped.
# Both are split on spaces (no eval), so no single flag value may contain a space.
#
# 1. One `cosign verify-attestation --type cyclonedx` lists what is already attested. An SBOM
#    counts as attested only when a verified CycloneDX payload has the same non-empty
#    metadata.component.name and a sha256 version equal to the file's. Anything else (an
#    error, a parse error, a missing field) means "not attested": a duplicate attestation is
#    harmless, a missing one is not.
# 2. Each other SBOM is attested through hack/cosign_retry.sh, with the same flags as before.
#    A failure does not stop the loop. 3 failures in a row stop it: Rekor is likely down.
# 3. The counts and each failure (file, bytes, last error line) go to stdout and to
#    $GITHUB_STEP_SUMMARY when set. Exit 1 if any SBOM is not attested, if unique.txt is
#    missing or empty, or if the counts do not add up to the lines of unique.txt.
# cosign never reads the list: it runs with stdin from /dev/null, and the loop reads fd 3.
set -uo pipefail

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

# "name@version" of a CycloneDX component; prints nothing unless both are valid.
component='select(type == "object") | .metadata.component
  | select(type == "object" and (.name | type) == "string" and (.name | length) > 0
      and (.version | type) == "string" and (.version | test("^sha256:[0-9a-f]{64}$")))
  | "\(.name)@\(.version)"'

if [ ${#verify_flags[@]} -eq 0 ]; then
  echo "sbom: warning: no COSIGN_VERIFY_FLAGS, so nothing is skipped" >&2
elif "$retry" verify-attestation "${verify_flags[@]}" --type cyclonedx "$ref" \
  < /dev/null > "$work/verified" 2> "$work/verr"; then
  # One JSON line per attestation: the legacy shape (.payload) or a bundle (.dsseEnvelope.payload).
  jq -R -r "try (fromjson | (.payload // .dsseEnvelope.payload) | @base64d | fromjson
    | select(.predicateType | type == \"string\" and test(\"^https://cyclonedx.org/bom\"))
    | .predicate | $component) catch empty" "$work/verified" | sort -u > "$work/done"
# cosign says "no matching attestations" when there is no attestation at all, and "none of
# the attestations matched the predicate type" when there are only others (images.json).
elif grep -qE "no matching attestations|none of the attestations matched the predicate type" "$work/verr"; then
  echo "sbom: no SBOM is attested yet"
else
  cat "$work/verr" >&2
  echo "sbom: warning: could not list the attested SBOMs, so every SBOM is attested" >&2
fi

attested=0 skipped=0 streak=0
failed=() not_tried=()
# size <file>: its size in bytes, or "missing".
size() { if [ -f "$dir/$1" ]; then wc -c < "$dir/$1" | tr -d ' '; else echo missing; fi; }
while IFS= read -r -u 3 f || [ -n "$f" ]; do
  [ -n "$f" ] || continue
  if [ "$streak" -ge 3 ]; then
    not_tried+=("$f")
    continue
  fi
  key=$(jq -r "$component" "$dir/$f" 2> /dev/null) || key=""
  if [ -n "$key" ] && grep -Fxq -- "$key" "$work/done"; then
    echo "sbom: skip $key: already attested"
    skipped=$((skipped + 1))
    continue
  fi
  if "$retry" attest --yes "${attest_flags[@]}" --type cyclonedx --predicate "$dir/$f" "$ref" \
    < /dev/null 2> "$work/err"; then
    cat "$work/err" >&2
    attested=$((attested + 1))
    streak=0
    [ -z "$key" ] || echo "$key" >> "$work/done"
  else
    cat "$work/err" >&2
    last=$(grep -v '^cosign: ' "$work/err" | grep . | tail -n 1)
    failed+=("$f ($(size "$f") bytes): ${last:-no error text}")
    streak=$((streak + 1))
  fi
done 3< "$dir/unique.txt"

report() {
  echo "sbom: attested=$attested skipped=$skipped failed=${#failed[@]} not-tried=${#not_tried[@]}"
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
handled=$((attested + skipped + ${#failed[@]} + ${#not_tried[@]}))
if [ "$handled" -ne "$lines" ]; then
  echo "sbom: handled $handled SBOMs, but unique.txt lists $lines" >&2
  exit 1
fi
[ ${#failed[@]} -eq 0 ] && [ ${#not_tried[@]} -eq 0 ]
