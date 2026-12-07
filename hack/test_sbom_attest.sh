#!/usr/bin/env bash
# Offline test for hack/sbom_attest.sh (#278) with a stub `cosign` that keeps its attestations
# in a temp dir, and a stub sleep. Also checks that .github/workflows/release.yaml runs every
# cosign sign and attest through hack/cosign_retry.sh. Run: hack/test_sbom_attest.sh
set -euo pipefail
cd "$(dirname "$0")/.."
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
mkdir "$tmp/bin"
# stub cosign, state in $tmp/bin:
#   store/<n>.json   one in-toto statement per attestation
#   verify-mode      "nomatch" (no attestation at all), "othertype" (only another predicate
#                    type), "broken" or "bundle" (default: the legacy .payload line)
#   eat-stdin        when present, every call reads its stdin to the end
#   fail             SBOM file names whose attest fails with the real Rekor 502
#   calls            one line per call: its argv
cat > "$tmp/bin/cosign" <<'STUB'
#!/usr/bin/env bash
d=$(dirname "$0")
printf '%s\n' "$*" >> "$d/calls"
[ ! -e "$d/eat-stdin" ] || cat > /dev/null
mode=$(cat "$d/verify-mode" 2> /dev/null)
case "$1" in
  verify-attestation)
    case "$mode" in
      nomatch) echo "Error: no matching attestations: " >&2; exit 1 ;;
      othertype) echo "Error: none of the attestations matched the predicate type: cyclonedx, found: https://cosign.sigstore.dev/attestation/v1" >&2; exit 1 ;;
      broken) echo "Error: GET https://ghcr.io/v2/: unauthorized" >&2; exit 1 ;;
    esac
    for s in "$d"/store/*.json; do
      [ -e "$s" ] || continue
      p=$(base64 -w0 < "$s")
      if [ "$mode" = bundle ]; then echo "{\"dsseEnvelope\":{\"payload\":\"$p\"}}"
      else echo "{\"payloadType\":\"application/vnd.in-toto+json\",\"payload\":\"$p\",\"signatures\":[]}"; fi
    done ;;
  attest)
    for ((i = 1; i <= $#; i++)); do
      j=$((i + 1))
      case ${!i} in --predicate) pred=${!j} ;; --type) type=${!j} ;; esac
    done
    [ "$type" != cyclonedx ] || type=https://cyclonedx.org/bom
    if grep -Fxq "$(basename "$pred")" "$d/fail" 2> /dev/null; then
      echo 'Error: signing: Post "https://rekor.sigstore.dev/api/v1/log/entries": giving up after 2 attempt(s): status 502' >&2
      exit 1
    fi
    mkdir -p "$d/store"
    jq -c --arg t "$type" '{_type: "https://in-toto.io/Statement/v1", predicateType: $t, subject: [], predicate: .}' "$pred" \
      > "$d/store/$(ls "$d/store" | wc -l).json" ;;
  *) echo "stub: unexpected $1" >&2; exit 2 ;;
esac
STUB
printf '#!/usr/bin/env bash\n:\n' > "$tmp/bin/fakesleep"
chmod +x "$tmp/bin/cosign" "$tmp/bin/fakesleep"
export PATH="$tmp/bin:$PATH" COSIGN_RETRY_SLEEP="$tmp/bin/fakesleep"
unset GITHUB_STEP_SUMMARY

ref="ghcr.io/x/charts/keelson@sha256:$(printf 'c%.0s' $(seq 64))"
vflags="--certificate-oidc-issuer https://token.actions.githubusercontent.com --certificate-identity https://github.com/x/keelson/.github/workflows/release.yaml@refs/tags/v0.4.1"
dig() { printf "sha256:%064d" "$1"; }
sbom() {  # sbom <file> <name> <version>: a CycloneDX SBOM
  mkdir -p "$(dirname "$tmp/sbom/$1")"
  jq -n --arg n "$2" --arg v "$3" '{bomFormat: "CycloneDX", serialNumber: "urn:uuid:\(now)",
    metadata: {component: {name: $n, version: $v}}, components: []}' > "$tmp/sbom/$1"
}
# reset <files...>: a fresh sbom dir with these files in unique.txt (a<n> is image n), an empty store.
reset() {
  rm -rf "$tmp/sbom" "$tmp/bin/store" "$tmp/bin/fail" "$tmp/bin/verify-mode" "$tmp/bin/eat-stdin"
  : > "$tmp/bin/calls"; mkdir -p "$tmp/sbom"
  for f in "$@"; do sbom "m/$f.cdx.json" "quay.io/x/$f" "$(dig "${f#a}")"; echo "m/$f.cdx.json"; done > "$tmp/sbom/unique.txt"
}
store() {  # store <file>: as if attested earlier
  mkdir -p "$tmp/bin/store"
  jq -c '{predicateType: "https://cyclonedx.org/bom", predicate: .}' "$tmp/sbom/m/$1.cdx.json" > "$tmp/bin/store/pre-$1.json"
}
fail() { echo "FAIL ($name): $*"; cat "$tmp/out" "$tmp/err"; exit 1; }
run() {  # run <name> <expected exit>
  name=$1; rc=0
  COSIGN_VERIFY_FLAGS=${VFLAGS-$vflags} hack/sbom_attest.sh "$ref" "$tmp/sbom" > "$tmp/out" 2> "$tmp/err" || rc=$?
  [ "$rc" = "$2" ] || fail "exit $rc, want $2"
}
# Attested files in call order; retries of one file count once.
attested() { grep '^attest ' "$tmp/bin/calls" | sed 's/.*--predicate [^ ]*\/m\/\([^ ]*\)\.cdx\.json .*/\1/' | uniq | tr '\n' ' ' | sed 's/ $//'; }
want_attested() { [ "$(attested)" = "$1" ] || fail "attested '$(attested)', want '$1'"; }

