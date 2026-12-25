#!/usr/bin/env bash
# Offline tests for tests/e2e/lib/private_sources.sh (#445). Needs no cluster. Run: tests/e2e/test_private_sources.sh
set -euo pipefail
cd "$(dirname "$0")/../.."
unset E2E_ENGINE_NS E2E_GIT_TOKEN
export E2E_ENGINE=flux E2E_INSTALL=helm
# shellcheck source=tests/e2e/lib.sh
source tests/e2e/lib.sh
# shellcheck source=tests/e2e/lib/private_sources.sh
source tests/e2e/lib/private_sources.sh
tmp=$(mktemp -d)
export TMPDIR="$tmp"   # private_prepare makes a folder and leaves it to run.sh
# shellcheck disable=SC2016  # expanded at exit, on purpose
on_exit 'rm -rf "$tmp"'
fails=0
# expect <name> <got> <want>
expect() {
  if [[ "$2" == "$3" ]]; then echo "ok   $1"; else echo "FAIL $1: got '$2', want '$3'"; fails=$((fails + 1)); fi
}
rc() { local r=0; ( "$@" ) >/dev/null 2>&1 || r=$?; echo "$r"; }
b64() { printf '%s' "$1" | base64 -w0; }
token=not-a-token-0123456789 password=not-a-password-0123456789

# The two Secrets
GIT_PASSWORD="$token" REG_PASSWORD="$password" private_secrets >"$tmp/secrets.json"
get() { py -c 'import json, sys; d = json.load(open(sys.argv[1]))["items"]; print(eval(sys.argv[2]))' "$tmp/secrets.json" "$1"; }
expect "both Secrets, in the Flux namespace" "$(get '[(s["metadata"]["namespace"], s["metadata"]["name"], s["type"]) for s in d]')" \
  "[('flux-system', 'e2e-git-login', 'Opaque'), ('flux-system', 'e2e-registry-login', 'kubernetes.io/dockerconfigjson')]"
expect "the Git Secret holds the token" "$(get 'd[0]["data"]["password"]')" "$(b64 "$token")"
expect "one Secret by name" "$(GIT_PASSWORD=a REG_PASSWORD=b private_secrets e2e-registry-login | grep -o e2e-git-login || echo none)" none
expect "the values name those Secrets" "$(private_source_args | grep -v '^--set$')" "gitops.flux.upstream.secretRef.name=e2e-git-login
gitops.flux.selfSource.secretRef.name=e2e-registry-login"
# shellcheck disable=SC1091
expect "the registry host is the one that Flux reads" "$(source tests/e2e/lib/root-app.sh; echo "${E2E_REG_REPO%%/*}")" "$E2E_REG_HOST"

# The scan: each form of each password is found
private_patterns <"$tmp/secrets.json" >"$tmp/patterns"
mkdir "$tmp/diag"
for form in "$token" "$password" "$(b64 "$token")" "$(b64 "$password")" "$(b64 "x-access-token:$token")" "$(b64 "e2e:$password")" \
            "$(get 'd[1]["data"][".dockerconfigjson"]')"; do
  echo "clean" >"$tmp/diag/clean.txt"; echo "a line with $form in it" >"$tmp/diag/leak.txt"
  expect "scan: a leak fails, names the file and not the password" "$(private_scan "$tmp/patterns" "$tmp/diag" 2>&1 || echo "rc=$?")" \
    "private_scan: a password is in: $tmp/diag/leak.txt
rc=1"
  expect "redact: the password goes, the rest stays" "$(private_redact "$tmp/patterns" <"$tmp/diag/leak.txt")" "a line with *** in it"
done
expect "publish: a leak fails" "$(rc private_publish "$tmp/patterns" "$tmp/diag" "$tmp/up/load")" 1
expect "publish: after a leak nothing is left, in either folder" "$(ls -d "$tmp/diag" "$tmp/up/load" 2>/dev/null || echo none)" none
# grep returns 2 when it can't read a file, also next to a match. chmod does not stop root, so a stub grep.
# grep_two <output>: private_publish of a clean folder with a grep that prints this and returns 2
grep_two() {
  mkdir -p "$tmp/two" "$tmp/up/load"; echo clean >"$tmp/two/a.txt"
  # shellcheck disable=SC2329  # called by private_scan
  grep() { if [[ "$1" == -rlaFf ]]; then echo "$found"; return 2; fi; command grep "$@"; }
  local found="$1"
  private_publish "$tmp/patterns" "$tmp/two" "$tmp/up/load"
}
for found in "" "$tmp/two/a.txt"; do
  expect "publish: grep returns 2 (output '${found##*/}') fails" "$(rc grep_two "$found")" 1
  expect "publish: after grep returns 2 nothing is left" "$(ls -d "$tmp/two" "$tmp/up/load" 2>/dev/null || echo none)" none
