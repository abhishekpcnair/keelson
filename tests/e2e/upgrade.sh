#!/usr/bin/env bash
# E2E upgrade test (#191): install the last release, upgrade to the commit under test with the same
# values file, and fail when something that holds data went away. Not yet verified end to end.
#
# Usage: tests/e2e/upgrade.sh [profiles|core|mlflow]   (default profiles)
#
#  1. The "from" tag: E2E_UPGRADE_FROM, or the newest final vX.Y.Z tag not above Chart.yaml's version.
#  2. A worktree of that tag in .cache/e2e/upgrade/<tag>, with the upstream cache it pins (removed on exit).
#     On a Kind cluster, pre-pull the image of the tag's test Workspace into the worker nodes (#276).
#  3. The tag's own tests/e2e/run.sh installs it and runs its smoke tests.
#  3b. seed.json (#236): a pipeline run and upstream's test Workspace with its PVC, made on the old release
#     from the tag's upstream cache. With mlflow (#373): an MLflow experiment and run with a param, a
#     metric and an artifact in each MLflow profile, made through the tag's own MLflow servers.
#  4. before.json: CRDs, PVCs, Profiles, the Keelson Applications, and the Workspaces and KFP runs.
#  5. This commit's run.sh installs over it, with the tag's golden values file. Its hooks wait until
#     ArgoCD works on the new chart (settle), skip the wave-order check, then write after.json and
#     compare it with before.json (compare), before the new smoke tests. Each object in seed.json must be
#     in both, with the same UID, PVC volume, Workspace home volume and run state. With mlflow, the
#     compare also reads each seeded MLflow run back through the new servers (tests/e2e/lib/mlflow_upgrade.py).
# Under E2E_ENGINE=flux (#448) step 3 installs the published chart of the tag from its registry and runs
# no old smoke tests, the compare also covers the workloads, Namespaces and Flux objects, and a step 6
# goes the way back to the tag and compares again (back.json).
# Environment:
#   E2E_UPGRADE_FROM    tag to upgrade from (a prerelease is used only when named here)
#   E2E_UPGRADE_FROM_REF  Flux only: the old side runs this upstream tag (upstream.manifestsRef), so the
#                       upgrade also replaces the upstream source. Its two installs skip the values schema.
#   E2E_INSTALL         helm (default) or root-app; the same for both installs
#   E2E_TIMEOUT         as in run.sh, for each of the two waits (Flux: three, in whole minutes)
#   E2E_SETTLE_TIMEOUT  how long the settle step waits (default 20m; Flux: 5m, and it settles three times)
# Output in .cache/e2e/upgrade/: seed.json, before.json, after.json, and old-diagnostics/ when the old
# run failed.
set -euo pipefail
# shellcheck source=tests/e2e/lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

MODULE="${1:-profiles}"
case "$MODULE" in
  profiles) scenario=profiles ;;
  core) scenario=kind-core ;;
  mlflow) scenario=mlflow-profiles ;;   # #373: the scenario of MODULES=mlflow in run.sh
  *) fail "upgrade.sh supports profiles, core and mlflow, not '$MODULE'" ;;
