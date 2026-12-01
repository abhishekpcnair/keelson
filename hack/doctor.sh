#!/usr/bin/env bash
# Check the prerequisites for make kind-up and make e2e (#195). Read-only, needs no cluster,
# finishes in seconds. Prints one line per check (ok, warn or FAIL) with a fix, and exits 1 on any FAIL.
# make kind-up runs it first.
#
# Thresholds come from docs/quickstart-kind.md and the upstream README; versions from upstream's
# Kind test script and .github/workflows/e2e.yaml. Nothing here installs tools or uses sudo.
#
# Environment:
#   KIND_EXPERIMENTAL_PROVIDER  "podman" checks Podman instead of Docker (as kind-up.sh does)
#   KIND_UP_ALLOW_LOW_INOTIFY   "1" turns the inotify FAIL into a warning (as kind-up.sh does)
#   UPSTREAM_TAG                kubeflow/manifests tag (default: upstream.manifestsRef in values.yaml)
#   DOCTOR_PROC_VERSION         file read to detect WSL (default /proc/version; tests override it)
#   DOCTOR_PORT                 port to check (default 8080; tests override it)
#   DOCTOR_FOR                  "kind-up" (set by make kind-up) turns the python3 venv FAIL into a warning,
#                               because only make e2e needs a virtual environment
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck source=hack/lib/prereqs.sh
source "$ROOT/hack/lib/prereqs.sh"

MIN_MEM_GB=16    # docs/quickstart-kind.md: "about 16 GB for Docker"; upstream README: "16+ GB of RAM"
MIN_DISK_GB=35   # docs/quickstart-kind.md: Pipelines alone needs 35 GB of disk
PORT="${DOCTOR_PORT:-8080}"   # make e2e and the quickstart forward the gateway to localhost:8080
fails=0

ok()   { printf 'ok    %s\n' "$1"; }
warn() { printf 'warn  %s\n' "$1"; [[ -z "${2:-}" ]] || printf '      fix: %s\n' "$2"; }
fail() { printf 'FAIL  %s\n' "$1"; printf '      fix: %s\n' "$2"; fails=$((fails + 1)); }
have() { command -v "$1" >/dev/null 2>&1; }
# need <tool> <fix>: FAIL when missing.
need() { if have "$1"; then return 0; fi; fail "$1: not on PATH" "$2"; return 1; }

# Tools.
provider="${KIND_EXPERIMENTAL_PROVIDER:-docker}"
tag="${UPSTREAM_TAG:-$(upstream_tag "$ROOT")}"
upstream_script="$ROOT/.cache/upstream/$tag/$UPSTREAM_SCRIPT_REL"
if need kind "install kind: https://kind.sigs.k8s.io/docs/user/quick-start/#installation"; then
  have_kind="$(installed_kind_version)"
  if [[ ! -f "$upstream_script" ]]; then
    warn "kind ${have_kind:-unknown}: minimum unknown, the upstream cache for $tag is missing" "make upstream-cache"
  else
    want_kind="$(upstream_kind_version "$upstream_script")"
    if [[ -z "$want_kind" ]]; then
      # An empty minimum would sort first and pass every version, so say so instead.
      warn "kind ${have_kind:-unknown}: could not read KIND_VERSION from $UPSTREAM_SCRIPT_REL at $tag" "update upstream_kind_version in hack/lib/prereqs.sh"
    elif [[ -z "$have_kind" ]]; then
      fail "kind: could not parse 'kind version'" "install kind $want_kind or newer"
    elif version_at_least "$want_kind" "$have_kind"; then
      ok "kind $have_kind (upstream uses $want_kind)"
    else
      fail "kind $have_kind is older than upstream's $want_kind" "install kind $want_kind or newer"
    fi
  fi
