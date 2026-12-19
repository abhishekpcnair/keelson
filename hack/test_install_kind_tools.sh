#!/usr/bin/env bash
# Offline test for hack/install_kind_tools.sh (#259) with stub curl, sleep and uname.
# Run: hack/test_install_kind_tools.sh
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT="$PWD"
SCRIPT="$ROOT/hack/install_kind_tools.sh"
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
mkdir "$tmp/bin"
fails=0
pass() { printf 'ok   %s\n' "$*"; }
fail() { printf 'FAIL %s\n' "$*"; fails=$((fails + 1)); }
check() { local name="$1"; shift; if "$@"; then pass "$name"; else fail "$name"; fi; }

# The stub serves these bytes; the copy of the script under test pins their sha256.
printf 'kind-bytes\n' > "$tmp/kind.good"
printf 'kubectl-bytes\n' > "$tmp/kubectl.good"
kind_sha=$(sha256sum "$tmp/kind.good" | cut -d' ' -f1)
kubectl_sha=$(sha256sum "$tmp/kubectl.good" | cut -d' ' -f1)
sed -e "s/^KIND_SHA256=.*/KIND_SHA256=$kind_sha/" \
    -e "s/^KUBECTL_SHA256=.*/KUBECTL_SHA256=$kubectl_sha/" "$SCRIPT" > "$tmp/install.sh"
chmod +x "$tmp/install.sh"
if ! { grep -qx "KIND_SHA256=$kind_sha" "$tmp/install.sh" && grep -qx "KUBECTL_SHA256=$kubectl_sha" "$tmp/install.sh"; }; then
  echo "FAIL could not replace the sha256 pins in a copy of the script"; exit 1
fi

# stub curl: records each call's arguments (one line per call) and writes the -o file.
# KIND_MODE: good (default), empty-first (empty body on the first kind call), empty (always
# empty), nofile (exit 0, writes nothing) or fail (exit 22, writes nothing). KUBECTL_MODE: good
# (default) or empty.
cat > "$tmp/bin/curl" <<STUB
#!/usr/bin/env bash
echo "\$*" >> "$tmp/calls"
out="" url=""
while [ \$# -gt 0 ]; do
  case "\$1" in
    -o) out="\$2"; shift 2 ;;
    http*) url="\$1"; shift ;;
    *) shift ;;
  esac
done
case "\$url" in
  */kind-linux-amd64) bin=kind ;;
  */kubectl) bin=kubectl ;;
  *) echo "unexpected url: \$url" >&2; exit 2 ;;
esac
mode="\${KUBECTL_MODE:-good}"
if [ "\$bin" = kind ]; then
  mode="\${KIND_MODE:-good}"
  n=\$(cat "$tmp/kind.count" 2>/dev/null || echo 0); n=\$((n + 1)); echo \$n > "$tmp/kind.count"
  if [ "\$mode" = empty-first ]; then
    if [ "\$n" -eq 1 ]; then mode=empty; else mode=good; fi
  fi
fi
case "\$mode" in
  good) cp "$tmp/\$bin.good" "\$out" ;;
  empty) : > "\$out" ;;
  nofile) : ;;
  fail) echo "curl: (22) The requested URL returned error: 503" >&2; exit 22 ;;
esac
STUB
cat > "$tmp/bin/sleep" <<STUB
#!/usr/bin/env bash
echo "sleep \$*" >> "$tmp/sleeps"
STUB
# stub uname: UNAME_M (default x86_64) and UNAME_S (default Linux).
cat > "$tmp/bin/uname" <<'STUB'
#!/usr/bin/env bash
case "$1" in
  -m) echo "${UNAME_M:-x86_64}" ;;
  -s) echo "${UNAME_S:-Linux}" ;;
  *) exit 2 ;;
esac
STUB
chmod +x "$tmp/bin/curl" "$tmp/bin/sleep" "$tmp/bin/uname"
export PATH="$tmp/bin:$PATH"
export INSTALL_KIND_TOOLS_PAUSE=0

# run <name> [env...]: run the copy into a fresh, missing dest dir. Sets rc, out and dest.
run() {
  local name="$1"; shift
  rm -f "$tmp/calls" "$tmp/sleeps" "$tmp/kind.count"
  dest="$tmp/dest-$name/bin"
  rc=0
  out=$(env "$@" "$tmp/install.sh" "$dest" 2>&1) || rc=$?
}
calls() { grep -c "$1" "$tmp/calls" 2>/dev/null || true; }
nothing_installed() { [[ ! -e "$dest/kind" && ! -e "$dest/kubectl" ]]; }

