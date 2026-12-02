#!/usr/bin/env bash
# Offline test for hack/lib/kind_cache.sh and hack/kind-cache-down.sh (#251) with stub docker and kind.
# Run: hack/test_kind_cache.sh
set -euo pipefail
cd "$(dirname "$0")/.."
root="$PWD"
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/bin" "$tmp/c" "$tmp/v" "$tmp/nodes"
# Stub docker. State: $tmp/c/<container>/{image,running,nets,env,label}, $tmp/v/<volume>.
# `exec <node> containerd config dump` prints containerd 2.x output (single quotes) with the CRI
# registry config_path; with $tmp/dumpstyle it prints that style instead: v1 (containerd 1.x,
# double quotes) or transfer (config_path only in the transfer plugin). A node in $tmp/noconfig
# has no config_path. `exec [-i] <node> sh -c <script> _ <args>` runs the script here, with
# /etc/containerd/certs.d in each argument moved to $tmp/nodes/<node>/certs.d and
# /etc/keelson-kind-cache.used to $tmp/nodes/<node>/used. `run` fails for a name in $tmp/failrun.
# A container's image ID is "id:<image>".
cat > "$tmp/bin/docker" <<STUB
#!/usr/bin/env bash
echo "docker \$*" >> "$tmp/calls"
c="$tmp/c" v="$tmp/v"
case "\$1" in
  inspect)
    [ -d "\$c/\$4" ] || exit 1
    case "\$3" in
      *.Image*) printf 'id:%s\n' "\$(cat "\$c/\$4/image")" ;;
      *State.Running*) cat "\$c/\$4/running" ;;
      *Networks*) cat "\$c/\$4/nets" 2>/dev/null; echo ;;
    esac ;;
  image) [ "\$2" = inspect ] && printf 'id:%s\n' "\$5" ;;
  volume)
    case "\$2" in
      inspect) [ -f "\$v/\$3" ] ;;
      create) echo "\$4" > "\$v/\$5" ;;
      ls) for f in "\$v"/*; do [ -f "\$f" ] && [ "label=\$(cat "\$f")" = "\$5" ] && basename "\$f"; done; true ;;
      rm) shift 2; for n in "\$@"; do rm "\$v/\$n"; done ;;
    esac ;;
  run)
    shift; name="" label="" env="" image=""
    while [ \$# -gt 0 ]; do
      case "\$1" in
        -d) ;;
        --name) name="\$2"; shift ;;
        --label) label="\$2"; shift ;;
        --restart|-v) shift ;;
        -e) env="\$2"; shift ;;
        *) image="\$1" ;;
      esac; shift
    done
    grep -qx "\$name" "$tmp/failrun" 2>/dev/null && exit 1
    mkdir "\$c/\$name"; echo "\$image" > "\$c/\$name/image"; echo true > "\$c/\$name/running"
    echo "\$env" > "\$c/\$name/env"; echo "\$label" > "\$c/\$name/label"; echo bridge > "\$c/\$name/nets" ;;
  start) echo true > "\$c/\$2/running" ;;
  rm) shift; [ "\$1" = -f ] && shift; for n in "\$@"; do rm -rf "\${c:?}/\$n"; done ;;
  network) [ "\$2" = connect ] && echo "bridge \$3" > "\$c/\$4/nets" ;;
  ps) for d in "\$c"/*; do [ -d "\$d" ] && [ "label=\$(cat "\$d/label")" = "\$4" ] && basename "\$d"; done; true ;;
  exec)
    shift; [ "\$1" = -i ] && shift; node="\$1"; shift
    if [ "\$1 \$2 \$3" = "containerd config dump" ]; then
      grep -qx "\$node" "$tmp/noconfig" 2>/dev/null && { echo 'version = 3'; exit 0; }
      case "\$(cat "$tmp/dumpstyle" 2>/dev/null)" in
        v1) printf '%s\n' 'version = 2' '[plugins."io.containerd.grpc.v1.cri".registry]' '  config_path = "/etc/containerd/certs.d"' ;;
        transfer) printf '%s\n' 'version = 3' "[plugins.'io.containerd.cri.v1.images'.registry]" "  config_path = ''" \
          "[plugins.'io.containerd.transfer.v1.local']" "  config_path = '/etc/containerd/certs.d'" ;;
        *) printf '%s\n' 'version = 3' "[plugins.'io.containerd.cri.v1.images'.registry]" "  config_path = '/etc/containerd/certs.d'" \
          "[plugins.'io.containerd.transfer.v1.local']" "  config_path = '/etc/containerd/certs.d'" ;;
      esac
      exit 0
    fi
    [ "\$1 \$2" = "sh -c" ] || { echo "unexpected exec: \$*" >&2; exit 2; }
    script="\$3"; shift 3
    mkdir -p "$tmp/nodes/\$node"
    args=(); for a in "\$@"; do a="\${a//\/etc\/containerd\/certs.d/$tmp/nodes/\$node/certs.d}"; args+=("\${a//\/etc\/keelson-kind-cache.used/$tmp/nodes/\$node/used}"); done
    sh -c "\$script" "\${args[@]}" ;;
  *) echo "unexpected: \$*" >&2; exit 2 ;;
esac
STUB
cat > "$tmp/bin/kind" <<STUB
#!/usr/bin/env bash
[ "\$1 \$2 \$3" = "get nodes --name" ] || exit 2
printf '%s\n' \$4-control-plane \$4-worker
STUB
chmod +x "$tmp/bin/docker" "$tmp/bin/kind"
export PATH="$tmp/bin:$PATH"
unset KIND_CACHE KIND_EXPERIMENTAL_PROVIDER
log() { printf '==> %s\n' "$*"; }
die() { printf 'error: %s\n' "$*" >&2; exit 1; }
fail() { echo "FAIL: $*"; exit 1; }
printf '# test\nquay.io\ndocker.io   # Docker Hub\n\n' > "$tmp/registries.txt"
export KIND_CACHE_REGISTRIES_FILE="$tmp/registries.txt"
# shellcheck source=hack/lib/kind_cache.sh
source hack/lib/kind_cache.sh

# 1. Off unless KIND_CACHE=1; any other value is an error.
for v in "" 0; do KIND_CACHE="$v"; ! kind_cache_enabled || fail "KIND_CACHE='$v' turned the cache on"; done
KIND_CACHE=1; kind_cache_enabled || fail "KIND_CACHE=1 did not turn the cache on"
out="$( (KIND_CACHE=yes; kind_cache_enabled) 2>&1)" && fail "KIND_CACHE=yes did not die"
[[ "$out" == *"KIND_CACHE must be 1"* ]] || fail "bad KIND_CACHE message: $out"
unset KIND_CACHE

# 2. The image is pinned by tag and digest, and is the same pin as tests/e2e/registry.yaml.
[[ "$KIND_CACHE_IMAGE" =~ ^docker\.io/library/registry:2\.[0-9]+\.[0-9]+@sha256:[0-9a-f]{64}$ ]] \
  || fail "proxy image not pinned by version tag and digest: $KIND_CACHE_IMAGE"
grep -qF "image: $KIND_CACHE_IMAGE" tests/e2e/registry.yaml || fail "pin differs from tests/e2e/registry.yaml"

# 3. Names, upstream URLs and hosts.toml: the proxy first, upstream as the fallback server.
[[ "$(kind_cache_name public.ecr.aws)" == keelson-cache-public-ecr-aws ]] || fail "name"
[[ "$(kind_cache_upstream docker.io)" == https://registry-1.docker.io ]] || fail "docker.io upstream"
[[ "$(kind_cache_upstream quay.io)" == https://quay.io ]] || fail "quay.io upstream"
toml="$(kind_cache_hosts_toml quay.io)"
[[ "$(head -n1 <<<"$toml")" == "$KIND_CACHE_MARKER" ]] || fail "hosts.toml has no marker first"
grep -qx 'server = "https://quay.io"' <<<"$toml" || fail "hosts.toml has no upstream server: $toml"
grep -qx '\[host."http://keelson-cache-quay-io:5000"\]' <<<"$toml" || fail "hosts.toml has no proxy host"
grep -qx '  capabilities = \["pull", "resolve"\]' <<<"$toml" || fail "proxy must only pull and resolve"
[[ "$(kind_cache_registries | tr '\n' ' ')" == "quay.io docker.io " ]] || fail "registries file not read: $(kind_cache_registries)"

# 4. Start: one proxy and one labelled volume per registry, with the right upstream.
kind_cache_start >/dev/null
[[ "$KIND_CACHE_ACTIVE" == "quay.io docker.io" ]] || fail "active: $KIND_CACHE_ACTIVE"
for r in quay.io docker.io; do
  n="$(kind_cache_name "$r")"
  [[ "$(cat "$tmp/c/$n/image")" == "$KIND_CACHE_IMAGE" ]] || fail "$n image"
  [[ "$(cat "$tmp/c/$n/env")" == "REGISTRY_PROXY_REMOTEURL=$(kind_cache_upstream "$r")" ]] || fail "$n env"
  [[ "$(cat "$tmp/v/$n")" == "$KIND_CACHE_LABEL" ]] || fail "$n volume label"
done
# A second start keeps running proxies; a stopped one is started; an old image is replaced.
: > "$tmp/calls"
echo false > "$tmp/c/keelson-cache-quay-io/running"
echo docker.io/library/registry:2.8.1 > "$tmp/c/keelson-cache-docker-io/image"
out="$(kind_cache_start)"
grep -q '^docker start keelson-cache-quay-io$' "$tmp/calls" || fail "stopped proxy not started"
grep -q '^docker rm -f keelson-cache-docker-io$' "$tmp/calls" || fail "old proxy not removed"
[[ "$(cat "$tmp/c/keelson-cache-docker-io/image")" == "$KIND_CACHE_IMAGE" ]] || fail "old proxy not recreated"
[[ -f "$tmp/v/keelson-cache-docker-io" ]] || fail "volume removed with the old proxy"
[[ "$out" == *"recreating keelson-cache-docker-io"* ]] || fail "no recreate log: $out"
grep -q '^docker run.*keelson-cache-quay-io' "$tmp/calls" && fail "running proxy recreated"
# A proxy that will not start is left out, with a warning, and does not fail.
rm -rf "$tmp/c/keelson-cache-quay-io"; echo keelson-cache-quay-io > "$tmp/failrun"
out="$(kind_cache_start; echo "active=$KIND_CACHE_ACTIVE")"
[[ "$out" == *"could not start the proxy for quay.io"* && "$out" == *"active=docker.io" ]] || fail "failed start: $out"
rm "$tmp/failrun"; kind_cache_start >/dev/null

# 5. Configure: proxies join the kind network; each node gets one hosts.toml per registry.
mkdir -p "$tmp/nodes/k-worker/certs.d/docker.io"
printf 'server = "https://mirror.example"\n' > "$tmp/nodes/k-worker/certs.d/docker.io/hosts.toml"
out="$(kind_cache_configure k; echo "nodes=$KIND_CACHE_NODES active=$KIND_CACHE_ACTIVE")"
for r in quay.io docker.io; do
  grep -qw kind "$tmp/c/$(kind_cache_name "$r")/nets" || fail "$r proxy not on the kind network"
done
[[ "$out" == *"nodes=2 active=quay.io docker.io" ]] || fail "configure: $out"
for f in k-control-plane/certs.d/quay.io k-control-plane/certs.d/docker.io k-worker/certs.d/quay.io; do
  diff <(kind_cache_hosts_toml "$(basename "$f")") "$tmp/nodes/$f/hosts.toml" >/dev/null || fail "$f/hosts.toml"
done
grep -q mirror.example "$tmp/nodes/k-worker/certs.d/docker.io/hosts.toml" || fail "foreign hosts.toml replaced"
[[ "$out" == *"k-worker already has"* ]] || fail "no warning for a foreign hosts.toml: $out"
# A rerun rewrites our own files; it does not connect the network again.
: > "$tmp/calls"; kind_cache_configure k >/dev/null
grep -q 'network connect' "$tmp/calls" && fail "network connected twice"
# A node without containerd config_path is skipped.
rm -rf "$tmp/nodes"; echo k-worker > "$tmp/noconfig"
out="$(kind_cache_configure k; echo "nodes=$KIND_CACHE_NODES")"
[[ "$out" == *"node k-worker has no containerd registry config_path"* && "$out" == *"nodes=1" ]] || fail "noconfig: $out"
[[ -e "$tmp/nodes/k-worker" ]] && fail "hosts.toml written to a node without config_path"
rm "$tmp/noconfig"
# config_path in either quote style, and only in the CRI registry table.
ok() { printf '%s\n' "$@" | kind_cache_config_path_ok; }
ok "[plugins.'io.containerd.cri.v1.images'.registry]" "  config_path = '/etc/containerd/certs.d'" || fail "containerd 2.x single quotes"
ok '[plugins."io.containerd.cri.v1.images".registry]' '  config_path = "/etc/containerd/certs.d"' || fail "double quotes"
ok '[plugins."io.containerd.grpc.v1.cri".registry]' '  config_path = "/etc/containerd/certs.d"' || fail "containerd 1.x table"
ok "[plugins.'io.containerd.transfer.v1.local']" "  config_path = '/etc/containerd/certs.d'" && fail "transfer plugin config_path matched"
ok "[plugins.'io.containerd.cri.v1.images'.registry]" "  config_path = '/etc/containerd/certs.d/x'" && fail "other path matched"
for style in v1 transfer; do
  rm -rf "$tmp/nodes"; echo "$style" > "$tmp/dumpstyle"
  out="$(kind_cache_configure k; echo "nodes=$KIND_CACHE_NODES")"
  case "$style" in
    v1) [[ "$out" == *"nodes=2" ]] || fail "containerd 1.x dump: $out" ;;
    transfer) [[ "$out" == *"nodes=0" && ! -e "$tmp/nodes/k-worker/certs.d" ]] || fail "transfer-only dump: $out" ;;
  esac
done
rm "$tmp/dumpstyle"
# KIND_EXPERIMENTAL_DOCKER_NETWORK names the network the proxies join.
: > "$tmp/calls"; rm -rf "$tmp/nodes"
(KIND_EXPERIMENTAL_DOCKER_NETWORK=kindnet; kind_cache_configure k >/dev/null)
grep -q '^docker network connect kindnet keelson-cache-quay-io$' "$tmp/calls" || fail "KIND_EXPERIMENTAL_DOCKER_NETWORK ignored"
for r in quay.io docker.io; do echo "bridge kind" > "$tmp/c/$(kind_cache_name "$r")/nets"; done
# A registry that is no longer active loses our hosts.toml; a foreign one stays.
rm -rf "$tmp/nodes"; kind_cache_configure k >/dev/null
mkdir -p "$tmp/nodes/k-worker/certs.d/other.io"
printf 'server = "https://mirror.example"\n' > "$tmp/nodes/k-worker/certs.d/other.io/hosts.toml"
KIND_CACHE_ACTIVE="quay.io"; kind_cache_configure k >/dev/null
[[ -e "$tmp/nodes/k-worker/certs.d/docker.io/hosts.toml" ]] && fail "stale hosts.toml of an inactive registry kept"
[[ -f "$tmp/nodes/k-worker/certs.d/quay.io/hosts.toml" && -f "$tmp/nodes/k-worker/certs.d/other.io/hosts.toml" ]] \
  || fail "stale cleanup removed the wrong files"
KIND_CACHE_ACTIVE=""; kind_cache_configure k >/dev/null
[[ -e "$tmp/nodes/k-worker/certs.d/quay.io/hosts.toml" ]] && fail "hosts.toml kept with no proxy running"
KIND_CACHE_ACTIVE="quay.io docker.io"
# A node counts only when a hosts.toml was written there; each such node is marked as used.
rm -rf "$tmp/nodes"; mkdir -p "$tmp/nodes/k-worker/certs.d"
for r in quay.io docker.io; do mkdir -p "$tmp/nodes/k-worker/certs.d/$r"; echo 'server = "x"' > "$tmp/nodes/k-worker/certs.d/$r/hosts.toml"; done
out="$(kind_cache_configure k; echo "nodes=$KIND_CACHE_NODES")"
[[ "$out" == *"nodes=1" ]] || fail "a node with no write counted: $out"
[[ -f "$tmp/nodes/k-control-plane/used" && ! -e "$tmp/nodes/k-worker/used" ]] || fail "used marker"
rm -rf "$tmp/nodes"

# 5a. Summary (Advisor condition 3): with 0 nodes configured, the last line is a warning, never "on for 0 node(s)".
out="$(KIND_CACHE_NODES=2 KIND_CACHE_ACTIVE="quay.io docker.io"; kind_cache_summary)"
[[ "$out" == "image cache: on for 2 node(s); registries: quay.io docker.io."* ]] || fail "summary on: $out"
for active in "" "quay.io"; do
  out="$(KIND_CACHE_NODES=0 KIND_CACHE_ACTIVE="$active"; kind_cache_summary)"
  [[ "$out" == "warning: image cache: "*"not in use: 0 nodes configured"* ]] || fail "summary with 0 nodes (active='$active'): $out"
  [[ "$out" == *"on for 0 node"* ]] && fail "summary says on for 0 nodes: $out"
done
echo k-control-plane > "$tmp/noconfig"; echo k-worker >> "$tmp/noconfig"; rm -rf "$tmp/nodes"
out="$(kind_cache_configure k; kind_cache_summary)"
[[ "$(tail -n1 <<<"$out")" == "warning: image cache: "*"not in use"* ]] || fail "no node with config_path: last line: $out"
rm "$tmp/noconfig"; rm -rf "$tmp/nodes"
grep -q 'log "$(kind_cache_summary)"' hack/kind-up.sh || fail "kind-up does not log kind_cache_summary"
grep -q 'cache_on && KIND_CACHE_NODES > 0' hack/kind-up.sh || fail "kind-up footer says on with 0 nodes"

# 5b. Status: on, used (after clear) or off; hack/kind-cache-status.sh --proof fails unless all are off.
kind_cache_configure k >/dev/null
[[ "$(kind_cache_status k | tr '\n' ' ')" == "k-control-plane on k-worker on " ]] || fail "status on: $(kind_cache_status k)"
out="$(hack/kind-cache-status.sh k)"; [[ "$out" == *"ON for 2 node(s)"*"Not a proof run"* ]] || fail "status script on: $out"
hack/kind-cache-status.sh --proof k >/dev/null 2>&1 && fail "--proof passed with the cache on"
kind_cache_clear k >/dev/null
[[ "$(kind_cache_status k | tr '\n' ' ')" == "k-control-plane used k-worker used " ]] || fail "status used: $(kind_cache_status k)"
out="$(hack/kind-cache-status.sh k)"; [[ "$out" == *"pulled through it earlier"* ]] || fail "status script used: $out"
hack/kind-cache-status.sh --proof k >/dev/null 2>&1 && fail "--proof passed on a used node"
rm -rf "$tmp/nodes"
[[ "$(hack/kind-cache-status.sh --proof k)" == "==> image cache: off" ]] || fail "status script off"

# 6. Clear: removes only our files, and names each one.
kind_cache_configure k >/dev/null
printf 'server = "https://mirror.example"\n' > "$tmp/nodes/k-worker/certs.d/other.io.toml"
mkdir -p "$tmp/nodes/k-worker/certs.d/other.io"
printf 'server = "https://mirror.example"\n' > "$tmp/nodes/k-worker/certs.d/other.io/hosts.toml"
out="$(kind_cache_clear k)"
[[ "$(wc -l <<<"$out")" -eq 4 ]] || fail "clear output: $out"
[[ "$out" == *"k-control-plane $tmp/nodes/k-control-plane/certs.d/quay.io/hosts.toml"* ]] || fail "clear names: $out"
[[ -f "$tmp/nodes/k-worker/certs.d/other.io/hosts.toml" ]] || fail "clear removed a foreign file"
[[ -z "$(kind_cache_clear k)" ]] || fail "second clear removed something"

# 7. kind-cache-down deletes every labelled proxy and volume, and is safe to rerun.
mkdir "$tmp/c/unrelated"; echo x > "$tmp/c/unrelated/label"; echo other > "$tmp/v/unrelated"
out="$(hack/kind-cache-down.sh)"
[[ "$out" == *"2 proxy container(s), 2 volume(s)"* ]] || fail "kind-cache-down: $out"
[[ "$(ls "$tmp/c")" == unrelated && "$(ls "$tmp/v")" == unrelated ]] || fail "kind-cache-down left or removed the wrong things"
[[ "$(hack/kind-cache-down.sh)" == *"nothing to delete"* ]] || fail "kind-cache-down rerun"

# 8. Wiring: kind-up configures the cache before the first pull; the Makefile passes KIND_CACHE.
cfg="$(grep -n 'kind_cache_configure "\$CLUSTER_NAME"' hack/kind-up.sh | cut -d: -f1)"
pull="$(grep -n '^prepull_images ' hack/kind-up.sh | cut -d: -f1)"
[[ -n "$cfg" && -n "$pull" && "$cfg" -lt "$pull" ]] || fail "kind-up must configure the cache before prepull_images"
grep -q 'KIND_CACHE=$(KIND_CACHE) hack/kind-up.sh' Makefile || fail "Makefile does not pass KIND_CACHE"
grep -q '^kind-cache-down:' Makefile || fail "no kind-cache-down target"
grep -qF 'hack/kind-cache-status.sh" ${proof_flag[@]+"${proof_flag[@]}"}' tests/e2e/run.sh || fail "tests/e2e/run.sh does not report the cache status"
[[ "$root" == "$PWD" ]]
echo "test_kind_cache: OK"
