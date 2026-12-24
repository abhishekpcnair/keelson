#!/usr/bin/env bash
# Create a local Kind cluster that matches upstream Kubeflow's CI shape, then
# install a pinned ArgoCD (or Flux) and metrics-server. For Kind, dev and CI only (ADR 0003). Safe to rerun.
#
# The Kind cluster config (1 control-plane, 2 workers, kubeadm
# service-account-issuer patch) is adapted from kubeflow/manifests
# tests/install_KinD_create_KinD_cluster_install_kustomize.sh (Apache-2.0).
# See NOTICE. The node image is read from that file at the pinned tag, not copied.
#
# Environment:
#   UPSTREAM_TAG     kubeflow/manifests tag (default: upstream.manifestsRef in values.yaml)
#   KIND_NODE_IMAGE  override the node image (tag@sha256:digest)
#   KIND_EXPERIMENTAL_PROVIDER  set to "podman" to use Podman instead of Docker
#   CLUSTER_NAME     default: keelson
#   KEELSON_ENGINE   argocd (default) or flux: the GitOps engine to install, never both (#384).
#                    With flux, install Keelson with gitops.engine=flux (E2E_ENGINE=flux make e2e).
#   PREPULL_TRIES    pull tries per image and node (default 5; hack/lib/prepull.sh)
#   IMAGE_CACHE_DIR  absolute path of the engine image cache, for CI (default empty: off;
#                    hack/lib/image_cache.sh, #250)
#   KIND_CACHE       1: use a local pull-through image cache, for a developer's laptop (default
#                    empty: off). Never for a proof run. hack/lib/kind_cache.sh, #251
#   KIND_UP_WORKSPACE_IMAGES  1 pre-pulls the test Workspace image into the workers, 0 skips it (#276).
#                    Unset: on (off when CI=true), and a missing cache or PyYAML only warns.
set -euo pipefail

ARGOCD_VERSION="v3.6.7"
# sha256 of manifests/install.yaml at ARGOCD_VERSION. Bump both together; get the hash from
#   curl -fsSL https://raw.githubusercontent.com/argoproj/argo-cd/<version>/manifests/install.yaml | sha256sum
ARGOCD_INSTALL_SHA256="d66136c93d0bb5af563e5dc784dfdf1276e13a2e2dbcd559454c84ebebcfbb04"
FLUX_VERSION="v2.10.2"
# sha256 of the install.yaml release asset at FLUX_VERSION. Bump both together; get the hash from
#   curl -fsSL https://github.com/fluxcd/flux2/releases/download/<version>/install.yaml | sha256sum
FLUX_INSTALL_SHA256="428a968ef6b2bcb3c2b9b99ec03add8cf2384374c2df3fedb2e8c32e3c8fc374"
METRICS_SERVER_VERSION="v0.9.2"
# sha256 of the components.yaml release asset at METRICS_SERVER_VERSION. Bump both together; get the hash from
#   curl -fsSL https://github.com/kubernetes-sigs/metrics-server/releases/download/<version>/components.yaml | sha256sum
METRICS_SERVER_SHA256="2c8b89d78dadd8e0b73c8d00a684d5e5e067f622616ef0f6af9b0278638cf504"
CLUSTER_NAME="${CLUSTER_NAME:-keelson}"
CONTEXT="kind-${CLUSTER_NAME}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck source=hack/lib/prereqs.sh
source "$ROOT/hack/lib/prereqs.sh"   # UPSTREAM_SCRIPT_REL, version and inotify checks (shared with hack/doctor.sh)

log() { printf '==> %s\n' "$*"; }
die() { printf 'error: %s\n' "$*" >&2; exit 1; }
# ksn KSN-NNN "<message>": error codes, documented in docs/troubleshooting/codes.md (#212).
# shellcheck source=hack/lib/ksn.sh
source "$ROOT/hack/lib/ksn.sh"

