#!/usr/bin/env bash
# Offline test for hack/doctor.sh (#195) with stub commands. Needs no Docker and no cluster.
# Run: hack/test_doctor.sh
# Stub bodies are single-quoted on purpose: they expand when the stub runs.
# shellcheck disable=SC2016
set -euo pipefail
cd "$(dirname "$0")/.."
real_python="$(command -v python3)"
tmp=$(mktemp -d)
listener=""
cleanup() { [[ -z "$listener" ]] || kill "$listener" 2>/dev/null || true; rm -rf "$tmp"; }
trap cleanup EXIT
fail() { echo "FAIL: $*"; exit 1; }

# A fake repo root, so the test controls the upstream cache and touches nothing real.
root="$tmp/root"
mkdir -p "$root/hack/lib" "$root/charts/keelson" "$root/.github/workflows" \
  "$root/.cache/upstream/t1/tests"
cp hack/doctor.sh "$root/hack/"; cp hack/lib/prereqs.sh "$root/hack/lib/"
printf 'upstream:\n  manifestsRef: "t1"\n' > "$root/charts/keelson/values.yaml"
printf '        with: { install_only: true, version: v0.33.0, kubectl_version: v1.37.0 }\n' > "$root/.github/workflows/e2e.yaml"
printf 'KIND_VERSION="v0.33.0"\n' > "$root/.cache/upstream/t1/tests/install_KinD_create_KinD_cluster_install_kustomize.sh"

# PATH holds only the stubs and the few real tools doctor.sh needs, so a removed stub is "missing".
bin="$tmp/bin"; mkdir "$bin"
for t in bash sed awk sort head cut grep cat dirname; do ln -s "$(command -v "$t")" "$bin/$t"; done
stub() { printf '#!/usr/bin/env bash\n%s\n' "$2" > "$bin/$1"; chmod +x "$bin/$1"; }
stub uname   'echo "${STUB_UNAME:-Linux}"'
stub sysctl  'case "$2" in *instances) echo "${STUB_INST:-2280}" ;; *) echo "${STUB_WATCH:-1255360}" ;; esac'
stub kind    'echo "${STUB_KIND_OUT:-kind ${STUB_KIND:-v0.33.0} go1.24.0 linux/amd64}"'
stub kubectl 'echo "Client Version: ${STUB_KUBECTL:-v1.37.0}"; echo "Kustomize Version: v5.7.1"'
stub helm    'echo "${STUB_HELM:-v4.3.2}"'
stub git     'exit 0'
stub curl    'exit 0'
stub sha256sum 'exit 0'
stub python3 'exit "${STUB_VENV_RC:-0}"'
stub df      'echo "Filesystem 1024-blocks Used Available Capacity Mounted"; echo "/dev/x 1 1 ${STUB_FREE_KB:-50000000} 1% /"'
stub docker  '[[ -z "${STUB_DOCKER_DOWN:-}" ]] || exit 1
case "$*" in *MemTotal*) echo "${STUB_MEM:-16700000000}" ;; *DockerRootDir*) echo /var/lib/docker ;; esac'
# Podman takes different format strings; the stub answers only those, so a wrong one shows up as "could not read".
podman_stub='[[ -z "${STUB_DOCKER_DOWN:-}" ]] || exit 1
case "$*" in *"{{.Host.MemTotal}}"*) echo "${STUB_MEM:-16700000000}" ;; *"{{.Store.GraphRoot}}"*) echo /var/lib/containers/storage ;; esac'

