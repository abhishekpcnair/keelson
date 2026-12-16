#!/usr/bin/env bash
# Offline test for gateway_values in tests/e2e/lib.sh (#230), with a stub helm and a stub kubectl.
# Run: tests/e2e/test_gateway_values.sh
set -euo pipefail
cd "$(dirname "$0")/../.."
# The cases expect the defaults: a value from the developer's shell must not change them.
unset GATEWAY_PORT ARGOCD_NS E2E_INSTALL NO_PROXY no_proxy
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
# stub: `kubectl -n <ns> get applications.argoproj.io keelson-root -o json` prints $STUB_ROOT,
# or fails when it is unset or "FAIL".
cat > "$tmp/bin/kubectl" <<'STUB'
#!/usr/bin/env bash
[ "$*" = "-n ${STUB_NS:-argocd} get applications.argoproj.io keelson-root -o json" ] || { echo "stub kubectl: unexpected args: $*" >&2; exit 2; }
[ "${STUB_ROOT:-FAIL}" != FAIL ] || { echo 'Error from server (NotFound): applications.argoproj.io "keelson-root" not found' >&2; exit 1; }
printf '%s\n' "$STUB_ROOT"
STUB
chmod +x "$tmp/bin/helm" "$tmp/bin/kubectl"
export PATH="$tmp/bin:$PATH"

fails=0
# expect <name> <got> <want>
expect() {
  if [[ "$2" == "$3" ]]; then
    echo "ok   $1 -> $2"
  else
    echo "FAIL $1: got '$2', want '$3'"; fails=$((fails + 1))
  fi
}
# run_gv [VAR=value ...]: gateway_values in a fresh shell; prints TLS|LOCALHOST|BASE|CURL.
run_gv() {
  env "$@" bash -c '
    source tests/e2e/lib.sh
    gateway_values >/dev/null
    printf "%s|%s|%s|%s" "$GATEWAY_TLS" "$GATEWAY_LOCALHOST" "$GATEWAY_BASE" "${GATEWAY_CURL[*]}"'
}
# check <values> <want TLS|LOCALHOST|BASE|CURL>
check() { expect "${1//$'\n'/ }" "$(run_gv STUB_VALUES="$1")" "$2"; }

tls_test="1|0|https://kubeflow.test:8080|-k --connect-to ::127.0.0.1:8080"
http_test="0|0|http://kubeflow.test:8080|--connect-to ::127.0.0.1:8080"
localhost="0|1|http://localhost:8080|"

check $'domain: kubeflow.test\ntls:\n  issuer: selfsigned' "$tls_test"
check $'domain: kubeflow.example.com\ntls:\n  issuer: existing' "1|0|https://kubeflow.example.com:8080|-k --connect-to ::127.0.0.1:8080"
check $'domain: kubeflow.test\ntls:\n  issuer: letsencrypt' "$tls_test"
# A domain without an issued certificate: still only that domain is served, over HTTP.
check $'domain: kubeflow.test\ntls:\n  issuer: none' "$http_test"
check $'domain: kubeflow.test\ntls:\n  issuer: external' "$http_test"
check 'domain: kubeflow.test' "$http_test"
check $'tls:\n  issuer: selfsigned' "$localhost"
check 'platform: kind' "$localhost"
check 'null' "$localhost"

# No release: the values come from the root Application (root-app mode).
root='{"spec":{"source":{"helm":{"releaseName":"keelson","valuesObject":{"domain":"kubeflow.test","tls":{"issuer":"selfsigned"}}}}}}'
expect "no release, root Application" "$(run_gv STUB_VALUES=FAIL STUB_ROOT="$root" E2E_INSTALL=root-app)" "$tls_test"
expect "no release, root Application without values" \
  "$(run_gv STUB_VALUES=FAIL STUB_ROOT='{"spec":{"source":{"chart":"keelson"}}}' E2E_INSTALL=root-app)" "$localhost"
# Neither: helm mode falls back to localhost, root-app mode fails.
expect "no release, no root Application, helm mode" "$(run_gv STUB_VALUES=FAIL)" "$localhost"
if out="$(run_gv STUB_VALUES=FAIL E2E_INSTALL=root-app 2>&1)"; then
  expect "no release, no root Application, root-app mode" "exit 0: $out" "a failure"
else
  expect "no release, no root Application, root-app mode" \
    "$(grep -o 'root Application keelson-root in argocd could not be read' <<<"$out")" \
    "root Application keelson-root in argocd could not be read"