engine="${KEELSON_ENGINE:-argocd}"
case "$engine" in
  argocd)
    engine_title="ArgoCD $ARGOCD_VERSION" engine_ns=argocd engine_sha256="$ARGOCD_INSTALL_SHA256"
    engine_url="https://raw.githubusercontent.com/argoproj/argo-cd/${ARGOCD_VERSION}/manifests/install.yaml"
    other_crd=customresourcedefinition/kustomizations.kustomize.toolkit.fluxcd.io ;;
  flux)
    engine_title="Flux $FLUX_VERSION" engine_ns=flux-system engine_sha256="$FLUX_INSTALL_SHA256"
    engine_url="https://github.com/fluxcd/flux2/releases/download/${FLUX_VERSION}/install.yaml"
    PREPULL_LABEL="Flux images"
    other_crd=customresourcedefinition/applications.argoproj.io ;;
  *) die "KEELSON_ENGINE must be argocd or flux, not '$engine'" ;;
esac

# 1. Prerequisites. We never download binaries or use sudo.
provider="${KIND_EXPERIMENTAL_PROVIDER:-docker}"
for bin in kind kubectl curl "$provider"; do
  command -v "$bin" >/dev/null || die "missing '$bin' on PATH; install it and rerun"
done
"$provider" info >/dev/null 2>&1 || die "'$provider' is installed but not running"
# --retry-all-errors (used by every download below) needs curl 7.71.0 or later. Before 7.73,
# plain --help lists every option; from 7.73 that needs --help all. Capture first: grep -q
# would close the pipe early and pipefail would report curl's SIGPIPE.
curl_help="$(curl --help all 2>/dev/null; curl --help 2>/dev/null)" || true
[[ "$curl_help" == *--retry-all-errors* ]] \
  || die "curl 7.71.0 or later is needed (for --retry-all-errors); found: $(curl --version | head -1)"
if command -v sha256sum >/dev/null; then
  sha256() { sha256sum "$1" | cut -d' ' -f1; }
elif command -v shasum >/dev/null; then
  sha256() { shasum -a 256 "$1" | cut -d' ' -f1; }
else
  die "missing 'sha256sum' or 'shasum' on PATH; install one and rerun"
fi

if [[ "$(uname -s)" == "Linux" ]]; then
  # Values from the upstream README prerequisites (hack/lib/prereqs.sh).
  read_inotify
  inst="$inotify_instances" watches="$inotify_watches"
  # Below these limits istio-cni-node crash-loops on Kind ("too many open files"), and the mesh
  # workloads never get Healthy. CI raises them (.github/workflows/e2e.yaml) before kind-up.
  if inotify_low; then
    if [[ "${KIND_UP_ALLOW_LOW_INOTIFY:-}" == "1" ]]; then
      log "warning: inotify limits are low (instances=$inst, watches=$watches); continuing (KIND_UP_ALLOW_LOW_INOTIFY=1)"
    else
      die "$(ksn KSN-001 "inotify limits are too low (instances=$inst, watches=$watches): istio-cni-node crash-loops and the install never gets Healthy. Raise them (upstream's values):
  sudo sysctl fs.inotify.max_user_instances=$INOTIFY_MIN_INSTANCES
  sudo sysctl fs.inotify.max_user_watches=$INOTIFY_MIN_WATCHES
To keep them after a restart, put the same two settings in /etc/sysctl.d/99-keelson.conf.
Set KIND_UP_ALLOW_LOW_INOTIFY=1 to create the cluster anyway.")"
    fi
  fi
fi

ws_images="${KIND_UP_WORKSPACE_IMAGES-}"
case "$ws_images" in
  0|1) ;;
  "") [[ "${CI:-}" == true ]] && ws_images=0 || ws_images=default ;;
  *) die "KIND_UP_WORKSPACE_IMAGES must be 0, 1 or unset, not '$ws_images'" ;;
esac

# Pins from the upstream test script at the pinned tag.
# The tag comes from upstream.manifestsRef in values.yaml (the same key the Makefile reads).
tag="${UPSTREAM_TAG:-$(upstream_tag "$ROOT")}"
upstream_script="$ROOT/.cache/upstream/$tag/$UPSTREAM_SCRIPT_REL"
want_kind=""
if [[ -n "$tag" && -f "$upstream_script" ]]; then
  want_kind="$(upstream_kind_version "$upstream_script")"
  if [[ -z "${KIND_NODE_IMAGE:-}" ]]; then
    KIND_NODE_IMAGE="$(upstream_node_image "$upstream_script")"
  fi