# A port with nothing on it, and one with a listener.
free_port=$("$real_python" -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')
"$real_python" -c 'import socket,sys,time; s=socket.socket(); s.bind(("127.0.0.1",0)); s.listen(); print(s.getsockname()[1]); sys.stdout.flush(); time.sleep(60)' > "$tmp/port" &
listener=$!
for _ in $(seq 1 50); do [[ -s "$tmp/port" ]] && break; sleep 0.1; done
busy_port=$(cat "$tmp/port")

# run [VAR=value ...]: runs doctor.sh with the stubs; sets out and rc.
run() {
  rc=0
  out=$(env -i PATH="$bin" HOME="$tmp" DOCTOR_PORT="$free_port" DOCTOR_PROC_VERSION="$tmp/none" "$@" \
    "$bin/bash" "$root/hack/doctor.sh" 2>&1) || rc=$?
}
has() { grep -qF -- "$1" <<<"$out" || fail "$2: missing '$1' in:"$'\n'"$out"; }

run
(( rc == 0 )) || fail "all good: want exit 0, got $rc:"$'\n'"$out"
has "ok    kind v0.33.0 (upstream uses v0.33.0)" "all good"
has "ok    docker memory 16 GB" "all good"
has "ok    port $free_port is free" "all good"
has "All required checks passed." "all good"
! grep -q 'WSL' <<<"$out" || fail "all good: no WSL note expected"

# Each fail exits 1 and prints a fix on the next line.
check_fail() {   # check_fail <expected line> <env...>
  local want="$1"; shift; run "$@"
  (( rc == 1 )) || fail "$want: want exit 1, got $rc:"$'\n'"$out"
  grep -A1 -F -- "FAIL  $want" <<<"$out" | grep -q '^      fix: ' || fail "$want: no FAIL line with a fix:"$'\n'"$out"
}
check_fail "kind v0.32.0 is older than upstream's v0.33.0" STUB_KIND=v0.32.0
check_fail "helm v3.19.0 is not Helm 4" STUB_HELM=v3.19.0
check_fail "python3 cannot make a virtual environment" STUB_VENV_RC=1
check_fail "docker is installed but not running" STUB_DOCKER_DOWN=1
check_fail "inotify instances=128 watches=1255360, below upstream's" STUB_INST=128
check_fail "podman: not on PATH" KIND_EXPERIMENTAL_PROVIDER=podman
check_fail "kind: could not parse 'kind version'" STUB_KIND_OUT=garbage
mv "$bin/helm" "$tmp/helm"; check_fail "helm: not on PATH"; mv "$tmp/helm" "$bin/helm"
mv "$bin/sha256sum" "$tmp/sha256sum"; check_fail "sha256sum or shasum: not on PATH"; mv "$tmp/sha256sum" "$bin/sha256sum"

# Warnings do not fail the run.
check_warn() {   # check_warn <expected line> <env...>
  local want="$1"; shift; run "$@"
  (( rc == 0 )) || fail "$want: a warning should exit 0, got $rc:"$'\n'"$out"
  has "warn  $want" "$want"
}
check_warn "docker memory 8 GB, below the 16 GB" STUB_MEM=8000000000
check_warn "disk 20 GB free under /var/lib/docker, below the 35 GB" STUB_FREE_KB=20000000
check_warn "kubectl v1.34.0 is not within one minor version of CI's v1.37.0" STUB_KUBECTL=v1.34.0
check_warn "port $busy_port is in use" DOCTOR_PORT="$busy_port"
check_warn "inotify instances=128 watches=1255360, below upstream's values (KIND_UP_ALLOW_LOW_INOTIFY=1)" STUB_INST=128 KIND_UP_ALLOW_LOW_INOTIFY=1
check_warn "kind v0.33.0: minimum unknown, the upstream cache for t2 is missing" UPSTREAM_TAG=t2
check_warn "python3 cannot make a virtual environment (make e2e needs one)" STUB_VENV_RC=1 DOCTOR_FOR=kind-up
check_warn "docker memory: could not read it" STUB_MEM=unknown
check_warn "disk: could not read free space under '/var/lib/docker'" STUB_FREE_KB=n/a

# An upstream script without a KIND_VERSION="..." line warns; it must not pass every kind version.
mkdir -p "$root/.cache/upstream/t3/tests"
printf 'KIND_VERSION=${KIND_VERSION:-v0.34.0}\n' > "$root/.cache/upstream/t3/tests/install_KinD_create_KinD_cluster_install_kustomize.sh"
check_warn "kind v0.33.0: could not read KIND_VERSION from tests/install_KinD_create_KinD_cluster_install_kustomize.sh at t3" UPSTREAM_TAG=t3
! grep -q "upstream uses )" <<<"$out" || fail "t3: an empty minimum must not pass"

# Podman: its own format strings for memory and the data root.
stub podman "$podman_stub"
run KIND_EXPERIMENTAL_PROVIDER=podman
(( rc == 0 )) || fail "podman: want exit 0, got $rc:"$'\n'"$out"
has "ok    podman is running" "podman"
has "ok    podman memory 16 GB" "podman"
has "ok    disk 50 GB free under /var/lib/containers/storage" "podman"
check_fail "podman is installed but not running" KIND_EXPERIMENTAL_PROVIDER=podman STUB_DOCKER_DOWN=1
rm "$bin/podman"

# No inotify check off Linux.
run STUB_UNAME=Darwin STUB_INST=128
(( rc == 0 )) || fail "Darwin: want exit 0, got $rc"
! grep -q inotify <<<"$out" || fail "Darwin: no inotify check expected"

# WSL, from WSL_DISTRO_NAME or /proc/version: the persistent snippets.
echo "Linux version 6.6.87.2-microsoft-standard-WSL2" > "$tmp/proc_version"
for env in WSL_DISTRO_NAME=Ubuntu DOCTOR_PROC_VERSION="$tmp/proc_version"; do
  run "$env"
  has "WSL detected" "$env"
  has "memory=16GB" "$env"
  has "/etc/sysctl.d/99-keelson.conf" "$env"
  has "fs.inotify.max_user_watches = 1255360" "$env"
done
echo "test_doctor: ok"