reset a1 a2 a3 a4
COSIGN_ATTEST_FLAGS="--key cosign.key --tlog-upload=false" run "none attested" 0
want_attested "a1 a2 a3 a4"
grep -Fxq "attest --yes --key cosign.key --tlog-upload=false --type cyclonedx --predicate $tmp/sbom/m/a1.cdx.json $ref" "$tmp/bin/calls" || fail "attest flags not passed through"
grep -Fxq "verify-attestation $vflags --type cyclonedx $ref" "$tmp/bin/calls" || fail "verify does not use the identity flags"
grep -q "attested=4 referenced=0 skipped=0 failed=0 not-tried=0" "$tmp/out" || fail "counts"

reset a1 a2 a3 a4; store a1; store a3
run "2 of 4 attested" 0
want_attested "a2 a4"
[ "$(grep -c '^sbom: skip quay.io/x/a[13]@sha256:0*[13]: already attested$' "$tmp/out")" = 2 ] || fail "skip lines"

reset a1 a2 a3 a4; store a1; echo bundle > "$tmp/bin/verify-mode"
run "bundle shape" 0
want_attested "a2 a3 a4"

reset a1 a2 a3 a4; echo a3.cdx.json > "$tmp/bin/fail"
run "partial run" 1
rm "$tmp/bin/fail"; : > "$tmp/bin/calls"
run "re-run" 0
want_attested "a3"
[ "$(ls "$tmp/bin/store" | wc -l)" = "$(wc -l < "$tmp/sbom/unique.txt")" ] || fail "count after re-run"

reset a1 a2; store a1; echo nomatch > "$tmp/bin/verify-mode"
run "no matching attestations" 0
want_attested "a1 a2"
[ "$(grep -c '^verify-attestation' "$tmp/bin/calls")" = 1 ] || fail "no matching attestations was retried"
grep -q "no SBOM is attested yet" "$tmp/out" || fail "not seen as nothing attested"
grep -q "warning" "$tmp/err" && fail "warning for nothing attested"

# A real first run: the chart digest has only the images.json attestation of another type.
reset a1 a2; echo othertype > "$tmp/bin/verify-mode"
run "only another type" 0
want_attested "a1 a2"
grep -q "no SBOM is attested yet" "$tmp/out" || fail "not seen as nothing attested"
grep -q "warning" "$tmp/err" && fail "warning for another type"

# A cosign that reads stdin must not eat the list: every SBOM is still attested.
reset a1 a2 a3; touch "$tmp/bin/eat-stdin"
run "cosign reads stdin" 0
want_attested "a1 a2 a3"
grep -q "attested=3 referenced=0 skipped=0 failed=0 not-tried=0" "$tmp/out" || fail "counts"

reset a1; rm "$tmp/sbom/unique.txt"
run "no unique.txt" 1
grep -q "unique.txt is missing or empty" "$tmp/err" || fail "no message"
: > "$tmp/sbom/unique.txt"
run "empty unique.txt" 1
[ -s "$tmp/bin/calls" ] && fail "cosign called"