fi

# Older kind releases generate kubeadm configs that newer node images reject (kubeadm v1beta3 vs v1beta4).
# If the upstream cache is missing (for example, with a KIND_NODE_IMAGE override), there is no
# upstream KIND_VERSION to compare against, so this check is skipped.
if [[ -n "$want_kind" ]]; then
  have_kind="$(installed_kind_version)"
  [[ -n "$have_kind" ]] || die "could not parse 'kind version' output; kind $want_kind or newer is required"
  if ! version_at_least "$want_kind" "$have_kind"; then
    die "kind $have_kind is older than upstream's $want_kind; upgrade kind and rerun"
  fi
fi

k() { kubectl --context "$CONTEXT" "$@"; }
# Quick checks only: each call gives up after 5s. rollout status and apply use k(), which has no limit.
kq_timeout=5
kq() { k --request-timeout="${kq_timeout}s" "$@"; }
# A failed rollout prints and writes describe pod and recent events (#145). CI uploads this dir.
KIND_UP_DIAG="$ROOT/.cache/e2e/diagnostics/kind-up"
# shellcheck source=hack/lib/rollout_diagnostics.sh
source "$ROOT/hack/lib/rollout_diagnostics.sh"
# Pull images inside each Kind node with retries (#228).
PREPULL_PROVIDER="$provider"
# shellcheck source=hack/lib/prepull.sh
source "$ROOT/hack/lib/prepull.sh"
# Opt-in local pull-through image cache (#251). Off unless KIND_CACHE=1.
KIND_CACHE_PROVIDER="$provider"
# shellcheck source=hack/lib/kind_cache.sh
source "$ROOT/hack/lib/kind_cache.sh"
cache_on=0
if kind_cache_enabled; then cache_on=1; fi
rm -rf "$KIND_UP_DIAG" 2>/dev/null || true   # no stale files from an earlier run

if (( cache_on )); then
  log "image cache: on (KIND_CACHE=1, dev only; not for a proof run). Starting the proxies"
  kind_cache_start
fi

