#!/usr/bin/env bash
# Offline test (#399): the suspend block in docs/uninstall.md is the block in ADR 0012 point 3, byte for byte.
# The Flux data-safety check runs the ADR block on a cluster, so users read the text that was run.
# Run by `make rules`; needs no cluster.
set -euo pipefail
# shellcheck source=tests/e2e/lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
root="$E2E_ROOT"
tmp=$(mktemp -d)
# shellcheck disable=SC2016  # expanded at exit, on purpose
on_exit 'rm -rf "$tmp"'

# suspend_block <file> <heading>: the one ```sh block with a suspend patch between <heading> and the
# next heading of any level. Fails when there is not exactly one.
suspend_block() {
  awk -v heading="$2" '
    !fence && /^#+ / { on = ($0 == heading); next }
    on && !fence && $0 == "```sh" { fence = 1; text = ""; next }
    fence && $0 == "```" { fence = 0; if (text ~ /"suspend":true/) { n++; block = text }; next }
    fence { text = text $0 "\n" }
    END { if (n != 1) { printf "%d suspend blocks under \"%s\", want 1\n", n, heading >"/dev/stderr"; exit 1 }
          printf "%s", block }' "$1"
}

# same <uninstall page>: compare its block with the ADR.
same() {
  suspend_block "$root/docs/adr/0012-flux-engine.md" "### 3. Data loss" >"$tmp/adr" || return 1
  suspend_block "$1" "### Keep access: suspend first" >"$tmp/page" || return 1
  diff -u "$tmp/adr" "$tmp/page"
}

page="$root/docs/uninstall.md"
same "$page" || { echo "FAIL docs/uninstall.md: the suspend block differs from ADR 0012 point 3"; exit 1; }
echo "ok   the suspend block equals ADR 0012 point 3"

# The test itself must notice a changed block and a missing one.
sed 's/xargs -r -n1/xargs -n1/' "$page" >"$tmp/changed.md"
grep -v '"suspend":true' "$page" >"$tmp/missing.md"
for bad in changed missing; do
  if same "$tmp/$bad.md" >/dev/null 2>&1; then echo "FAIL a $bad block passes"; exit 1; fi
  echo "ok   a $bad block fails"
done
echo "test_docs_flux_suspend.sh: all passed"
