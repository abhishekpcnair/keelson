#!/usr/bin/env bash
# Run cosign with a bounded retry on Rekor and Fulcio outages (#278).
#
# Usage: hack/cosign_retry.sh <cosign args...>   (for example: sign --yes <ref>)
# Runs `cosign <args>` up to 5 times, with the same arguments every time, so a retry never
# changes what is signed. Waits 10, 20, 40 and 80 s between tries.
# It retries only when one stderr line names rekor.sigstore.dev or fulcio.sigstore.dev and,
# on that same line, shows `status 5NN`, a 5NN with its reason phrase (such as `503 Service
# Unavailable`), a timeout, `deadline exceeded`, `connection reset`, `unexpected EOF` or a
# line that ends in `: EOF`. Only the Rekor line in the test is a real cosign message; the
# Fulcio formats are not yet verified end to end. Anything else (a 4xx such as 413, auth or registry errors, "no matching
# attestations") fails at once with cosign's exit code.
# cosign's stdout passes through unchanged. cosign's stderr is shown after every try, and this
# script's own lines go to stderr only. COSIGN_RETRY_SLEEP replaces `sleep` (for tests).
set -uo pipefail

tries=5
waits=(10 20 40 80)
sleep_cmd=${COSIGN_RETRY_SLEEP:-sleep}
err=$(mktemp)
trap 'rm -f "$err"' EXIT

conditions='status 5[0-9][0-9]|(^|[^0-9])5[0-9][0-9] (Internal Server Error|Bad Gateway|Service Unavailable|Gateway Timeout)|[Tt]imeout|deadline exceeded|connection reset|unexpected EOF|: EOF$'

# Prints "<host> <condition>" for the first retryable stderr line; fails when there is none.
retryable() {
  local line host cond
  while IFS= read -r line; do
    case $line in
      *"no matching attestations"*) continue ;;
    esac
    host=$(grep -oE 'rekor\.sigstore\.dev|fulcio\.sigstore\.dev' <<< "$line" | head -n 1) || true
    [ -n "$host" ] || continue
    cond=$(grep -oE "$conditions" <<< "$line" | head -n 1) || true
    [ -n "$cond" ] || continue
    echo "$host $cond"
    return 0
  done < "$1"
  return 1
}

rc=1
for ((try = 1; try <= tries; try++)); do
  cosign "$@" 2> "$err"
  rc=$?
  cat "$err" >&2
  [ "$rc" -eq 0 ] && exit 0
  if ! reason=$(retryable "$err"); then
    echo "cosign: try $try failed (exit $rc), not a Rekor or Fulcio outage: not retried" >&2
    exit "$rc"
  fi
  [ "$try" -lt "$tries" ] || break
  wait=${waits[try - 1]}
  echo "cosign: try $try of $tries failed ($reason), next in ${wait}s" >&2
  "$sleep_cmd" "$wait"
done
echo "cosign: giving up after $tries tries; the last 10 lines of cosign's stderr:" >&2
tail -n 10 "$err" >&2
exit "$rc"