fi

# GATEWAY_PORT and ARGOCD_NS are honoured.
expect "GATEWAY_PORT=9443 ARGOCD_NS=gitops" \
  "$(run_gv STUB_NS=gitops STUB_VALUES=$'domain: kubeflow.test\ntls:\n  issuer: selfsigned' ARGOCD_NS=gitops GATEWAY_PORT=9443)" \
  "1|0|https://kubeflow.test:9443|-k --connect-to ::127.0.0.1:9443"

# GATEWAY_TLS, GATEWAY_LOCALHOST, GATEWAY_BASE and the domain in NO_PROXY/no_proxy are exported, for
# Python smoke tests and a shell behind a proxy. A second call does not add the domain twice.
# shellcheck disable=SC2016  # expanded by the inner shell
got="$(STUB_VALUES=$'domain: kubeflow.test\ntls:\n  issuer: selfsigned' NO_PROXY=corp.example no_proxy='' bash -c '
  source tests/e2e/lib.sh; gateway_values >/dev/null; gateway_values >/dev/null
  python3 -c "import os; e = os.environ; print(e[\"GATEWAY_TLS\"], e[\"GATEWAY_LOCALHOST\"], e[\"GATEWAY_BASE\"], e[\"NO_PROXY\"], e[\"no_proxy\"])"')"
expect "exported" "$got" "1 0 https://kubeflow.test:8080 kubeflow.test,corp.example kubeflow.test"

# gateway_authz_check: 200 for the profile's default-editor token, then 403 for default/default.
# Stub kubectl prints the token's namespace; stub curl answers $STUB_OK for it and $STUB_DENY otherwise.
mkdir "$tmp/authz"
cat > "$tmp/authz/kubectl" <<'STUB'
#!/usr/bin/env bash
[ "$1 $3 $4" = "-n create token" ] || { echo "stub kubectl: unexpected args: $*" >&2; exit 2; }
echo "token-$2"
STUB
cat > "$tmp/authz/curl" <<'STUB'
#!/usr/bin/env bash
args="$*"
[[ "$args" == *"--connect-to ::127.0.0.1:8080"*"https://kubeflow.test:8080/api/x" ]] || { echo "stub curl: unexpected args: $*" >&2; exit 2; }
if [[ "$args" == *"Bearer token-prof "* ]]; then printf '%s' "$STUB_OK"; else printf '%s' "$STUB_DENY"; fi
STUB
chmod +x "$tmp/authz/kubectl" "$tmp/authz/curl"
authz() {
  PATH="$tmp/authz:$PATH" env "$@" bash -c '
    source tests/e2e/lib.sh
    GATEWAY_BASE=https://kubeflow.test:8080; GATEWAY_CURL=(-k --connect-to ::127.0.0.1:8080)
    gateway_authz_check /api/x prof "x API"' 2>&1 | tail -n 1
}
expect "authz 200/403" "$(authz STUB_OK=200 STUB_DENY=403)" "==> x API: 200 for default-editor, 403 for default/default at https://kubeflow.test:8080"
expect "authz 403 for the editor" "$(authz STUB_OK=403 STUB_DENY=403)" \
  "e2e: FAIL: x API: GET https://kubeflow.test:8080/api/x with a default-editor token from prof -> 403, want 200"
expect "authz 200 for default" "$(authz STUB_OK=200 STUB_DENY=200)" \
  "e2e: FAIL: x API: GET https://kubeflow.test:8080/api/x with the default token of namespace default -> 200, want 403"

# gateway_keep_hint and keep_gateway_forward: what KEEP=1 prints and forwards (#244).
# Stub kubectl: `get svc` prints $STUB_SVC, `port-forward` prints its arguments (the real one runs in the
# foreground), and the root Application can't be read. The stub helm above gives the values.
mkdir "$tmp/keep"
cat > "$tmp/keep/kubectl" <<'STUB'
#!/usr/bin/env bash
case "$*" in
  "get svc -n istio-system -l app=istio-ingressgateway -o jsonpath={.items[0].metadata.name}") printf '%s' "${STUB_SVC:-}" ;;
  "port-forward "*) echo "kubectl $*" ;;
  *" get applications.argoproj.io keelson-root -o json") echo 'Error from server (NotFound)' >&2; exit 1 ;;
  *) echo "stub kubectl: unexpected args: $*" >&2; exit 2 ;;