# 1. Good downloads: both land in the (created) dest dir, mode 0755, with the stub's bytes.
run good
check "good: exit 0" [ "$rc" -eq 0 ]
check "good: kind installed with the served bytes" cmp -s "$dest/kind" "$tmp/kind.good"
check "good: kubectl installed with the served bytes" cmp -s "$dest/kubectl" "$tmp/kubectl.good"
check "good: kind mode 0755" [ "$(stat -c %a "$dest/kind" 2>/dev/null)" = 755 ]
check "good: kubectl mode 0755" [ "$(stat -c %a "$dest/kubectl" 2>/dev/null)" = 755 ]
check "good: one call per binary" [ "$(wc -l < "$tmp/calls")" -eq 2 ]
check "good: kind URL from KIND_VERSION" \
  grep -q "https://github.com/kubernetes-sigs/kind/releases/download/v0.33.0/kind-linux-amd64" "$tmp/calls"
check "good: kubectl URL from KUBECTL_VERSION" \
  grep -q "https://dl.k8s.io/release/v1.37.0/bin/linux/amd64/kubectl" "$tmp/calls"

# 2. The #259 symptom: an empty body on the first kind download, then good bytes.
run empty-first KIND_MODE=empty-first
check "empty-first: exit 0" [ "$rc" -eq 0 ]
check "empty-first: logs the mismatch" grep -q "attempt 1/3: sha256 mismatch for kind" <<<"$out"
check "empty-first: 2 kind calls" [ "$(calls kind-linux-amd64)" -eq 2 ]
check "empty-first: kind installed with the served bytes" cmp -s "$dest/kind" "$tmp/kind.good"
check "empty-first: pauses with the test's 0" grep -qx "sleep 0" "$tmp/sleeps"

# 3. Always empty, or no file: 3 attempts, exit 1, nothing installed.
run empty KIND_MODE=empty
check "empty: exit 1" [ "$rc" -eq 1 ]
check "empty: 3 kind calls" [ "$(calls kind-linux-amd64)" -eq 3 ]
check "empty: logs attempt 3/3" grep -q "attempt 3/3: sha256 mismatch for kind" <<<"$out"
check "empty: nothing installed" nothing_installed
# Same with curl exit 0 and no -o file: each is a failed attempt, not a script exit.
run nofile KIND_MODE=nofile
check "nofile: exit 1" [ "$rc" -eq 1 ]
check "nofile: 3 kind calls" [ "$(calls kind-linux-amd64)" -eq 3 ]
check "nofile: logs attempt 3/3" grep -q "attempt 3/3: sha256 mismatch for kind (got missing)" <<<"$out"
check "nofile: nothing installed" nothing_installed

# 4. curl fails (exit 22): each failure is one attempt; 3 attempts, exit 1, nothing installed.
run fail KIND_MODE=fail
check "fail: exit 1" [ "$rc" -eq 1 ]
check "fail: 3 kind calls" [ "$(calls kind-linux-amd64)" -eq 3 ]
check "fail: logs the curl exit" grep -q "attempt 3/3: download failed for kind (curl exit 22)" <<<"$out"
check "fail: no kubectl download after kind gave up" [ "$(calls /kubectl)" -eq 0 ]
check "fail: nothing installed" nothing_installed

# 5. All or nothing: kind verifies, kubectl never does; kind must not be installed either.
run kubectl-empty KUBECTL_MODE=empty
check "kubectl-empty: exit 1" [ "$rc" -eq 1 ]
check "kubectl-empty: kind verified first" grep -q "kind: checksum OK" <<<"$out"
check "kubectl-empty: logs attempt 3/3" grep -q "attempt 3/3: sha256 mismatch for kubectl" <<<"$out"
check "kubectl-empty: nothing installed" nothing_installed

# 6. Flags: every call carries the #208 retry flags and the #259 time bounds.
run flags KIND_MODE=empty-first
for f in -fsSL "--retry 5" --retry-all-errors "--retry-delay 5" "--retry-max-time 300" \
         "--connect-timeout 20" "--max-time 120"; do
  check "flags: every call has $f" [ "$(grep -cE -- "(^| )$f( |\$)" "$tmp/calls")" -eq "$(wc -l < "$tmp/calls")" ]
done

# 7. Not Linux x86_64: exit 1 before any download, naming the machine type.
run arm UNAME_M=aarch64
check "arm: exit 1" [ "$rc" -eq 1 ]
check "arm: names the machine type" grep -q "this machine is Linux aarch64" <<<"$out"
check "arm: no download" [ ! -e "$tmp/calls" ]
check "arm: nothing installed" nothing_installed

