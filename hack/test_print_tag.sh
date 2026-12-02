#!/usr/bin/env bash
# Offline test for make print-tag (#198): it prints the pinned upstream tag from
# charts/keelson/values.yaml, as one line, even when TAG is set in the environment.
# Needs no cluster. Run: hack/test_print_tag.sh
set -euo pipefail
cd "$(dirname "$0")/.."
fails=0
check() { if eval "$2"; then echo "ok   $1"; else echo "FAIL $1"; fails=1; fi; }

want="$(python3 -c "import yaml;print(yaml.safe_load(open('charts/keelson/values.yaml'))['upstream']['manifestsRef'])")"
got="$(make -s print-tag 2>&1 || true)"
check "print-tag prints upstream.manifestsRef ($want)" '[[ -n "$want" && "$got" == "$want" ]]'
check "print-tag prints one line" '[[ "$(printf "%s\n" "$got" | wc -l)" -eq 1 ]]'
got_env="$(TAG=not-the-pin make -s print-tag 2>&1 || true)"
check "print-tag ignores TAG from the environment" '[[ "$got_env" == "$want" ]]'
check "the quickstart reads the tag with make print-tag" "grep -qF 'TAG=\"\$(make -s print-tag)\"' docs/quickstart-kind.md"
check "the quickstart has no awk one-liner for the tag" "! grep -q 'awk' docs/quickstart-kind.md"
exit "$fails"