esac
STUB
chmod +x "$tmp/keep/kubectl"
# keep [VAR=value ...]: keep_gateway_forward in a subshell (it ends in exec); stdout and stderr.
keep() { PATH="$tmp/keep:$PATH" env STUB_SVC=istio-ingressgateway "$@" bash -c 'source tests/e2e/lib.sh; keep_gateway_forward' 2>&1; }
# hint [VAR=value ...]: gateway_values, then gateway_keep_hint only.
hint() { PATH="$tmp/keep:$PATH" env "$@" bash -c 'source tests/e2e/lib.sh; gateway_values >/dev/null; gateway_keep_hint'; }
nl=$'\n'
selfsigned=$'domain: kubeflow.test\ntls:\n  issuer: selfsigned'
hosts_line='==> For a browser, add this line to /etc/hosts (on WSL with a Windows browser, to C:\Windows\System32\drivers\etc\hosts):'
want_tls="==> KEEP=1: forwarding the gateway port 443 to localhost:8080 (Ctrl-C to stop)
==> Open https://kubeflow.test:8080/ . The Gateway serves only kubeflow.test, so http://localhost:8080 gets no route.
$hosts_line
==>   127.0.0.1 kubeflow.test
==> If the certificate is not from a public CA (tls.issuer selfsigned), the browser warns once.
==> Without a hosts entry: curl -k --connect-to ::127.0.0.1:8080 https://kubeflow.test:8080/"
want_local="==> KEEP=1: forwarding the gateway port 80 to http://localhost:8080 (Ctrl-C to stop)"
expect "hint, no domain" "$(hint STUB_VALUES='platform: kind')" "$want_local"
expect "hint, domain + selfsigned" "$(hint STUB_VALUES="$selfsigned")" "$want_tls"
expect "hint, domain + none" "$(hint STUB_VALUES=$'domain: kubeflow.test\ntls:\n  issuer: none')" \
"==> KEEP=1: forwarding the gateway port 80 to localhost:8080 (Ctrl-C to stop)
==> Open http://kubeflow.test:8080/ . The Gateway serves only kubeflow.test, so http://localhost:8080 gets no route.
$hosts_line
==>   127.0.0.1 kubeflow.test
==> Without a hosts entry: curl --connect-to ::127.0.0.1:8080 http://kubeflow.test:8080/"
expect "hint, GATEWAY_PORT=9443" "$(hint STUB_VALUES="$selfsigned" GATEWAY_PORT=9443)" "${want_tls//8080/9443}"
# The printed curl line runs as printed: a shell splits it back into the same arguments.
# shellcheck disable=SC2016  # expanded by the inner shell
got="$(STUB_VALUES="$selfsigned" PATH="$tmp/keep:$PATH" bash -c '
  source tests/e2e/lib.sh; gateway_values >/dev/null
  line="$(gateway_keep_hint | sed -n "s/^==> Without a hosts entry: //p")"
  curl() { printf "<%s>" "$@"; }; eval "$line"')"
expect "hint, curl line splits back" "$got" "<-k><--connect-to><::127.0.0.1:8080><https://kubeflow.test:8080/>"

expect "keep, domain + selfsigned" "$(keep STUB_VALUES="$selfsigned")" \
  "$want_tls${nl}kubectl port-forward -n istio-system svc/istio-ingressgateway 8080:443"
expect "keep, no domain" "$(keep STUB_VALUES='platform: kind')" \
  "$want_local${nl}kubectl port-forward -n istio-system svc/istio-ingressgateway 8080:80"
# Values not readable, E2E_INSTALL unset: gateway_values logs the fallback, the hint is one line, port 80.
expect "keep, values not readable" "$(keep STUB_VALUES=FAIL)" \
  "==> could not read the values of release keelson or of the root Application keelson-root; reaching the gateway at http://localhost:8080
$want_local${nl}kubectl port-forward -n istio-system svc/istio-ingressgateway 8080:80"
# No gateway Service: non-zero exit, no hint lines, no forward.
if out="$(keep STUB_VALUES="$selfsigned" STUB_SVC=)"; then
  expect "keep, no gateway Service" "exit 0: $out" "a failure"
else
  expect "keep, no gateway Service" "$out" "e2e: FAIL: no istio-ingressgateway Service in istio-system"
fi

(( fails == 0 )) || { echo "$fails check(s) failed"; exit 1; }
echo "test_gateway_values: OK"
