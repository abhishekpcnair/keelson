#!/usr/bin/env bash
# Offline test for gateway_values in tests/e2e/lib.sh (#230), with a stub helm.
# Run: tests/e2e/test_gateway_values.sh
set -euo pipefail
cd "$(dirname "$0")/../.."
# shellcheck source=tests/e2e/lib.sh
source tests/e2e/lib.sh   # on_exit: no raw EXIT trap in tests/e2e (#226)
tmp=$(mktemp -d)
# shellcheck disable=SC2016  # expanded at exit, on purpose
on_exit 'rm -rf "$tmp"'
mkdir "$tmp/bin"
# stub: `helm get values keelson -n <ns> -o yaml` prints $STUB_VALUES, or fails when it is "FAIL".
cat > "$tmp/bin/helm" <<'STUB'
#!/usr/bin/env bash
[ "$*" = "get values keelson -n ${STUB_NS:-argocd} -o yaml" ] || { echo "stub helm: unexpected args: $*" >&2; exit 2; }
[ "$STUB_VALUES" != FAIL ] || { echo "Error: release: not found" >&2; exit 1; }
printf '%s\n' "$STUB_VALUES"
STUB
chmod +x "$tmp/bin/helm"
export PATH="$tmp/bin:$PATH"

fails=0
# check <values> <want TLS> <want base> <want curl options>
check() {
  local got
  got="$(STUB_VALUES="$1" bash -c '
    source tests/e2e/lib.sh
    gateway_values >/dev/null
    printf "%s|%s|%s" "$GATEWAY_TLS" "$GATEWAY_BASE" "${GATEWAY_CURL[*]}"')"
  if [[ "$got" == "$2|$3|$4" ]]; then
    echo "ok   ${1//$'\n'/ } -> $got"
  else
    echo "FAIL ${1//$'\n'/ }: got '$got', want '$2|$3|$4'"; fails=$((fails + 1))
  fi
}

check $'domain: kubeflow.test\ntls:\n  issuer: selfsigned' 1 https://kubeflow.test:8080 "-k --connect-to ::127.0.0.1:8080"
check $'domain: kubeflow.example.com\ntls:\n  issuer: existing' 1 https://kubeflow.example.com:8080 "-k --connect-to ::127.0.0.1:8080"
check $'domain: kubeflow.test\ntls:\n  issuer: letsencrypt' 1 https://kubeflow.test:8080 "-k --connect-to ::127.0.0.1:8080"
check $'domain: kubeflow.test\ntls:\n  issuer: none' 0 http://localhost:8080 ""
check $'domain: kubeflow.test\ntls:\n  issuer: external' 0 http://localhost:8080 ""
check 'domain: kubeflow.test' 0 http://localhost:8080 ""
check $'tls:\n  issuer: selfsigned' 0 http://localhost:8080 ""
check 'platform: kind' 0 http://localhost:8080 ""
check 'null' 0 http://localhost:8080 ""
check FAIL 0 http://localhost:8080 ""

# GATEWAY_PORT and ARGOCD_NS are honoured.
got="$(STUB_NS=gitops STUB_VALUES=$'domain: kubeflow.test\ntls:\n  issuer: selfsigned' ARGOCD_NS=gitops GATEWAY_PORT=9443 bash -c '
  source tests/e2e/lib.sh; gateway_values >/dev/null; printf "%s|%s" "$GATEWAY_BASE" "${GATEWAY_CURL[*]}"')"
if [[ "$got" == "https://kubeflow.test:9443|-k --connect-to ::127.0.0.1:9443" ]]; then
  echo "ok   GATEWAY_PORT=9443 ARGOCD_NS=gitops -> $got"
else
  echo "FAIL GATEWAY_PORT=9443 ARGOCD_NS=gitops: got '$got'"; fails=$((fails + 1))
fi

# GATEWAY_TLS and GATEWAY_BASE are exported, for Python smoke tests.
got="$(STUB_VALUES=$'domain: kubeflow.test\ntls:\n  issuer: selfsigned' bash -c '
  source tests/e2e/lib.sh; gateway_values >/dev/null; python3 -c "import os; print(os.environ[\"GATEWAY_TLS\"], os.environ[\"GATEWAY_BASE\"])"')"
if [[ "$got" == "1 https://kubeflow.test:8080" ]]; then
  echo "ok   exported: $got"
else
  echo "FAIL exported: got '$got'"; fails=$((fails + 1))
fi

(( fails == 0 )) || { echo "$fails check(s) failed"; exit 1; }
echo "test_gateway_values: OK"
