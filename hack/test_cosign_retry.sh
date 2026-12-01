#!/usr/bin/env bash
# Offline test for hack/cosign_retry.sh (#278) with a stub `cosign` and a stub sleep.
# Run: hack/test_cosign_retry.sh
set -euo pipefail
cd "$(dirname "$0")/.."
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
mkdir "$tmp/bin"
# stub: each call takes the next line of $tmp/plan: "<exit code>|<stderr text>" (\n splits lines).
# It prints "out <n>" on stdout and records its argv.
cat > "$tmp/bin/cosign" <<'STUB'
#!/usr/bin/env bash
d=$(dirname "$0")
n=$(( $(wc -l < "$d/calls") + 1 ))
printf '%s\n' "$*" >> "$d/calls"
line=$(sed -n "${n}p" "$d/plan")
echo "out $n"
[ -z "${line#*|}" ] || printf '%b\n' "${line#*|}" >&2
exit "${line%%|*}"
STUB
printf '#!/usr/bin/env bash\necho "$1" >> "$(dirname "$0")/waits"\n' > "$tmp/bin/fakesleep"
chmod +x "$tmp/bin/cosign" "$tmp/bin/fakesleep"
export PATH="$tmp/bin:$PATH" COSIGN_RETRY_SLEEP="$tmp/bin/fakesleep"

real='Error: signing: Post "https://rekor.sigstore.dev/api/v1/log/entries": giving up after 2 attempt(s): status 502'
args=(attest --yes --type cyclonedx --predicate "sbom/a b.cdx.json" "ghcr.io/x/charts/keelson@sha256:1234")
fail() { echo "FAIL ($name): $*"; cat "$tmp/out" "$tmp/err"; exit 1; }
# run <name> <expected exit> <expected calls> <expected waits> <plan lines...>
run() {
  name=$1 want_rc=$2 want_calls=$3 want_waits=$4; shift 4
  printf '%s\n' "$@" > "$tmp/bin/plan"; : > "$tmp/bin/calls"; : > "$tmp/bin/waits"
  rc=0; hack/cosign_retry.sh "${args[@]}" > "$tmp/out" 2> "$tmp/err" || rc=$?
  [ "$rc" = "$want_rc" ] || fail "exit $rc, want $want_rc"
  [ "$(wc -l < "$tmp/bin/calls" | tr -d ' ')" = "$want_calls" ] || fail "calls: $(wc -l < "$tmp/bin/calls")"
  [ "$(tr '\n' ' ' < "$tmp/bin/waits" | sed 's/ $//')" = "$want_waits" ] || fail "waits: $(tr '\n' ' ' < "$tmp/bin/waits")"
  # Every try gets the exact same argv: a retry never changes what is signed.
  [ "$(sort -u "$tmp/bin/calls")" = "${args[*]}" ] || fail "argv changed: $(cat "$tmp/bin/calls")"
  # stdout is cosign's, unchanged; the wrapper's own lines are on stderr only.
  [ "$(cat "$tmp/out")" = "$(seq 1 "$want_calls" | sed 's/^/out /')" ] || fail "stdout changed"
}

run "first try" 0 1 "" "0|"
run "real 502 twice" 0 3 "10 20" "1|$real" "1|$real" "0|"
[ "$(grep -cF "$real" "$tmp/err")" = 2 ] || fail "cosign's stderr is not shown on every try"
grep -q "cosign: try 1 of 5 failed (rekor.sigstore.dev status 502), next in 10s" "$tmp/err" || fail "no try line"
run "fulcio 503" 0 2 "10" '1|Error: getting signer: Post "https://fulcio.sigstore.dev/api/v2/signingCert": status 503' "0|"
# Not real cosign messages (not yet verified end to end): a 5xx with only its reason phrase.
run "fulcio 503 phrase" 0 2 "10" '1|Error: getting signer: fulcio.sigstore.dev: 503 Service Unavailable' "0|"
run "rekor 504 phrase" 0 2 "10" '1|Error: rekor.sigstore.dev returned 504 Gateway Timeout' "0|"
run "rekor deadline" 0 2 "10" '1|Error: Post "https://rekor.sigstore.dev/api/v1/log/entries": context deadline exceeded' "0|"
run "fulcio timeout" 0 2 "10" '1|Error: Post "https://fulcio.sigstore.dev/api/v2/signingCert": dial tcp: i/o timeout' "0|"
run "rekor reset" 0 2 "10" '1|Error: Post "https://rekor.sigstore.dev/api/v1/log/entries": read: connection reset by peer' "0|"
run "rekor EOF" 0 2 "10" '1|Error: Get "https://rekor.sigstore.dev/api/v1/log": unexpected EOF' "0|"
run "five 502s" 1 5 "10 20 40 80" "1|$real" "1|$real" "1|$real" "1|$real" "1|$real"
grep -q "cosign: giving up after 5 tries" "$tmp/err" || fail "no giving-up line"
[ "$(tail -n 1 "$tmp/err")" = "$real" ] || fail "no stderr tail at the end"
run "rekor 413" 1 1 "" '1|Error: Post "https://rekor.sigstore.dev/api/v1/log/entries": status 413'
run "plain 400" 1 1 "" '1|Error: status 400 Bad Request'
run "ghcr 500" 1 1 "" '1|Error: PUT https://ghcr.io/v2/x/manifests/sha256-1.att: status 500'
run "no match" 1 1 "" '1|Error: no matching attestations: rekor.sigstore.dev timeout'
run "host and status on other lines" 1 1 "" '1|Error: Post "https://rekor.sigstore.dev/api/v1/log/entries"\nstatus 502'
run "fulcio 404 phrase" 1 1 "" '1|Error: fulcio.sigstore.dev: 404 Not Found'
run "EOF in a word" 1 1 "" '1|Error: rekor.sigstore.dev: EOFError in /tmp/x'
run "rekor bare EOF" 0 2 "10" '1|Error: Get "https://rekor.sigstore.dev/api/v1/log": EOF' "0|"
run "exit code kept" 3 1 "" "3|Error: unauthorized"
echo "test_cosign_retry: ok"
