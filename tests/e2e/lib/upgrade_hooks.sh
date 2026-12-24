#!/usr/bin/env bash
# Steps of tests/e2e/upgrade.sh (#191). run.sh runs the first two as hooks. Not yet verified end to end.
#   settle           E2E_BEFORE_WAIT: before the Synced and Healthy wait, wait until ArgoCD works on
#                    the new chart, so the wait can't pass on the old release's status
#   compare          E2E_BEFORE_SMOKE: write after.json and compare it with before.json; each object
#                    seed.json names must be in before.json (--require). With MODULES=mlflow
#                    (E2E_UPGRADE_MODULE, #373), read each seeded MLflow run back through the new server, which
#                    must run the chart version of charts/keelson/modules/mlflow.yaml (lib/mlflow_upgrade.py read)
#   snapshot <file>  CRDs, PVCs, Profiles and the Keelson Applications, as compact JSON; with seed.json,
#                    also the Workspaces and the KFP runs of the namespaces it names
#   seed             on the old release (#236): a pipeline run with upstream's pipeline_v2_test.py and
#                    upstream's test Workspace with its PVC, from E2E_SEED_UPSTREAM; with
#                    E2E_UPGRADE_MODULE=mlflow, also an MLflow run in each MLflow profile (#373);
#                    writes seed.json
# Environment: ARGOCD_NS, E2E_CHART_VERSION, E2E_REG_REPO (from run.sh), E2E_INSTALL,
# E2E_UPGRADE_DIR, E2E_UPGRADE_FROM, E2E_UPGRADE_MODULE, E2E_SEED_UPSTREAM (the old tag's upstream cache; from upgrade.sh),
# E2E_SETTLE_TIMEOUT (default 20m, whole minutes, one budget for all of settle).
set -euo pipefail
# shellcheck source=tests/e2e/lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/../lib.sh"
ns="${ARGOCD_NS:-argocd}"
kd() { kubectl --request-timeout=20s "$@"; }
apps() { kd -n "$ns" get applications.argoproj.io -l app.kubernetes.io/part-of=keelson "$@"; }
seed_file="${E2E_UPGRADE_DIR:-}/seed.json"
PROFILE=kubeflow-user-example-com   # the namespace of upstream's test Workspace and pipelines.sh's run

# seed_list [prefix]: the "kind/namespace/name" entries of seed.json that start with prefix.
seed_list() {
  [[ -f "$seed_file" ]] || return 0
  py -c 'import json, sys
print("\n".join(r for r in json.load(open(sys.argv[1]))["require"] if r.startswith(sys.argv[2])))' "$seed_file" "${1:-}"
}
# read_runs <namespace> <file>: the KFP runs list of <namespace>, through the gateway with a
# default-editor token. The API can still answer 503 right after Healthy: retry for up to 300s.
read_runs() {
  local code token deadline=$((SECONDS + 300))
  token="$(kd -n "$1" create token default-editor)" || fail "no default-editor token in $1"
  while :; do
    code="$(curl -s -o "$2" --max-time 15 ${GATEWAY_CURL[@]+"${GATEWAY_CURL[@]}"} -w '%{http_code}' \
      -H "Authorization: Bearer $token" "$GATEWAY_BASE/pipeline/apis/v2beta1/runs?namespace=$1&page_size=100")" || true
    [[ "$code" != 200 ]] || return 0
    (( SECONDS < deadline )) || fail "GET the KFP runs of $1 at $GATEWAY_BASE -> ${code:-no answer} after 300s"
    sleep 10
  done
}

