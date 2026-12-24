# shellcheck shell=bash
# SPIKE (#369): sourced by the script flux-up.sh generates, in place of kind-up.sh section 4.
FLUX_VERSION="v2.10.2"
FLUX_INSTALL_SHA256="428a968ef6b2bcb3c2b9b99ec03add8cf2384374c2df3fedb2e8c32e3c8fc374"      # release asset install.yaml
FLUX_CLI_SHA256="bb8d4e122bbd22224ecbbd519e0ef65d74e2468410f4293ad56926d1db769544"          # flux_2.10.2_linux_amd64.tar.gz
FLUX_SCHEMAS_SHA256="7bebdc9ede9e64ab06b36e87ea3b9cae7f4f7841680e8c5853db9845b127dccb"      # crd-schemas.tar.gz
tmp_dir="$(mktemp -d)"
trap 'rm -rf "$tmp_dir"' EXIT
fx_get() {   # fx_get <asset> <sha256> <file>
  curl -fsSL --retry 5 --retry-all-errors --retry-delay 5 --connect-timeout 20 --max-time 300 \
    "https://github.com/fluxcd/flux2/releases/download/$FLUX_VERSION/$1" -o "$3" || die "could not download $1"
  [[ "$(sha256 "$3")" == "$2" ]] || die "$1 sha256 is $(sha256 "$3"), expected $2"
}
fx_get install.yaml "$FLUX_INSTALL_SHA256" "$tmp_dir/flux-install.yaml"
fx_get "flux_${FLUX_VERSION#v}_linux_amd64.tar.gz" "$FLUX_CLI_SHA256" "$tmp_dir/flux.tgz"
fx_get crd-schemas.tar.gz "$FLUX_SCHEMAS_SHA256" "$tmp_dir/schemas.tgz"
mkdir -p "$ROOT/.cache/flux/bin" "$ROOT/.cache/flux/schemas"
tar xzf "$tmp_dir/flux.tgz" -C "$ROOT/.cache/flux/bin" flux
tar xzf "$tmp_dir/schemas.tgz" -C "$ROOT/.cache/flux/schemas"
# The one controller flag the spike may change. Empty = the release default (30s).
if [[ -n "${FLUX_REQUEUE_DEPENDENCY:-}" ]]; then
  log "kustomize-controller --requeue-dependency=$FLUX_REQUEUE_DEPENDENCY"
  python3 - "$tmp_dir/flux-install.yaml" "$FLUX_REQUEUE_DEPENDENCY" <<'PY'
import sys, yaml
docs = [d for d in yaml.safe_load_all(open(sys.argv[1])) if d]
hit = [d for d in docs if d["kind"] == "Deployment" and d["metadata"]["name"] == "kustomize-controller"]
hit[0]["spec"]["template"]["spec"]["containers"][0]["args"].append("--requeue-dependency=" + sys.argv[2])
yaml.safe_dump_all(docs, open(sys.argv[1], "w"), sort_keys=False)
PY
fi
log "Installing Flux $FLUX_VERSION"
PREPULL_LABEL="Flux images" prepull_images "$tmp_dir/flux-install.yaml" "$CLUSTER_NAME" || die "could not pull $PREPULL_FAILED_IMAGE"
k apply --server-side -f "$tmp_dir/flux-install.yaml" >/dev/null
for r in $(k -n flux-system get deployment -o name); do
  rollout_or_diagnose flux-system "$r" 600s || die "$r did not become ready in 600s"
done