# 8. Usage: no dest dir is an error.
rc=0; out=$("$tmp/install.sh" 2>&1) || rc=$?
check "usage: exit 2 without a dest dir" [ "$rc" -eq 2 ]
check "usage: prints usage" grep -q "usage:" <<<"$out"

# 9. The real script holds the four pins and builds https URLs from the version variables.
check "pins: KIND_VERSION" grep -Eqx 'KIND_VERSION=v[0-9]+\.[0-9]+\.[0-9]+' "$SCRIPT"
check "pins: KIND_SHA256" grep -Eqx 'KIND_SHA256=[0-9a-f]{64}' "$SCRIPT"
check "pins: KUBECTL_VERSION" grep -Eqx 'KUBECTL_VERSION=v[0-9]+\.[0-9]+\.[0-9]+' "$SCRIPT"
check "pins: KUBECTL_SHA256" grep -Eqx 'KUBECTL_SHA256=[0-9a-f]{64}' "$SCRIPT"
# shellcheck disable=SC2016 # the literal ${...} text is the point
check "pins: kind URL uses KIND_VERSION" grep -Fqx \
  'KIND_URL="https://github.com/kubernetes-sigs/kind/releases/download/${KIND_VERSION}/kind-linux-amd64"' "$SCRIPT"
# shellcheck disable=SC2016 # the literal ${...} text is the point
check "pins: kubectl URL uses KUBECTL_VERSION" grep -Fqx \
  'KUBECTL_URL="https://dl.k8s.io/release/${KUBECTL_VERSION}/bin/linux/amd64/kubectl"' "$SCRIPT"
check "pins: no latest or stable.txt" bash -c "! grep -v '^#' '$SCRIPT' | grep -Eq 'latest|stable\.txt'"

# 10. Drift guard: the pins follow upstream's test script, found the way hack/kind-up.sh finds it
# (UPSTREAM_SCRIPT_REL in hack/lib/prereqs.sh, which kind-up.sh sources).
# It needs .cache/upstream, so it runs locally and in /upstream-bump; in CI it prints skip.
tag="${UPSTREAM_TAG:-$(awk '/^upstream:/{u=1; next} /^[^[:space:]#]/{u=0} u && $1=="manifestsRef:"{gsub(/"/,"",$2); print $2; exit}' "$ROOT/charts/keelson/values.yaml")}"
rel="$(sed -nE 's/^UPSTREAM_SCRIPT_REL="([^"]+)"$/\1/p' "$ROOT/hack/lib/prereqs.sh")"
# A moved UPSTREAM_SCRIPT_REL must fail here, not turn the drift guard into a silent skip.
check "drift: UPSTREAM_SCRIPT_REL found in hack/lib/prereqs.sh" [ -n "$rel" ]
upstream_script="$ROOT/.cache/upstream/$tag/$rel"
if [[ -n "$tag" && -n "$rel" && -f "$upstream_script" ]]; then
  want_kind="$(sed -nE 's/^KIND_VERSION="(v[0-9.]+)".*/\1/p' "$upstream_script" | head -n1)"
  # shellcheck source=hack/lib/prereqs.sh
  source "$ROOT/hack/lib/prereqs.sh"   # upstream_node_image (#284), the reader kind-up.sh uses
  node_image="$(upstream_node_image "$upstream_script")"
  want_kubectl="$(sed -E 's/^.*:(v[0-9]+\.[0-9]+\.[0-9]+).*/\1/' <<<"$node_image")"
  have_kind="$(sed -nE 's/^KIND_VERSION=(v[0-9.]+)$/\1/p' "$SCRIPT")"
  have_kubectl="$(sed -nE 's/^KUBECTL_VERSION=(v[0-9.]+)$/\1/p' "$SCRIPT")"
  check "drift: KIND_VERSION $have_kind matches upstream $tag ($want_kind)" \
    [ -n "$want_kind" -a "$have_kind" = "$want_kind" ]
  check "drift: KUBECTL_VERSION $have_kubectl matches upstream $tag node image ($want_kubectl)" \
    [ -n "$want_kubectl" -a "$have_kubectl" = "$want_kubectl" ]
else
  echo "skip: no upstream cache at .cache/upstream/$tag ($rel); the drift guard did not run"
fi

if [[ "$fails" -gt 0 ]]; then
  echo "test_install_kind_tools: $fails failed"
  exit 1
fi
echo "test_install_kind_tools: all passed"