fi
if need kubectl "install kubectl: https://kubernetes.io/docs/tasks/tools/"; then
  have_kc="$(kubectl version --client 2>/dev/null | sed -nE 's/^Client Version: (v[0-9]+\.[0-9]+\.[0-9]+).*/\1/p')"
  ci_kc="$(sed -nE 's/.*kubectl_version: (v[0-9]+\.[0-9]+\.[0-9]+).*/\1/p' "$ROOT/.github/workflows/e2e.yaml" | head -n1)"
  skew=99   # minor versions between the installed kubectl and CI's
  if [[ -n "$have_kc" && -n "$ci_kc" ]]; then
    skew=$(( $(cut -d. -f2 <<<"$have_kc") - $(cut -d. -f2 <<<"$ci_kc") )); skew=${skew#-}
  fi
  if (( skew <= 1 )); then
    ok "kubectl $have_kc (CI uses $ci_kc)"
  else
    warn "kubectl ${have_kc:-unknown} is not within one minor version of CI's ${ci_kc:-unknown}" "install kubectl ${ci_kc:-at the version CI uses}"
  fi
fi
if need helm "install Helm 4: https://helm.sh/docs/intro/install/"; then
  have_helm="$(helm version --template '{{.Version}}' 2>/dev/null)"
  if [[ "$have_helm" == v4.* ]]; then ok "helm $have_helm"
  else fail "helm ${have_helm:-unknown} is not Helm 4" "install Helm 4: https://helm.sh/docs/intro/install/"; fi
fi
need git "install git (Debian and Ubuntu: sudo apt install git)" && ok "git"
need "curl" "install curl (Debian and Ubuntu: sudo apt install curl)" && ok "curl"  # name quoted, so check_downloads.py (D2) does not read it as a download
# kind-up.sh checks the ArgoCD manifest's checksum with one of these.
if have sha256sum || have shasum; then ok "sha256sum or shasum"
else fail "sha256sum or shasum: not on PATH" "install coreutils (Debian and Ubuntu: sudo apt install coreutils)"; fi
if need python3 "install Python 3 (Debian and Ubuntu: sudo apt install python3 python3-venv)"; then
  # Debian and Ubuntu ship venv without ensurepip unless python3-venv is installed, so 'venv' fails.
  venv_msg="python3 cannot make a virtual environment (make e2e needs one)"
  venv_fix="sudo apt install python3-venv (or your OS's venv package)"
  if python3 -c 'import venv, ensurepip' >/dev/null 2>&1; then ok "python3 with the venv module"
  elif [[ "${DOCTOR_FOR:-}" == kind-up ]]; then warn "$venv_msg" "$venv_fix"
  else fail "$venv_msg" "$venv_fix"; fi
fi

# Container runtime: running, memory, disk under its data root.
# A hung daemon must not hang doctor, so 'info' gets a 10 second limit where timeout(1) exists.
info() { if have timeout; then timeout 10 "$provider" info "$@"; else "$provider" info "$@"; fi; }
if need "$provider" "install Docker or Podman; for Podman set KIND_EXPERIMENTAL_PROVIDER=podman"; then
  if [[ "$provider" == podman ]]; then fmt_mem='{{.Host.MemTotal}}' fmt_root='{{.Store.GraphRoot}}'
  else fmt_mem='{{.MemTotal}}' fmt_root='{{.DockerRootDir}}'; fi
  if ! info >/dev/null 2>&1; then
    fail "$provider is installed but not running (or did not answer in 10 seconds)" "start $provider (Docker Desktop, or: sudo systemctl start $provider)"
  else
    ok "$provider is running"
    mem="$(info --format "$fmt_mem" 2>/dev/null)"
    if [[ "$mem" =~ ^[0-9]+$ ]] && (( mem >= MIN_MEM_GB * 1000000000 )); then ok "$provider memory $((mem / 1000000000)) GB"
    elif [[ "$mem" =~ ^[0-9]+$ ]]; then warn "$provider memory $((mem / 1000000000)) GB, below the $MIN_MEM_GB GB a full install needs (make e2e MODULES=core needs less)" "give $provider more memory (Docker Desktop: Settings, Resources; WSL: see the .wslconfig snippet below)"
    else warn "$provider memory: could not read it"; fi
    data_root="$(info --format "$fmt_root" 2>/dev/null)"
    free_kb="$(df -Pk "$data_root" 2>/dev/null | awk 'NR==2{print $4}')"
    if [[ ! "$free_kb" =~ ^[0-9]+$ ]]; then warn "disk: could not read free space under '${data_root:-the data root}' (it may be inside a VM)"
    elif (( free_kb >= MIN_DISK_GB * 1000000 )); then ok "disk $((free_kb / 1000000)) GB free under $data_root"
    else warn "disk $((free_kb / 1000000)) GB free under $data_root, below the $MIN_DISK_GB GB Pipelines needs" "free disk space, or run: $provider system prune"; fi
  fi
fi

# Port 8080: a connect succeeds only when something listens there. Try IPv4 and IPv6 loopback,
# because kubectl port-forward binds both.
if (exec 3<>"/dev/tcp/127.0.0.1/$PORT") 2>/dev/null || (exec 3<>"/dev/tcp/::1/$PORT") 2>/dev/null; then
  warn "port $PORT is in use; make e2e and the quickstart port-forward need it" "stop what listens on it (Linux: ss -ltnp 'sport = :$PORT')"
else
  ok "port $PORT is free"
fi

# inotify (Linux only), with the same values and override as kind-up.sh.
if [[ "$(uname -s)" == Linux ]]; then
  read_inotify
  msg="inotify instances=$inotify_instances watches=$inotify_watches"
  fix="sudo sysctl -w fs.inotify.max_user_instances=$INOTIFY_MIN_INSTANCES fs.inotify.max_user_watches=$INOTIFY_MIN_WATCHES"
  if ! inotify_low; then ok "$msg"
  elif [[ "${KIND_UP_ALLOW_LOW_INOTIFY:-}" == 1 ]]; then warn "$msg, below upstream's values (KIND_UP_ALLOW_LOW_INOTIFY=1)" "$fix"
  else fail "$msg, below upstream's $INOTIFY_MIN_INSTANCES and $INOTIFY_MIN_WATCHES: istio-cni-node crash-loops" "$fix"; fi
fi

# WSL: settings that survive 'wsl --shutdown'.
if [[ -n "${WSL_DISTRO_NAME:-}" ]] || grep -qi microsoft "${DOCTOR_PROC_VERSION:-/proc/version}" 2>/dev/null; then
  cat <<EOF
note  WSL detected. 'sysctl -w' is lost after 'wsl --shutdown'. To keep the settings:
      In %UserProfile%\\.wslconfig on Windows, then run 'wsl --shutdown':
        [wsl2]
        memory=${MIN_MEM_GB}GB
      In /etc/sysctl.d/99-keelson.conf in WSL, then run 'sudo sysctl --system':
        fs.inotify.max_user_instances = $INOTIFY_MIN_INSTANCES
        fs.inotify.max_user_watches = $INOTIFY_MIN_WATCHES
EOF
fi

if (( fails > 0 )); then
  printf '\n%d check(s) failed. Fix them and rerun make doctor.\n' "$fails"
  exit 1
fi
printf '\nAll required checks passed.\n'