# A listed file that is missing fails with a readable line.
reset a1 a2; rm "$tmp/sbom/m/a2.cdx.json"
run "missing SBOM file" 1
grep -q "^FAIL attest: m/a2.cdx.json (missing bytes): " "$tmp/out" || fail "failure line"
grep -q "^missing m/a2.cdx.json$" "$tmp/out" || fail "sizes"
grep -q "sbom_attest.sh: .*No such file" "$tmp/err" && fail "shell error for the missing file"

reset a1 a2; store a1; echo broken > "$tmp/bin/verify-mode"
run "verify broken" 0
want_attested "a1 a2"
grep -q "warning: could not list" "$tmp/err" || fail "no warning"

reset a1 a2; store a1
VFLAGS="" run "no verify flags" 0
want_attested "a1 a2"
grep -q '^verify-attestation' "$tmp/bin/calls" && fail "verified without identity flags"

reset a1 a2 a3; echo a2.cdx.json > "$tmp/bin/fail"
run "one fails" 1
want_attested "a1 a2 a3"
[ "$(grep -c '^attest .*a2.cdx.json' "$tmp/bin/calls")" = 5 ] || fail "a2 not tried 5 times"
size=$(wc -c < "$tmp/sbom/m/a2.cdx.json" | tr -d ' ')
grep -Fxq "FAIL attest: m/a2.cdx.json ($size bytes): Error: signing: Post \"https://rekor.sigstore.dev/api/v1/log/entries\": giving up after 2 attempt(s): status 502" "$tmp/out" || fail "failure line"
grep -q "attested=2 referenced=0 skipped=0 failed=1 not-tried=0" "$tmp/out" || fail "counts"
grep -q "^$size m/a2.cdx.json$" "$tmp/out" || fail "sizes"

reset a1 a2 a3 a4 a5; printf '%s\n' a2.cdx.json a3.cdx.json a4.cdx.json > "$tmp/bin/fail"
run "3 in a row" 1
want_attested "a1 a2 a3 a4"
grep -q "stopped after 3 failures in a row; not tried: m/a5.cdx.json" "$tmp/out" || fail "not-tried list"

# Never skipped: no metadata.component, an empty or wrong version, a non-CycloneDX predicate.
reset a1 a2 a3 a4
jq 'del(.metadata.component)' "$tmp/sbom/m/a1.cdx.json" > "$tmp/x" && mv "$tmp/x" "$tmp/sbom/m/a1.cdx.json"
jq '.metadata.component.version = ""' "$tmp/sbom/m/a2.cdx.json" > "$tmp/x" && mv "$tmp/x" "$tmp/sbom/m/a2.cdx.json"
store a1; store a2; store a3; store a4
jq -c '.predicate.metadata.component.version = "sha256:abc"' "$tmp/bin/store/pre-a3.json" > "$tmp/x" && mv "$tmp/x" "$tmp/bin/store/pre-a3.json"
jq -c '.predicateType = "https://cosign.sigstore.dev/attestation/v1"' "$tmp/bin/store/pre-a4.json" > "$tmp/x" && mv "$tmp/x" "$tmp/bin/store/pre-a4.json"
echo 'not json' > "$tmp/bin/store/zz.json"
run "invalid data" 0
want_attested "a1 a2 a3 a4"

# a1 and a2 have no valid component, so they are attested again: a duplicate, never a gap.
GITHUB_STEP_SUMMARY="$tmp/summary" run "step summary" 0
grep -q "attested=2 referenced=0 skipped=2 failed=0" "$tmp/summary" || fail "no counts in the step summary"

# An image scanned as name:tag@sha256:… gets the tag as its version from syft (run 47813703220:
# seaweedfs 4.51, metacontroller v4.17.6). Its key is then name@serialNumber, so a second pass
# over the same files attests nothing. A missing version uses the same key. (sbom() writes a
# serialNumber that is not a UUID, so the cases above never use this key.)
uuid() { printf '%08d-0000-4000-8000-%012d' "$1" "$1"; }
setc() {  # setc <file> <jq filter>: edit an SBOM in place
  jq "$2" "$tmp/sbom/m/$1.cdx.json" > "$tmp/x" && mv "$tmp/x" "$tmp/sbom/m/$1.cdx.json"
}
reset a1 a2 a3 a4 a5
setc a1 ".metadata.component.version = \"4.51\" | .serialNumber = \"urn:uuid:$(uuid 1)\""
setc a2 "del(.metadata.component.version) | .serialNumber = \"urn:uuid:$(uuid 2)\""
setc a3 ".metadata.component.version = \"v4.17.6\" | del(.serialNumber)"
setc a4 "del(.metadata.component) | .serialNumber = \"urn:uuid:$(uuid 4)\""
run "tag@digest, first pass" 0
want_attested "a1 a2 a3 a4 a5"
: > "$tmp/bin/calls"
run "tag@digest, second pass" 0
# a3 has no serialNumber and a4 no component: never skipped, a duplicate is harmless.
want_attested "a3 a4"
grep -Fxq "sbom: skip quay.io/x/a1@urn:uuid:$(uuid 1): already attested" "$tmp/out" || fail "a1 not skipped by serialNumber"
grep -Fxq "sbom: skip quay.io/x/a2@urn:uuid:$(uuid 2): already attested" "$tmp/out" || fail "a2 not skipped by serialNumber"
grep -q "^sbom: attested=2 referenced=0 skipped=3 " "$tmp/out" || fail "counts"

