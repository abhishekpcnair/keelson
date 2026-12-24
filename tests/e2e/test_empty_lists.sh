#!/usr/bin/env bash
# Offline tests (#388): auth-redirect.sh and prune_protection.sh fail when they find nothing to check.
# A stub kubectl answers the read of the Keelson objects from $STUB_OBJECTS (a list, or FAIL).
# Run: tests/e2e/test_empty_lists.sh
set -euo pipefail
cd "$(dirname "$0")/../.."
# shellcheck source=tests/e2e/lib.sh
source tests/e2e/lib.sh
tmp=$(mktemp -d)
# shellcheck disable=SC2016  # expanded at exit, on purpose
on_exit 'rm -rf "$tmp"'
cat >"$tmp/kubectl" <<'STUB'
#!/usr/bin/env bash
case "$*" in
  *" -l app.kubernetes.io/part-of=keelson "*)
    [ "$STUB_OBJECTS" != FAIL ] || { echo "stub: the API server does not answer" >&2; exit 1; }
    case "$*" in *jsonpath=*) printf '%s' "$STUB_MODULES" ;; *) printf '%s\n' "$STUB_OBJECTS" ;; esac ;;
  "config current-context") echo kind-stub ;;
  "apply -f "*) echo "stub: reached the apply" >&2; exit 1 ;;   # the end of the auth-redirect.sh cases
  *) : ;;   # also the read of sync-options: no live object has Prune=false
esac
STUB
cat >"$tmp/helm" <<'STUB'
#!/usr/bin/env bash
[ "$1" != status ] || echo '{"version": 1}'
STUB
chmod +x "$tmp/kubectl" "$tmp/helm"
export PATH="$tmp:$PATH" STUB_MODULES=''

fails=0
# check <name> <script> <objects> <modules> <want: text of the FAIL line>
check() {
  local out rc=0
  out="$(STUB_OBJECTS="$3" STUB_MODULES="$4" bash "tests/e2e/$2" 2>&1)" || rc=$?
  if (( rc != 0 )) && grep -q "FAIL: .*$5" <<<"$out"; then echo "ok   $1"
  else echo "FAIL $1: exit $rc, want a failure with '$5', got: $out"; fails=$((fails + 1)); fi
}
check "auth-redirect.sh: no module" auth-redirect.sh '{"items": []}' '' "no installed Keelson module found"
check "auth-redirect.sh: objects without a module label" auth-redirect.sh '{"items": []}' $'\n\n' "no installed Keelson module found"
check "auth-redirect.sh: the list can't be read" auth-redirect.sh FAIL '' "could not read the installed modules"
check "auth-redirect.sh: with modules it goes on" auth-redirect.sh '{"items": []}' $'istio\ndashboard\n' "could not apply"

check "prune_protection.sh: no object" prune_protection.sh '{"items": []}' '' "tracks a CRD or a PVC"
check "prune_protection.sh: objects that track neither" prune_protection.sh \
  '{"items": [{"metadata": {"name": "dex"}, "status": {"resources": [{"kind": "Deployment", "name": "dex"}]}}]}' '' "tracks a CRD or a PVC"
check "prune_protection.sh: the list can't be read" prune_protection.sh FAIL '' "could not read the resources"
check "prune_protection.sh: with a CRD it goes on" prune_protection.sh \
  '{"items": [{"metadata": {"name": "pipelines"}, "status": {"resources": [{"kind": "CustomResourceDefinition", "name": "viewers.kubeflow.org"}]}}]}' '' \
  "tracked CRDs or PVCs without.*viewers.kubeflow.org"
if (( fails )); then echo "$fails test(s) failed" >&2; exit 1; fi
echo "test_empty_lists: OK"