esac
export E2E_INSTALL="${E2E_INSTALL:-helm}"
case "$E2E_INSTALL" in helm|root-app) ;; *) fail "unknown E2E_INSTALL '$E2E_INSTALL' (use helm or root-app)" ;; esac
FROM_REF="${E2E_UPGRADE_FROM_REF:-}"
[[ -z "$FROM_REF" || "$E2E_ENGINE" == flux ]] || fail "E2E_UPGRADE_FROM_REF is only for E2E_ENGINE=flux"
[[ "$E2E_ENGINE" != flux || "$MODULE" == profiles ]] || fail "the upgrade test is ported to engine flux only for profiles, not '$MODULE'"
UP="$E2E_CACHE/upgrade"
HOOKS="$E2E_ROOT/tests/e2e/lib/upgrade_hooks.sh"
mkdir -p "$UP"
# Files of an earlier local run would look current.
rm -rf "$UP"/*.json "$UP/old-diagnostics" "$UP/snapshot.tmp" "$UP/seed.tmp"
git -C "$E2E_ROOT" worktree prune

# 1. The "from" tag.
chart_version="$(py -c "import yaml,sys;print(yaml.safe_load(open(sys.argv[1]))['version'])" "$E2E_ROOT/charts/keelson/Chart.yaml")"
FROM="${E2E_UPGRADE_FROM:-}"
if [[ -z "$FROM" ]]; then
  FROM="$(git -C "$E2E_ROOT" tag --list | py "$E2E_ROOT/hack/upgrade_check.py" from-tag --chart-version "$chart_version")" \
    || fail "no earlier release tag; set E2E_UPGRADE_FROM"
fi
git -C "$E2E_ROOT" rev-parse -q --verify "refs/tags/$FROM^{commit}" >/dev/null \
  || fail "tag '$FROM' not found; run 'git fetch --tags' or set E2E_UPGRADE_FROM"
from_version="${FROM#v}"
if [[ "$from_version" == "$chart_version" ]]; then
  log "WARN: $FROM has the same version as Chart.yaml; the test checks only the commits after that tag"
fi
log "Upgrade test: $FROM to $(git -C "$E2E_ROOT" rev-parse --short HEAD) (chart $chart_version), $MODULE, $E2E_INSTALL"

# 2. Worktree of the tag. On exit, keep the old run's diagnostics, then remove the worktree.
WT="$UP/$FROM"
cleanup() {
  if [[ -d "$WT/.cache/e2e/diagnostics" ]]; then
    rm -rf "$UP/old-diagnostics" && cp -r "$WT/.cache/e2e/diagnostics" "$UP/old-diagnostics"
  fi
  git -C "$E2E_ROOT" worktree remove --force "$WT" 2>/dev/null || true
}
on_exit cleanup
if [[ -e "$WT" ]]; then
  git -C "$E2E_ROOT" worktree remove --force "$WT" 2>/dev/null || { rm -rf "$WT"; git -C "$E2E_ROOT" worktree prune; }
fi
git -C "$E2E_ROOT" worktree add -q --detach "$WT" "$FROM" || fail "could not check out $FROM in $WT"
# The old release installs with its own run.sh, so it must know MODULES=$MODULE (#373).
grep -Eq "^  $MODULE\)" "$WT/tests/e2e/run.sh" \
  || fail "$FROM has no MODULES=$MODULE in tests/e2e/run.sh, so it can't install the '$MODULE' scenario; set E2E_UPGRADE_FROM to a later tag"
# The old smoke tests read .cache/upstream/<manifestsRef> next to their own run.sh.
ref="$(py -c "import yaml,sys;print(yaml.safe_load(open(sys.argv[1]))['upstream']['manifestsRef'])" "$WT/charts/keelson/values.yaml")"
ref="${FROM_REF:-$ref}"   # the old side runs this upstream tag; the seed step reads its cache
make -s -C "$E2E_ROOT" upstream-cache TAG="$ref" >/dev/null || fail "could not fetch upstream $ref"
mkdir -p "$WT/.cache"
ln -sfn "$E2E_ROOT/.cache/upstream" "$WT/.cache/upstream"
# Check the old values file now, not after the old install.
values="$WT/tests/golden/$scenario/values.yaml"
[[ -f "$values" ]] || fail "$FROM has no tests/golden/$scenario/values.yaml"
ARGOCD_NS="$(py -c 'import sys,yaml;print(((yaml.safe_load(open(sys.argv[1])) or {}).get("argocd") or {}).get("namespace") or "argocd")' "$values")" \
  || fail "could not read argocd.namespace from $values"
log "Checked out $FROM in ${WT#"$E2E_ROOT"/} (upstream $ref)"

kubectl cluster-info >/dev/null 2>&1 || fail "no reachable cluster in the current kube context; run 'make kind-up' (#3)"

# 2b. The old release's workspaces.sh allows only 180s of Error, so pre-pull its test Workspace image
# (#276) with this commit's prepull.sh. Kind only; in a subshell, so a problem only warns.
ctx="$(kubectl config current-context 2>/dev/null || true)"
if [[ "$ctx" == kind-* ]]; then
  ( die() { printf 'error: %s\n' "$*" >&2; exit 1; }
    PREPULL_PROVIDER="${KIND_EXPERIMENTAL_PROVIDER:-docker}"; [[ ! -x "$E2E_VENV/bin/python" ]] || PREPULL_PYTHON="$E2E_VENV/bin/python"
    # shellcheck source=hack/lib/prepull.sh
    source "$E2E_ROOT/hack/lib/prepull.sh"
    prepull_workspace_images "$WT" "$E2E_ROOT/.cache/upstream/$ref" "${ctx#kind-}"
  ) || log "WARN: the Workspace test image of $FROM is not pre-pulled (message above); going on"
else
  log "Context '${ctx:-<none>}' is not a Kind cluster; not pre-pulling the Workspace test image"
fi

# flux_release <what> <chart version> <chart url> <upstream tag> <helm args...>: install or upgrade to a
# published chart, prove that the cluster runs it (the Helm release has that chart version, and
# engine_converged), and wait for that up to E2E_TIMEOUT.
flux_release() {
  local what="$1" ver="$2" url="$3" tag="$4" start=$SECONDS limit="${E2E_TIMEOUT:-30m}" pending
  shift 4
  log "$what: helm upgrade --install keelson $url --version $ver $*"
  helm upgrade --install keelson "$url" --version "$ver" -n "$E2E_ENGINE_NS" "$@" >/dev/null || fail "$what: helm failed"
  helm list -n "$E2E_ENGINE_NS" --filter '^keelson$' -o json | grep -q "\"chart\":\"keelson-$ver\"" \
    || fail "$what: the Helm release keelson does not have chart version $ver"
  engine_settle "$ver" "$url" "$tag"
  until pending="$(engine_converged "$ver" "$url" "$tag")"; do
    if (( SECONDS - start >= ${limit%m} * 60 )); then
      mkdir -p "$UP/old-diagnostics" && engine_diagnostics "$UP/old-diagnostics" >&2 || true
      fail "$what: not Ready on chart $ver and upstream $tag after $limit: $pending"
    fi
    log "[$(( SECONDS - start ))s] $what: $pending"
    sleep 30
  done
  log "$what: every Flux object is Ready on chart $ver ($url) and upstream $tag after $(( SECONDS - start ))s"
  engine_status
}

# 3. The old release. ArgoCD: with its own harness and smoke tests. Flux: the published chart, from the
# registry path in the tag's values.yaml, with the tag's values file. E2E_UPGRADE_FROM_REF also sets the
# old upstream tag; the values schema allows only final tags, so only these old installs skip it.
if [[ "$E2E_ENGINE" == flux ]]; then
  [[ -f "$WT/charts/keelson/templates/flux.yaml" ]] || fail "$FROM has no Flux engine; set E2E_UPGRADE_FROM to v0.6.0 or later"
  [[ "${E2E_TIMEOUT:-30m}" =~ ^[0-9]+m$ ]] || fail "E2E_TIMEOUT '$E2E_TIMEOUT' is not minutes, like 30m"
  E2E_ENGINE_NS="$(engine_namespace "$WT/charts/keelson/values.yaml" "$values")"
  export E2E_ENGINE_NS
  engine_preflight
  old_url="oci://$(py -c 'import sys, yaml
s = yaml.safe_load(open(sys.argv[1]))["keelson"]["selfSource"]; print(s["repoURL"] + "/" + s["chart"])' "$WT/charts/keelson/values.yaml")" \
    || fail "could not read keelson.selfSource from the values.yaml of $FROM"
  old_args=(-f "$values" --set gitops.engine=flux)
  [[ -z "$FROM_REF" ]] || old_args+=(--set "upstream.manifestsRef=$FROM_REF" --skip-schema-validation)
  flux_release "old release $FROM" "$from_version" "$old_url" "$ref" "${old_args[@]}"
else
log "Installing $FROM with its own tests/e2e/run.sh"
env -u E2E_SCENARIO -u E2E_SKIP_WAVE_ORDER -u E2E_BEFORE_WAIT -u E2E_BEFORE_SMOKE -u KEEP \
  bash "$WT/tests/e2e/run.sh" "$MODULE" \
  || fail "the $FROM install or its smoke tests failed (diagnostics: .cache/e2e/upgrade/old-diagnostics)"
fi

export ARGOCD_NS E2E_UPGRADE_DIR="$UP" E2E_UPGRADE_FROM="$FROM" E2E_UPGRADE_MODULE="$MODULE"
# 3b. Data made on the old release that the upgrade must keep (#236), from the tag's upstream cache.
E2E_SEED_UPSTREAM="$E2E_ROOT/.cache/upstream/$ref" "$HOOKS" seed
log "Wrote .cache/e2e/upgrade/seed.json"

# 4. Snapshot before the upgrade.
"$HOOKS" snapshot "$UP/before.json"
log "Wrote .cache/e2e/upgrade/before.json"

# SCRATCH (#448, never merge): rehearsal of "a field that cannot change" on workspaces-backend.
KS=kustomizations.kustomize.toolkit.fluxcd.io
k() { kubectl -n "$E2E_ENGINE_NS" "$@"; }
plant() {
  log "R: suspend workspaces, replace Deployment workspaces-backend with another spec.selector, resume"
  k patch "$KS" workspaces --type merge -p '{"spec":{"suspend":true}}'
  kubectl -n kubeflow-workspaces get deployment workspaces-backend -o json | py -c 'import json, sys
d = json.load(sys.stdin)
d.pop("status", None)
d["metadata"] = {k: v for k, v in d["metadata"].items() if k in ("name", "namespace", "labels")}
sel = d["spec"]["selector"]["matchLabels"]
key = sorted(sel)[0]
print("R: selector before:", json.dumps(sel), file=sys.stderr)
sel[key] += "-planted"
d["spec"]["template"]["metadata"]["labels"][key] = sel[key]
print("R: selector planted:", json.dumps(sel), file=sys.stderr)
print(json.dumps(d))' >"$UP/planted.json"
  kubectl -n kubeflow-workspaces delete deployment workspaces-backend --wait=true
  kubectl create -f "$UP/planted.json"
  kubectl -n kubeflow-workspaces get deployment workspaces-backend -o jsonpath='R: planted Deployment uid={.metadata.uid} selector={.spec.selector}{"\n"}'
  k patch "$KS" workspaces --type merge -p '{"spec":{"suspend":null}}'
}
record() {
  log "R RECORD: $1"
  engine_status 2>&1 | sed 's/^/R STATUS /' || true
  k get "$KS" -o json | py -c 'import json, sys
for o in json.load(sys.stdin)["items"]:
    c = {c["type"]: c for c in (o.get("status") or {}).get("conditions") or []}
    if c.get("Ready", {}).get("status") != "True":
        print("R COND", o["metadata"]["name"], json.dumps(list(c.values())))' || true
  k get events --field-selector type=Warning --sort-by=.lastTimestamp 2>&1 | tail -n 6 | cut -c1-1500 | sed 's/^/R EVENT /' || true
  kubectl get workspaces.kubeflow.org,pvc -n kubeflow-user-example-com -o custom-columns=KIND:.kind,NAME:.metadata.name,UID:.metadata.uid 2>&1 | sed 's/^/R DATA /' || true
  kubectl -n kubeflow-workspaces get deployment workspaces-backend -o jsonpath='R BACKEND uid={.metadata.uid} selector={.spec.selector} image={.spec.template.spec.containers[0].image} ready={.status.readyReplicas}{"\n"}' 2>&1 || true
}
record "before the plant"
plant
E2E_TIMEOUT=8m E2E_SCENARIO="$values" E2E_SKIP_WAVE_ORDER=1 E2E_BEFORE_WAIT="$HOOKS settle" E2E_BEFORE_SMOKE="$HOOKS compare" \
  bash "$E2E_ROOT/tests/e2e/run.sh" "$MODULE" || log "R: the upgrade did not become Ready (expected)"
record "1. stuck upgrade"
export E2E_REG_REPO=registry.e2e-registry.svc:5000/charts
E2E_CHART_VERSION="$(k get ocirepositories.source.toolkit.fluxcd.io -l app.kubernetes.io/part-of=keelson -o jsonpath='{.items[0].spec.ref.tag}')"
export E2E_CHART_VERSION
log "R: chart under test is $E2E_CHART_VERSION. Deleting the named Deployment, as docs/operations/failed-upgrade.md says"
kubectl -n kubeflow-workspaces delete deployment workspaces-backend --wait=true
start=$SECONDS
until pending="$(engine_converged)"; do
  (( SECONDS - start < 600 )) || { log "R: NOT Ready 600s after the delete: $pending"; break; }
  log "R: [$(( SECONDS - start ))s after the delete] $pending"; sleep 20
done
record "2. after the delete ($(( SECONDS - start ))s)"
"$HOOKS" compare || log "R: the compare reports failures (expected: only Deployment workspaces-backend, which was replaced by hand)"
log "R: part 3, optional: plant again on the chart under test, then helm upgrade back while stuck"
plant
sleep 120
record "3a. stuck again on the chart under test"
helm upgrade keelson "$old_url" --version "$from_version" -n "$E2E_ENGINE_NS" "${old_args[@]}" >/dev/null || log "R: helm upgrade back failed"
for i in 1 2 3 4 5 6 7 8; do sleep 45; log "R: [$(( i * 45 ))s after helm upgrade back] $(engine_converged "$from_version" "$old_url" "$ref" || true)"; done
record "3b. after helm upgrade back while stuck"
log "R: rehearsal done"
exit 0