# The dry run's rule: when every SBOM has a key, the second pass attests 0.
reset a1 a2 a3
setc a1 ".metadata.component.version = \"4.51\" | .serialNumber = \"urn:uuid:$(uuid 1)\""
setc a2 ".metadata.component.version = \"v4.17.6\" | .serialNumber = \"urn:uuid:$(uuid 2)\""
run "dry run, first pass" 0
: > "$tmp/bin/calls"
run "dry run, second pass" 0
grep -q '^attest' "$tmp/bin/calls" && fail "attested again"
grep -q "^sbom: attested=0 referenced=0 skipped=3 " "$tmp/out" || fail "counts"

# Not a skip: the same tag with another serialNumber (a new scan), a serialNumber that is not
# urn:uuid:<lowercase uuid>, the same serialNumber under another name.
reset a1 a2 a3
setc a1 ".metadata.component.version = \"4.51\" | .serialNumber = \"urn:uuid:$(uuid 1)\""
setc a2 ".metadata.component.version = \"4.51\" | .serialNumber = \"$(uuid 2)\""
setc a3 ".metadata.component.version = \"4.51\" | .serialNumber = \"urn:uuid:$(uuid 3)\""
store a1; store a2; store a3
jq -c ".predicate.serialNumber = \"urn:uuid:$(uuid 9)\"" "$tmp/bin/store/pre-a1.json" > "$tmp/x" && mv "$tmp/x" "$tmp/bin/store/pre-a1.json"
jq -c '.predicate.metadata.component.name = "quay.io/x/other"' "$tmp/bin/store/pre-a3.json" > "$tmp/x" && mv "$tmp/x" "$tmp/bin/store/pre-a3.json"
run "serialNumber mismatch" 0
want_attested "a1 a2 a3"

# Oversized SBOMs (#278): a file over SBOM_TLOG_MAX_BYTES gets a signed reference, not the full SBOM.
export SBOM_TLOG_MAX_BYTES=1000 GITHUB_REPOSITORY=x/keelson
export SBOM_REF_BASE_URL=https://github.com/x/keelson/releases/download/v0.4.1
rt=https://in-toto.io/attestation/reference/v0.1
grow() {  # grow <file> [text]: pad an SBOM past the threshold
  jq --arg p "$(printf 'p%.0s' $(seq 1200))${2:-}" '.components = [{type: "file", name: $p}]' \
    "$tmp/sbom/m/$1.cdx.json" > "$tmp/x" && mv "$tmp/x" "$tmp/sbom/m/$1.cdx.json"
}
sha() { sha256sum "$tmp/sbom/m/$1.cdx.json" | cut -d ' ' -f 1; }
bytes() { wc -c < "$tmp/sbom/m/$1.cdx.json" | tr -d ' '; }
asset() { echo "sbom-ref-$1.$(sha "$1" | cut -c 1-12).cdx.json"; }
refs() { grep -c "^attest --yes --type $rt --predicate " "$tmp/bin/calls"; }

reset a1 a2 a3; grow a2
name="--oversized"
hack/sbom_attest.sh --oversized "$tmp/sbom" > "$tmp/out" 2> "$tmp/err" || fail "exit $?"
[ -s "$tmp/bin/calls" ] && fail "cosign called"
[ "$(cat "$tmp/out")" = "$(printf 'm/a2.cdx.json\t%s\t%s\t%s' "$(bytes a2)" "$(sha a2)" "$(asset a2)")" ] || fail "lines"

