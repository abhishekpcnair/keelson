#!/usr/bin/env bash
# Helpers of the scope private:helm@flux (#445): a chart registry that needs a login, a Git login, and
# the scan that keeps both passwords out of the logs. Sourced by run.sh (MODULES=private) and
# flux/70-private-sources.sh; don't run it. e2e_registry_push (lib/root-app.sh) calls the private_registry_*
# functions when E2E_REG_PRIVATE is set.
# Needs: log, fail, py, engine_namespace (lib.sh). It never prints a password. Passwords go to
# other programs on stdin, in the environment or in a 0600 file, never as an argument.
E2E_GIT_SECRET=e2e-git-login
E2E_REG_SECRET=e2e-registry-login
E2E_REG_USER=e2e
E2E_REG_HOST=registry.e2e-registry.svc:5000   # the host of E2E_REG_REPO (lib/root-app.sh)

# _private_py <command>, all without a cluster:
#   secrets [name]   from GIT_PASSWORD and REG_PASSWORD: a List with the two Secrets that the values
#                    name, or only <name>
#   patterns         from a List of Secrets on stdin: what must never be in a log, one per line: each
#                    password, its base64, the base64 of user:password (a Basic header), each data value
# shellcheck disable=SC2016  # Python, not shell
_PRIVATE_PY='import base64, json, os, sys
b64 = lambda s: base64.b64encode(s.encode()).decode()
if sys.argv[1] == "secrets":
    ns, git, reg, user, host = sys.argv[2:7]
    auth = {"username": user, "password": os.environ["REG_PASSWORD"], "auth": b64(user + ":" + os.environ["REG_PASSWORD"])}
    def secret(name, kind, data):
        return {"apiVersion": "v1", "kind": "Secret", "type": kind, "metadata": {"name": name, "namespace": ns},
                "data": {k: b64(v) for k, v in data.items()}}
    items = [secret(git, "Opaque", {"username": "x-access-token", "password": os.environ["GIT_PASSWORD"]}),
             secret(reg, "kubernetes.io/dockerconfigjson", {".dockerconfigjson": json.dumps({"auths": {host: auth}})})]
    print(json.dumps({"apiVersion": "v1", "kind": "List",
                      "items": [s for s in items if s["metadata"]["name"] in (sys.argv[7:] or (git, reg))]}))
else:
    out = set()
    def add(user, password):
        out.update((password, b64(password), b64(user + ":" + password)))
    for s in json.load(sys.stdin)["items"]:
        data = {k: base64.b64decode(v).decode() for k, v in s["data"].items()}
        if "password" in data:
            add(data["username"], data["password"])
        else:
            out.add(s["data"][".dockerconfigjson"])
            for a in json.loads(data[".dockerconfigjson"])["auths"].values():
                add(a["username"], a["password"])
    if len(out) != 7 or min(map(len, out)) < 16:   # an empty or short pattern would match any file, or nothing
        sys.exit("the two Secrets do not hold two long passwords")
    print("\n".join(sorted(out)))'
# shellcheck disable=SC2120  # 70-private-sources.sh passes a name
private_secrets() { py -c "$_PRIVATE_PY" secrets "$(engine_namespace)" "$E2E_GIT_SECRET" "$E2E_REG_SECRET" "$E2E_REG_USER" "$E2E_REG_HOST" "$@"; }
private_patterns() { py -c "$_PRIVATE_PY" patterns; }
# private_apply: Secrets as JSON on stdin. Server-side, so no annotation keeps a copy of a password.
private_apply() { kubectl apply --server-side --force-conflicts --field-manager=keelson-e2e -f - >/dev/null; }

# private_scan <pattern file> <file or folder>...: fail when one of them holds a pattern. It names the
# files only, and deletes them, so that no artifact upload can take them.
private_scan() {
  local patterns="$1" hits rc=0 f n; shift
  if [[ ! -s "$patterns" ]] || grep -q '^$' "$patterns"; then echo "private_scan: no patterns, or an empty one" >&2; return 1; fi
  n="$(find "$@" -type f | wc -l)" || return 1
  (( n > 0 )) || { echo "private_scan: no file to read in $*" >&2; return 1; }
  hits="$(grep -rlaFf "$patterns" -- "$@")" || rc=$?
  if (( rc == 1 )); then log "No password in $n file(s): $*"; return 0; fi
  (( rc == 0 )) || { echo "private_scan: grep failed" >&2; return 1; }
  while IFS= read -r f; do rm -f -- "$f"; done <<<"$hits"
  echo "private_scan: a password is in: ${hits//$'\n'/ } (deleted)" >&2
  return 1
}