# 2. Cluster.
cluster_existed=0
if kind get clusters 2>/dev/null | grep -qx "$CLUSTER_NAME"; then
  cluster_existed=1
  log "Kind cluster '$CLUSTER_NAME' already exists; skipping create"
  kq get --raw /readyz >/dev/null 2>&1 \
    || die "cluster '$CLUSTER_NAME' exists but its API server is unreachable (containers stopped?). Start it, or run 'make kind-down && make kind-up'."
  # Check that the existing cluster still matches what this script would create.
  want_k8s="$(sed -nE 's/^[^:]+:(v[0-9]+\.[0-9]+\.[0-9]+).*/\1/p' <<<"${KIND_NODE_IMAGE:-}")"
  have_k8s="$({ kq version -o json 2>/dev/null || true; } | sed -nE 's/.*"gitVersion": *"(v[0-9]+\.[0-9]+\.[0-9]+)[^"]*".*/\1/p' | tail -n1)"
  if [[ -z "$want_k8s" ]]; then
    log "warning: expected node image unknown (no upstream cache); not checking the existing cluster's version"
  elif [[ "$have_k8s" != "$want_k8s" ]]; then
    log "warning: cluster runs Kubernetes ${have_k8s:-unknown}, but the node image $KIND_NODE_IMAGE is $want_k8s. Run 'make kind-down && make kind-up' to recreate it."
  fi
  # Capture first, so grep -q can't SIGPIPE kubectl under pipefail.
  # Right after a restart, /readyz can pass before the mirror pod is listed. Empty means "not known yet".
  apiserver_cmd="" tries=15 delay=2
  for (( try = 1; try <= tries; try++ )); do
    apiserver_cmd="$(kq -n kube-system get pod -l component=kube-apiserver -o jsonpath='{.items[*].spec.containers[*].command}' 2>/dev/null || true)"
    if [[ -n "$apiserver_cmd" ]]; then break; fi
    if (( try == 1 )); then log "Waiting up to $(( tries * (kq_timeout + delay) ))s for the kube-apiserver pod in '$CLUSTER_NAME' to be listed"; fi
    if (( try < tries )); then sleep "$delay"; fi
  done
  [[ -n "$apiserver_cmd" ]] \
    || die "could not read the kube-apiserver pod in cluster '$CLUSTER_NAME' after up to $(( tries * (kq_timeout + delay) ))s (control plane still starting?). Wait and rerun, or run 'make kind-down && make kind-up'."
  # Match the whole quoted argument: kubeadm's default issuer, ...default.svc.cluster.local, shares the prefix.
  if [[ "$apiserver_cmd" != *'"--service-account-issuer=https://kubernetes.default.svc"'* ]]; then
    die "existing cluster '$CLUSTER_NAME' lacks the service-account-issuer patch (not created by this script?). Run 'make kind-down && make kind-up'."
  fi
  # One engine per cluster (#384): a test of one engine proves nothing when the other also runs.
  other="$(kq get "$other_crd" --ignore-not-found -o name)" || die "could not check which GitOps engine cluster '$CLUSTER_NAME' has"
  [[ -z "$other" ]] || die "cluster '$CLUSTER_NAME' already has another GitOps engine ($other), and KEELSON_ENGINE is $engine. Run 'make kind-down' first."
else
  # 3. Node image, read from the pinned upstream test script.
  if [[ -z "${KIND_NODE_IMAGE:-}" ]]; then
    [[ -n "$tag" ]] || die "could not read upstream.manifestsRef from charts/keelson/values.yaml"
    [[ -f "$upstream_script" ]] || die "$upstream_script not found. Run 'make upstream-cache', or set KIND_NODE_IMAGE=kindest/node:<tag>@sha256:<digest>"
    die "no pinned KIND_NODE_IMAGE line found in $upstream_script; upstream may have changed the file. Set KIND_NODE_IMAGE=kindest/node:<tag>@sha256:<digest>"
  fi
  [[ "$KIND_NODE_IMAGE" == *@sha256:* ]] || die "KIND_NODE_IMAGE must be pinned by digest (tag@sha256:digest), got '$KIND_NODE_IMAGE'"
  log "Creating Kind cluster '$CLUSTER_NAME' with $KIND_NODE_IMAGE"
  kind create cluster --name "$CLUSTER_NAME" --wait 120s --config - <<EOF
apiVersion: kind.x-k8s.io/v1alpha4
kind: Cluster
# Projected service account tokens, needed by the m2m-dex-and-kind oauth2-proxy overlay.
kubeadmConfigPatches:
  - |
    apiVersion: kubeadm.k8s.io/v1beta4
    kind: ClusterConfiguration
    metadata:
      name: config
    apiServer:
      extraArgs:
        - name: service-account-issuer
          value: https://kubernetes.default.svc
        - name: service-account-signing-key-file
          value: /etc/kubernetes/pki/sa.key
nodes:
- role: control-plane
  image: ${KIND_NODE_IMAGE}
- role: worker
  image: ${KIND_NODE_IMAGE}
- role: worker
  image: ${KIND_NODE_IMAGE}
EOF
fi

# 3b. Image cache (#251). With the cache off, remove what an earlier KIND_CACHE=1 run left behind.
if (( cache_on )); then
  kind_cache_configure "$CLUSTER_NAME"
  log "$(kind_cache_summary)"
elif (( cluster_existed )); then
  cleared="$(kind_cache_clear "$CLUSTER_NAME")"
  if [[ -n "$cleared" ]]; then
    log "warning: image cache: removed the cache config of an earlier KIND_CACHE=1 run:"
    sed 's/^/    /' <<<"$cleared"
    log "warning: images already in the nodes came through the cache. For a proof run, use 'make kind-down && make kind-up'."
  fi
fi

# 4. The GitOps engine (ArgoCD, or Flux #384), pinned. Server-side apply because the CRDs exceed the client-side annotation limit.
log "Installing $engine_title"
k create namespace "$engine_ns" --dry-run=client -o yaml | k apply -f - >/dev/null
# One temp dir for every verified download, so one EXIT trap removes all of them.
tmp_dir="$(mktemp -d)"
trap 'rm -rf "$tmp_dir"' EXIT
engine_tmp="$tmp_dir/$engine-install.yaml"
curl -fsSL --retry 5 --retry-all-errors --retry-delay 5 --connect-timeout 20 --max-time 300 "$engine_url" -o "$engine_tmp" \
  || die "$(ksn KSN-003 "could not download $engine_title install.yaml from $engine_url (curl error above). Check the network and rerun.")"
got="$(sha256 "$engine_tmp")"
[[ "$got" == "$engine_sha256" ]] \
  || die "$engine_title install.yaml sha256 is $got, expected $engine_sha256. The tag or release asset may have changed, or its sha256 pin wasn't bumped with its version pin."
# public.ecr.aws rate-limits anonymous pulls (429), so pull with retries in each node first (#228).
prepull_images "$engine_tmp" "$CLUSTER_NAME" \
  || die "$(ksn KSN-002 "could not pull $PREPULL_FAILED_IMAGE after $PREPULL_TRIES tries on node $PREPULL_FAILED_NODE (often a registry rate limit, such as HTTP 429 from public.ecr.aws; the pull error is above). Wait a few minutes and rerun 'make kind-up'; it is safe to rerun.")"
prefer_local_images "$engine_tmp"
k apply --server-side --force-conflicts -n "$engine_ns" -f "$engine_tmp" >/dev/null
# Keelson needs three of Flux's controllers; for ArgoCD, wait for all of it.
if [[ "$engine" == flux ]]; then
  workloads="deployment/source-controller deployment/kustomize-controller deployment/helm-controller"
else
  workloads="$(k -n argocd get deployment,statefulset -o name)"
fi
for r in $workloads; do
  # Keep the rollout's exit code, as rollout_or_diagnose does (hack/test_kind_up_diagnostics.sh).
  rollout_or_diagnose "$engine_ns" "$r" 600s || {
    rc=$?
    printf 'error: %s\n' "$(ksn KSN-002 "$r in namespace $engine_ns did not become ready in 600s. The diagnostics are printed above.")" >&2
    exit "$rc"
  }
done

# 4b. metrics-server, pinned (dev/CI only, ADR 0003). The istio HPAs need it; without it the
# istio Application shows Degraded. Real clusters (AKS) already have one.
ms_get() { k -n kube-system get deployment metrics-server -o jsonpath="$1" 2>/dev/null || true; }
# On a rerun with the pinned version already patched, skip the apply: it would drop the patched
# flag and restart metrics-server twice.
if [[ "$(ms_get '{.spec.template.spec.containers[0].image}')" == *":${METRICS_SERVER_VERSION}" \
      && "$(ms_get '{.spec.template.spec.containers[0].args}')" == *'--kubelet-insecure-tls'* ]]; then
  log "metrics-server $METRICS_SERVER_VERSION already installed; skipping apply"
else
  log "Installing metrics-server $METRICS_SERVER_VERSION"
  ms_tmp="$tmp_dir/metrics-server.yaml"
  curl -fsSL --retry 5 --retry-all-errors --retry-delay 5 --connect-timeout 20 --max-time 300 "https://github.com/kubernetes-sigs/metrics-server/releases/download/${METRICS_SERVER_VERSION}/components.yaml" -o "$ms_tmp" \
    || die "$(ksn KSN-003 "could not download metrics-server $METRICS_SERVER_VERSION components.yaml from github.com (curl error above). Check the network and rerun.")"
  got="$(sha256 "$ms_tmp")"
  [[ "$got" == "$METRICS_SERVER_SHA256" ]] \
    || die "metrics-server $METRICS_SERVER_VERSION components.yaml sha256 is $got, expected $METRICS_SERVER_SHA256. The release asset may have changed, or METRICS_SERVER_SHA256 wasn't bumped with METRICS_SERVER_VERSION."
  k apply --server-side --force-conflicts -f "$ms_tmp" >/dev/null
fi
# purpose: Kind kubelets serve self-signed certs, so metrics-server must skip kubelet TLS verification.
# upstream: none
# remove-when: kind-up gives kubelets CA-signed serving certs (serverTLSBootstrap plus CSR approval).
if [[ "$(ms_get '{.spec.template.spec.containers[0].args}')" != *'--kubelet-insecure-tls'* ]]; then
  k -n kube-system patch deployment metrics-server --type=json \
    -p '[{"op":"add","path":"/spec/template/spec/containers/0/args/-","value":"--kubelet-insecure-tls"}]' >/dev/null
fi
rollout_or_diagnose kube-system deployment/metrics-server 300s || {
  rc=$?
  printf 'error: %s\n' "$(ksn KSN-002 "deployment/metrics-server in namespace kube-system did not become ready in 300s. The diagnostics are printed above.")" >&2
  exit "$rc"
}
k wait --for=condition=Available apiservice/v1beta1.metrics.k8s.io --timeout=300s

# 4c. The notebook image of upstream's test Workspace (about 1.2 GiB), on the worker nodes only (#276),
# so tests/e2e/workspaces.sh does not wait minutes for the pull. A failed pull only warns: the kubelet
# pulls the image when the Workspace starts. Not yet verified end to end.
if [[ "$ws_images" == 0 ]]; then
  log "Not pre-pulling the Workspace test images (KIND_UP_WORKSPACE_IMAGES=0, or CI=true and unset)"
else
  log "Pre-pulling the Workspace test images (set KIND_UP_WORKSPACE_IMAGES=0 to skip)"
  [[ ! -x "$ROOT/.cache/e2e/venv/bin/python" ]] || PREPULL_PYTHON="$ROOT/.cache/e2e/venv/bin/python"   # as upgrade.sh
  rc=0; prepull_workspace_images "$ROOT" "$ROOT/.cache/upstream/$tag" "$CLUSTER_NAME" || rc=$?
  (( rc != 2 )) || [[ "$ws_images" != 1 ]] \
    || die "could not list the Workspace test images (message above), and KIND_UP_WORKSPACE_IMAGES=1. Run 'make upstream-cache' and install PyYAML, or set KIND_UP_WORKSPACE_IMAGES=0."
  (( rc == 0 )) || log "warning: the Workspace test images are not pre-pulled; tests/e2e/workspaces.sh waits while the kubelet pulls them"
fi

# 5. ArgoCD health customisations from #2, if present.
health="$ROOT/hack/argocd/argocd-cm-health.yaml"
if [[ "$engine" != argocd ]]; then
  log "Skipping the ArgoCD health customisations (KEELSON_ENGINE=$engine)"
elif [[ -f "$health" ]]; then
  log "Applying $health"
  # Own field manager, so re-applying ArgoCD install.yaml (default manager) doesn't remove these keys.
  k apply --server-side --force-conflicts --field-manager=keelson-kind-up-health -n argocd -f "$health"
else
  log "No hack/argocd/argocd-cm-health.yaml found; skipping health customisations"
fi

# 6. Next steps. Keep these hints in step with docs/quickstart-kind.md ("What make demo does" > "Install Keelson").
if [[ "$engine" == flux ]]; then
  cat <<EOF

Kind cluster '$CLUSTER_NAME' is ready with $engine_title and metrics-server $METRICS_SERVER_VERSION, without ArgoCD.
  kubectl context:  $CONTEXT
  e2e smoke tests:  E2E_ENGINE=flux make e2e MODULES=core   (installs your local folder with gitops.engine=flux)
  'make demo' needs ArgoCD.
  delete cluster:   make kind-down
EOF
else
  cat <<EOF

Kind cluster '$CLUSTER_NAME' is ready with $engine_title and metrics-server $METRICS_SERVER_VERSION.
  kubectl context:  $CONTEXT
  install Keelson:  make demo, or docs/quickstart-kind.md "What make demo does" > "Install Keelson"
  e2e smoke tests:  make e2e MODULES=core   (installs your local folder with plain Helm)
  delete cluster:   make kind-down
EOF
fi
if (( cache_on && KIND_CACHE_NODES > 0 )); then
  echo "  image cache:      on (KIND_CACHE=1). Not a proof run. Delete it with 'make kind-cache-down'."
elif (( cache_on )); then
  echo "  warning: image cache: not in use (0 nodes configured); every image came from upstream. 'make kind-cache-down' deletes the proxies."
fi