run "oversized" 0
[ "$(refs)" = 1 ] || fail "no reference attestation"
grep -q -- "--predicate $tmp/sbom/m/a2.cdx.json" "$tmp/bin/calls" && fail "the full SBOM was attested"
want='{"attester":{"id":"https://github.com/x/keelson/.github/workflows/release.yaml"},"references":[{"name":"quay.io/x/a2@'"$(dig 2)"'","downloadLocation":"'"$SBOM_REF_BASE_URL/$(asset a2)"'","digest":{"sha256":"'"$(sha a2)"'"},"mediaType":"application/vnd.cyclonedx+json","annotations":{"bytes":"'"$(bytes a2)"'"}}]}'
got=$(jq -c --arg t "$rt" 'select(.predicateType == $t) | .predicate' "$tmp"/bin/store/*.json)
[ "$got" = "$want" ] || fail "predicate $got"
grep -q "^sbom: attested=2 referenced=1 skipped=0 failed=0 not-tried=0$" "$tmp/out" || fail "counts"
line="REFERENCE: m/a2.cdx.json $(bytes a2) sha256:$(sha a2) $(asset a2)"
grep -Fxq "$line" "$tmp/out" || fail "no REFERENCE line"

: > "$tmp/bin/calls"
run "oversized re-run" 0
grep -q '^attest' "$tmp/bin/calls" && fail "attested again"
grep -Fxq "verify-attestation $vflags --type $rt $ref" "$tmp/bin/calls" || fail "reference not verified with the identity flags"
grep -q "^sbom: attested=0 referenced=0 skipped=3 " "$tmp/out" || fail "counts"
grep -Fxq "$line" "$tmp/out" || fail "no REFERENCE line on a skip"

grow a2 x; : > "$tmp/bin/calls"
run "oversized, new bytes" 0
[ "$(refs)" = 1 ] || fail "a new scan is not referenced again"
grep -q "^sbom: attested=0 referenced=1 skipped=2 " "$tmp/out" || fail "counts"

reset a1; grow a1
SBOM_TLOG_MAX_BYTES=$(bytes a1) run "exactly the threshold" 0
want_attested "a1"
[ "$(refs)" = 0 ] || fail "referenced at the threshold"

# Not a skip: a reference to another digest, a digest with a prefix, the wrong predicate type.
reset a1 a2; grow a2; mkdir -p "$tmp/bin/store"
i=0
for p in "$(sha a1) $rt" "sha256:$(sha a2) $rt" "$(sha a2) https://cyclonedx.org/bom"; do
  i=$((i + 1))
  jq -nc --arg d "${p% *}" --arg t "${p#* }" '{predicateType: $t, predicate: {references: [{digest: {sha256: $d}}]}}' \
    > "$tmp/bin/store/r$i.json"
done
run "other references" 0
[ "$(refs)" = 1 ] || fail "skipped on another reference"

reset a1 a2; grow a2; echo ref.json > "$tmp/bin/fail"
run "reference fails" 1
grep -q "^FAIL attest: m/a2.cdx.json ($(bytes a2) bytes): .*status 502$" "$tmp/out" || fail "failure line"
grep -q "^sbom: attested=1 referenced=0 skipped=0 failed=1 " "$tmp/out" || fail "counts"
grep -q '^REFERENCE:' "$tmp/out" && fail "REFERENCE line for a failure"

# A 502 on a file under the threshold stays a failure: no reference in its place.
reset a1 a2; echo a1.cdx.json > "$tmp/bin/fail"
run "under the threshold fails" 1
[ "$(refs)" = 0 ] || fail "referenced after a 502"
grep -q "^sbom: attested=1 referenced=0 skipped=0 failed=1 " "$tmp/out" || fail "counts"

reset a1; grow a1
SBOM_REF_BASE_URL="" run "no base URL" 1
grep -q "SBOM_REF_BASE_URL or GITHUB_REPOSITORY is not set" "$tmp/out" || fail "no message"

reset a1; : > "$tmp/bin/calls"
SBOM_TLOG_MAX_BYTES=16MiB run "threshold not a number" 1
grep -q "SBOM_TLOG_MAX_BYTES must be a number" "$tmp/err" || fail "no message"
[ -s "$tmp/bin/calls" ] && fail "cosign called"
name="--oversized, threshold not a number"
SBOM_TLOG_MAX_BYTES=x hack/sbom_attest.sh --oversized "$tmp/sbom" > "$tmp/out" 2> "$tmp/err" && fail "exit 0"
unset SBOM_TLOG_MAX_BYTES GITHUB_REPOSITORY SBOM_REF_BASE_URL

# Every cosign sign and attest in the release workflow goes through the retry wrapper.
name="release.yaml guard"
if grep -nE '^[[:space:]]*cosign (sign|attest)([[:space:]]|$)' .github/workflows/release.yaml; then
  echo "FAIL ($name): call cosign sign/attest through hack/cosign_retry.sh"; exit 1
fi
echo "test_sbom_attest: ok"