# private_prepare: before the install. Checks the caller's token and makes the registry password.
private_prepare() {
  [[ "$E2E_ENGINE" == flux && "$E2E_INSTALL" == helm ]] || fail "MODULES=private runs only with E2E_ENGINE=flux and E2E_INSTALL=helm (#445)"
  [[ -n "${E2E_GIT_TOKEN:-}" ]] || fail "MODULES=private needs a GitHub token in E2E_GIT_TOKEN. It needs no scope: it reads a public repository"
  command -v perl >/dev/null || fail "missing 'perl' on PATH (it makes the htpasswd line)"
  E2E_PRIVATE_DIR="$(mktemp -d)"   # 0700. run.sh removes it, after its exit handler has scanned the diagnostics
  E2E_REG_PASSWORD="$(python3 -c 'import secrets; print(secrets.token_hex(24))')"
  # shellcheck disable=SC2034
  E2E_REG_PRIVATE=1   # e2e_registry_push reads it
  # shellcheck disable=SC2119
  GIT_PASSWORD="$E2E_GIT_TOKEN" REG_PASSWORD="$E2E_REG_PASSWORD" private_secrets >"$E2E_PRIVATE_DIR/secrets.json" \
    || fail "could not make the Secrets of the private sources"
  private_patterns <"$E2E_PRIVATE_DIR/secrets.json" >"$E2E_PRIVATE_DIR/patterns" || fail "could not make the scan patterns"
  unset E2E_GIT_TOKEN   # no later child process gets it
}

# private_htpasswd: the htpasswd line of the registry user. The registry reads bcrypt only. perl's crypt()
# is the C library's, which has bcrypt on Ubuntu and Debian; the tool htpasswd may not be installed.
private_htpasswd() {
  local salt hash
  salt="$(python3 -c 'import secrets, string
a = "./" + string.ascii_letters + string.digits
print("".join(secrets.choice(a) for _ in range(21)) + ".")')"
  # shellcheck disable=SC2016  # Perl, not shell
  hash="$(printf '%s' "$E2E_REG_PASSWORD" | perl -e 'local $/; print crypt(<STDIN>, $ARGV[0]) // ""' "\$2b\$10\$$salt")"
  if [[ "$hash" != "\$2b\$10\$"* || ${#hash} != 60 ]]; then echo "perl's crypt() has no bcrypt here" >&2; return 1; fi
  printf '%s:%s\n' "$E2E_REG_USER" "$hash"
}

# private_registry_lock: turn on basic auth in the e2e registry (tests/e2e/registry.yaml). The probe
# becomes a TCP one: an HTTP probe has no login and would get 401. Recreate: the open pod is gone before
# the locked one starts, so the port-forward can't reach the open one.
private_registry_lock() {
  local line
  line="$(private_htpasswd)" || fail "could not make the htpasswd line of the e2e registry"
  kubectl -n e2e-registry create secret generic registry-htpasswd --from-file=htpasswd=/dev/stdin --dry-run=client -o json <<<"$line" \
    | private_apply || fail "could not create the htpasswd Secret of the e2e registry"
  kubectl -n e2e-registry patch deployment registry --type=strategic -p '{"spec": {"strategy": {"type": "Recreate", "rollingUpdate": null}, "template": {"spec": {
    "volumes": [{"name": "auth", "secret": {"secretName": "registry-htpasswd"}}],
    "containers": [{"name": "registry",
      "env": [{"name": "REGISTRY_AUTH", "value": "htpasswd"}, {"name": "REGISTRY_AUTH_HTPASSWD_REALM", "value": "e2e"},
              {"name": "REGISTRY_AUTH_HTPASSWD_PATH", "value": "/auth/htpasswd"}],
      "volumeMounts": [{"name": "auth", "mountPath": "/auth", "readOnly": true}],
      "readinessProbe": {"httpGet": null, "tcpSocket": {"port": 5000}}}]}}}}' >/dev/null \
    || fail "could not turn on the login of the e2e registry"
}

# private_registry_login <host:port>: a helm login that lives in E2E_PRIVATE_DIR only.
private_registry_login() {
  export HELM_REGISTRY_CONFIG="$E2E_PRIVATE_DIR/helm-registry.json"
  printf '%s' "$E2E_REG_PASSWORD" | helm registry login "$1" --plain-http --username "$E2E_REG_USER" --password-stdin >/dev/null 2>&1 \
    || fail "helm registry login to the e2e registry failed"
}

# _registry_code <url> [password]: the HTTP code of a GET, with no login or with this password.
_registry_code() {
  local -a auth=()
  if (( $# > 1 )); then auth=(-K -); fi
  printf 'user = "%s:%s"\n' "$E2E_REG_USER" "${2:-}" | curl -s -o /dev/null -w '%{http_code}' --max-time 15 ${auth[@]+"${auth[@]}"} \
    -H 'Accept: application/vnd.oci.image.manifest.v1+json' "$1" || true
}
# private_registry_refuses <base url> <chart version>: the registry really is private: a pull of the
# chart under test gets 401 with no login and with a wrong password, and 200 with the right one. Runs
# before the install, so a Ready OCIRepository means that Flux used the Secret.
private_registry_refuses() {
  local url="$1/v2/charts/keelson/manifests/$2" none wrong right
  none="$(_registry_code "$url")" wrong="$(_registry_code "$url" not-the-password)" right="$(_registry_code "$url" "$E2E_REG_PASSWORD")"
  log "The e2e registry answers a pull of keelson $2: no login $none, wrong password $wrong, right password $right"
  [[ "$none $wrong $right" == "401 401 200" ]] || fail "the e2e registry is not private: want 401, 401 and 200"
}

# private_source_args: the helm arguments that name the two Secrets, one per line.
private_source_args() {
  printf '%s\n' --set "gitops.flux.upstream.secretRef.name=$E2E_GIT_SECRET" --set "gitops.flux.selfSource.secretRef.name=$E2E_REG_SECRET"
}