done
mkdir "$tmp/diag"; echo clean >"$tmp/diag/clean.txt"
expect "scan: clean files pass" "$(private_scan "$tmp/patterns" "$tmp/diag")" "==> No password in 1 file(s): $tmp/diag"
expect "publish: clean files are moved" "$(private_publish "$tmp/patterns" "$tmp/diag" "$tmp/up/load" >/dev/null; ls "$tmp/up/load"; ls -d "$tmp/diag" 2>/dev/null || echo moved)" "clean.txt
moved"
mkdir "$tmp/diag"; echo clean >"$tmp/diag/clean.txt"
: >"$tmp/none"; printf 'x\n\n' >"$tmp/blank"; mkdir "$tmp/empty"
expect "scan: no patterns is a failure" "$(rc private_scan "$tmp/none" "$tmp/diag")" 1
expect "scan: a blank pattern is a failure" "$(rc private_scan "$tmp/blank" "$tmp/diag")" 1
expect "scan: no file to read is a failure" "$(rc private_scan "$tmp/patterns" "$tmp/empty")" 1
expect "patterns: an empty password is a failure" "$(GIT_PASSWORD='' REG_PASSWORD="$password" private_secrets | rc private_patterns)" 1

# The htpasswd line: bcrypt, and it checks against the password
E2E_REG_PASSWORD="$password"
line="$(private_htpasswd)"
expect "htpasswd: bcrypt for the registry user" "$(cut -c1-11 <<<"$line")" "e2e:\$2b\$10\$"
# shellcheck disable=SC2016  # Perl, not shell
expect "htpasswd: the hash is of the password" "$(perl -e 'print crypt($ARGV[0], $ARGV[1]) eq $ARGV[1] ? "yes" : "no"' "$password" "${line#e2e:}")" yes

# The locked registry: the same objects, a Secret, no HTTP probe, and a new pod for a new password
manifest() { private_registry_manifest tests/e2e/registry.yaml <<<"$1" | py -c 'import json, sys
d = json.load(sys.stdin)["items"]; dep = next(o for o in d if o["kind"] == "Deployment"); t = dep["spec"]["template"]
print(eval(sys.argv[1]))' "$2"; }
expect "registry: the namespace comes first, the Secret before the Deployment" "$(manifest "$line" '[o["kind"] for o in d]')" "['Namespace', 'Secret', 'Deployment', 'Service']"
expect "registry: a TCP probe only" "$(manifest "$line" 't["spec"]["containers"][0]["readinessProbe"]')" "{'tcpSocket': {'port': 5000}}"
expect "registry: a new password changes the pod" \
  "$([[ "$(manifest a 't["metadata"]["annotations"]')" != "$(manifest b 't["metadata"]["annotations"]')" ]] && echo yes)" yes

# Login errors and masks
E2E_PRIVATE_DIR="$tmp"
expect "login: helm's error is shown without the password" \
  "$(helm() { echo "Error: login as e2e with $password refused"; return 1; }; private_registry_login localhost:1 2>&1 || true)" \
  "e2e: FAIL: helm registry login to the e2e registry failed: Error: login as e2e with *** refused"
expect "prepare: masks every pattern in GitHub Actions" "$(GITHUB_ACTIONS=true E2E_GIT_TOKEN="$token" private_prepare | grep -c '^::add-mask::................')" 7
expect "prepare: prints nothing elsewhere" "$(GITHUB_ACTIONS='' E2E_GIT_TOKEN="$token" private_prepare)" ""

# Refusals before the install
expect "prepare: no token" "$(private_prepare 2>&1 || true)" \
  "e2e: FAIL: MODULES=private needs a GitHub token in E2E_GIT_TOKEN. It needs no scope: it reads a public repository"
expect "prepare: only Flux" "$(E2E_ENGINE=argocd E2E_GIT_TOKEN="$token" private_prepare 2>&1 || true)" \
  "e2e: FAIL: MODULES=private runs only with E2E_ENGINE=flux and E2E_INSTALL=helm (#445)"
# registry_answers <codes>: private_registry_refuses with a registry that gives these answers
registry_answers() {
  echo "$*" >"$tmp/codes"
  # shellcheck disable=SC2329  # called by private_registry_refuses
  _registry_code() { local c rest; read -r c rest <"$tmp/codes"; echo "$rest" >"$tmp/codes"; echo "$c"; }
  private_registry_refuses http://localhost:1 0.0.0
}
expect "a private registry" "$(rc registry_answers 401 401 200)" 0
for codes in "200 401 200" "401 200 200" "401 401 401" "401 401 404"; do
  expect "a registry that answers $codes is refused" "$(rc registry_answers "$codes")" 1
done

# No diagnostics step writes a Secret (ruling, amendment 3)
expect "no diagnostics step reads a Secret" \
  "$(sed -n '/^collect_diagnostics()/,/^}/p; /^engine_diagnostics()/,/^}/p' tests/e2e/run.sh tests/e2e/lib/engine_flux.sh | grep -ciE '\bsecrets?\b' || true)" 0

if (( fails )); then echo "$fails test(s) failed" >&2; exit 1; fi
echo "all private source tests passed"