# read_retry <file> <what> <command...>: up to 3 tries, 5s apart, so a short API server failure
# does not end the test or record a wrong snapshot.
read_retry() {
  local file="$1" what="$2" try
  shift 2
  for try in 1 2 3; do
    "$@" >"$file" && return 0
    (( try < 3 )) && sleep 5
  done
  fail "could not read $what"
}
snapshot() {
  local d="$E2E_UPGRADE_DIR/snapshot.tmp"
  rm -rf "$d" && mkdir -p "$d"
  read_retry "$d/1.json" "the CRDs and PVCs" kd get crd,pvc -A -o json
  # No Profile CRD (core): no Profiles. Any other read error fails, so it can't hide a lost Profile.
  if kd get crd profiles.kubeflow.org >/dev/null 2>&1; then
    read_retry "$d/2.json" "the Profiles" kd get profiles.kubeflow.org -o json
  else
    echo '{"items":[]}' >"$d/2.json"
  fi
  read_retry "$d/3.json" "the Keelson Applications" apps -o json
  local run_ns; local -a runs=()
  if [[ -n "$(seed_list Workspace/)" ]]; then
    read_retry "$d/4.json" "the Workspaces" kd get workspaces.kubeflow.org -A -o json
  fi
  for run_ns in $(seed_list PipelineRun/ | cut -d/ -f2 | sort -u); do
    (( ${#runs[@]} )) || port_forward_gateway
    read_runs "$run_ns" "$d/runs-$run_ns.kfp"
    runs+=(--runs "$run_ns=$d/runs-$run_ns.kfp")
  done
  py "$E2E_ROOT/hack/upgrade_check.py" snapshot "$d"/*.json ${runs[@]+"${runs[@]}"} >"$1"
  rm -rf "$d"
}

# wait_until <what> <command...>: rerun the command every 10s until it prints nothing, or fail
# at settle_deadline. All steps of settle share that one deadline.
wait_until() {
  local what="$1" out
  shift
  while out="$("$@" 2>&1)"; [[ -n "$out" ]]; do
    (( SECONDS < settle_deadline )) || fail "settle: no $what after $E2E_SETTLE_TIMEOUT; still: $out"
    sleep 10
  done
  log "settle: $what"
}
root_pending() {   # the root Application synced the new chart, and the sync succeeded
  local got
  got="$(kd -n "$ns" get applications.argoproj.io keelson-root \
    -o jsonpath='{.status.sync.revision}/{.status.operationState.phase}/{.status.operationState.syncResult.revision}')"
  [[ "$got" == "$E2E_CHART_VERSION/Succeeded/$E2E_CHART_VERSION" ]] || echo "keelson-root revision/phase/synced: $got"
}
components_pending() {   # Keelson components pull the new chart
  apps -o jsonpath='{range .items[*]}{.metadata.name} {.spec.source.repoURL} {.spec.source.targetRevision}{"\n"}{end}' \
    | awk -v repo="$E2E_REG_REPO" -v ver="$E2E_CHART_VERSION" '$2 == repo && $3 != ver {printf "%s=%s ", $1, $3}'
}
refresh_pending() {   # ArgoCD removes the refresh annotation once it has compared the Application again
  apps -o json | py -c 'import json, sys
print(" ".join(a["metadata"]["name"] for a in json.load(sys.stdin)["items"]
               if "argocd.argoproj.io/refresh" in (a["metadata"].get("annotations") or {})))'
}

settle() {
  E2E_SETTLE_TIMEOUT="${E2E_SETTLE_TIMEOUT:-20m}"
  [[ "$E2E_SETTLE_TIMEOUT" =~ ^([0-9]+)m$ ]] || fail "E2E_SETTLE_TIMEOUT '$E2E_SETTLE_TIMEOUT' is not minutes, like 20m"
  settle_deadline=$(( SECONDS + BASH_REMATCH[1] * 60 ))
  if [[ "$E2E_INSTALL" == root-app ]]; then
    wait_until "keelson-root sync of chart $E2E_CHART_VERSION" root_pending
  fi
  if [[ -n "${E2E_CHART_VERSION:-}" ]]; then
    wait_until "component Applications on chart $E2E_CHART_VERSION" components_pending
  fi
  kd -n "$ns" annotate applications.argoproj.io -l app.kubernetes.io/part-of=keelson \
    argocd.argoproj.io/refresh=normal --overwrite >/dev/null || fail "could not ask ArgoCD to refresh the Applications"
  wait_until "refresh of every Keelson Application" refresh_pending
}

compare() {
  local r rc=0; local -a require=()
  snapshot "$E2E_UPGRADE_DIR/after.json"
  for r in $(seed_list); do require+=(--require "$r"); done
  py "$E2E_ROOT/hack/upgrade_check.py" compare "$E2E_UPGRADE_DIR/before.json" "$E2E_UPGRADE_DIR/after.json" \
    --from "$E2E_UPGRADE_FROM" --notes "$E2E_ROOT/docs/upgrade.md" ${require[@]+"${require[@]}"} || rc=1
  # #373: the seeded MLflow runs, through the new servers, which must run this commit's chart pin.
  # Runs even when the compare failed; mlflow_upgrade.py read fails when seed.json has no MLflow runs.
  if [[ "${E2E_UPGRADE_MODULE:-}" == mlflow ]]; then
    local expect
    expect="$(py -c 'import sys, yaml; print(yaml.safe_load(open(sys.argv[1]))["source"]["helm"]["version"])' \
      "$E2E_ROOT/charts/keelson/modules/mlflow.yaml")" || fail "compare: no source.helm.version in charts/keelson/modules/mlflow.yaml"
    ARGOCD_NS="$ns" py "$E2E_ROOT/tests/e2e/lib/mlflow_upgrade.py" read "$seed_file" --expect "$expect" || rc=1
  fi
  return "$rc"
}

# wait_secs <seconds> <what> <command...>: rerun the command every 5s until it succeeds, or fail.
wait_secs() {
  local limit="$1" what="$2" deadline=$((SECONDS + $1))
  shift 2
  until "$@" >/dev/null 2>&1; do
    (( SECONDS < deadline )) || fail "seed: no $what after ${limit}s"
    sleep 5
  done
}
fixture_gone() {   # the old smoke test deletes its Workspace and PVC with --wait=false
  local out
  out="$(kd -n "$PROFILE" get workspaces.kubeflow.org/test persistentvolumeclaim/workspace-home-pvc \
    --ignore-not-found -o name)" && [[ -z "$out" ]]
}
pvc_bound() { [[ "$(kd -n "$PROFILE" get pvc workspace-home-pvc -o jsonpath='{.status.phase}')" == Bound ]]; }

# seed: the old tag's upstream test content (its CRDs), this commit's code. Exactly what seed.json
# names must still be there after the upgrade.
seed() {
  local up="${E2E_SEED_UPSTREAM:?E2E_SEED_UPSTREAM is not set}" d="$E2E_UPGRADE_DIR/seed.tmp" ids id kfp
  local -a require=()
  rm -rf "$d" && mkdir -p "$d"
  # shellcheck disable=SC2016  # expanded at exit, on purpose
  on_exit 'rm -rf "$E2E_UPGRADE_DIR/seed.tmp"'
  if kd -n "$ns" get applications.argoproj.io pipelines >/dev/null 2>&1; then
    # This commit's KFP_VERSION with the old tag's pipeline_v2_test.py: fine while both tags pin the
    # same upstream release. At the first upstream bump (v0.6.0), read it from the old tag instead.
    kfp="$(sed -n 's/^KFP_VERSION="\([0-9.]*\)".*/\1/p' "$E2E_ROOT/tests/e2e/pipelines.sh")"
    [[ -n "$kfp" ]] || fail "seed: no KFP_VERSION in tests/e2e/pipelines.sh"
    wait_secs 180 "ServiceAccount default-editor in $PROFILE" kd -n "$PROFILE" get serviceaccount default-editor
    port_forward_gateway
    (( GATEWAY_LOCALHOST )) && [[ "$GATEWAY_PORT" == 8080 ]] \
      || fail "seed: upstream's pipeline_v2_test.py calls http://localhost:8080, the gateway is at $GATEWAY_BASE"
    python3 -m venv "$d/venv"
    "$d/venv/bin/pip" install --quiet "kfp==$kfp" "kfp-kubernetes==$kfp" || fail "seed: could not install kfp $kfp"
    read_runs "$PROFILE" "$d/runs-before.json"
    log "seed: a v2 pipeline run in $PROFILE (upstream's pipeline_v2_test.py run_pipeline, kfp $kfp)"
    "$d/venv/bin/python" "$up/tests/pipeline_v2_test.py" run_pipeline \
      "$(kd -n "$PROFILE" create token default-editor)" "$PROFILE" || fail "seed: upstream's run_pipeline failed"
    read_runs "$PROFILE" "$d/runs-after.json"
    ids="$(py -c 'import json, sys
ids = [{r["run_id"] for r in json.load(open(f)).get("runs") or []} for f in sys.argv[1:]]
print(" ".join(sorted(ids[1] - ids[0])))' "$d/runs-before.json" "$d/runs-after.json")" || fail "seed: no run_id in the KFP runs list"
    [[ -n "$ids" ]] || fail "seed: run_pipeline passed, but the KFP runs list of $PROFILE has no new run"
    for id in $ids; do require+=("PipelineRun/$PROFILE/$id"); done
    log "seed: pipeline run $ids"
  fi
  if kd get crd workspaces.kubeflow.org >/dev/null 2>&1; then
    [[ -f "$up/tests/workspace.test.kubeflow-user-example-com.yaml" ]] || fail "seed: no test Workspace in $up/tests"
    wait_secs 300 "deletion of the old smoke test's Workspace test and PVC workspace-home-pvc" fixture_gone
    kd apply -f "$up/tests/workspace.test.kubeflow-user-example-com.yaml" >/dev/null || fail "seed: could not apply the test Workspace"
    wait_secs 600 "Bound PVC workspace-home-pvc in $PROFILE" pvc_bound
    require+=("Workspace/$PROFILE/test" "PersistentVolumeClaim/$PROFILE/workspace-home-pvc")
    log "seed: Workspace test with the Bound PVC workspace-home-pvc in $PROFILE"
  fi
  local mlflow_list mns; local -a mlflow_ns=()
  if [[ "${E2E_UPGRADE_MODULE:-}" == mlflow ]]; then
    # #373: one MLflow run per MLflow profile, through the old release's own servers.
    mlflow_list="$(kd -n "$ns" get applications.argoproj.io -l keelson.io/module=mlflow \
      -o jsonpath='{.items[*].spec.destination.namespace}')" || fail "seed: could not list the mlflow Applications"
    read -r -a mlflow_ns <<<"$mlflow_list"
    (( ${#mlflow_ns[@]} )) || fail "seed: MODULES=mlflow, but no Application has the label keelson.io/module=mlflow"
    py "$E2E_ROOT/tests/e2e/lib/mlflow_upgrade.py" seed "$d/mlflow.json" "${mlflow_ns[@]}" \
      || fail "seed: could not seed an MLflow run on $E2E_UPGRADE_FROM"
    for mns in "${mlflow_ns[@]}"; do require+=("PersistentVolumeClaim/$mns/mlflow"); done
  fi
  (( ${#require[@]} )) || fail "seed: nothing to seed (no pipelines Application, no Workspace CRD)"
  py -c 'import json, os, sys
seed = {"require": sys.argv[2:]}
if os.path.isfile(sys.argv[1]):
    seed["mlflow"] = json.load(open(sys.argv[1]))
json.dump(seed, sys.stdout, indent=1)' "$d/mlflow.json" "${require[@]}" >"$seed_file"
}

case "${1:-}" in
  settle) settle ;;
  compare) compare ;;
  snapshot) snapshot "${2:?usage: upgrade_hooks.sh snapshot <file>}" ;;
  seed) seed ;;
  *) fail "usage: upgrade_hooks.sh settle|compare|seed|snapshot <file>" ;;
esac
