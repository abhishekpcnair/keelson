#!/usr/bin/env bash
# E2E: install Keelson on the current kube context (which must already run the GitOps engine:
# ArgoCD from `make kind-up`, or Flux from `KEELSON_ENGINE=flux make kind-up`), wait until every
# Keelson Application is Synced and Healthy (under Flux: every Kustomization and HelmRelease is
# Ready), then run each enabled module's smoke test.
# Engine state is read only through the engine_* functions of lib/engine.sh (#383).
#
# Usage: tests/e2e/run.sh <core|profiles|lite|mlflow|external-mysql|katib-external-db|tls|hub|hub-external-db|knative|kserve|kserve-jwt|katib|trainer|spark|dashboard-links|private|all> [extra helm args...]
#
# docs/quickstart-kind.md ("Run the checks") describes this script. If you change how it installs
# or waits, check that page too.
# Environment:
#   E2E_TIMEOUT  how long to wait for Synced + Healthy (default 30m; s/m/h suffix)
#   E2E_ENGINE   the GitOps engine under test: argocd (default) or flux (lib/engine.sh). This
#                script never sets gitops.engine: engine_install of the Flux adapter does (#394)
#   E2E_INSTALL  helm (default): helm upgrade --install. root-app (#22): install through a root
#                ArgoCD Application that pulls the chart from an in-cluster OCI registry, and
#                assert that the sync waves order the install. main and nightly use root-app.
#                ArgoCD only: under Flux a helm install is ordered too, and checked (dependsOn).
#                helmrelease (#441): Flux only. Apply the OCIRepository and HelmRelease example of
#                docs/flux.md, pointed at the in-cluster registry. helm-controller installs the chart.
#   E2E_GIT_TOKEN  MODULES=private only: a GitHub token, the password of the Git Secret (#445)
#   E2E_PROOF=1  this is a proof run: fail unless every Kind node is cold (hack/kind-cache-status.sh, #251)
#   KEEP=1       after success, keep a gateway port-forward on localhost:$GATEWAY_PORT open
#                (Ctrl-C to stop) so you can look around by hand. It forwards the port the
#                gateway serves (443 or 80) and prints the URL to use (#244)
# Hooks for tests/e2e/upgrade.sh (#191); unset, run.sh behaves as before:
#   E2E_SCENARIO          values file to install instead of the MODULES scenario
#   E2E_BEFORE_WAIT       command run after the install, before the Synced + Healthy wait
#   E2E_SKIP_WAVE_ORDER=1 skip the root-app wave-order check
#   E2E_BEFORE_SMOKE      command run after the wait, before the smoke tests
#   A command is a script path with optional arguments, split on spaces and run without eval, so
#   the path must not contain spaces. It gets E2E_ENGINE_NS (the namespace of the release), E2E_CHART_VERSION and
#   E2E_REG_REPO. If it fails, the run fails.
# On failure, diagnostics are written to .cache/e2e/diagnostics/.
set -euo pipefail
# shellcheck source=tests/e2e/lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
# shellcheck source=tests/e2e/lib/root-app.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib/root-app.sh"
# ksn KSN-NNN "<message>": error codes for the wait below, documented in docs/troubleshooting/codes.md (#212).
# shellcheck source=hack/lib/ksn.sh
source "$(dirname "${BASH_SOURCE[0]}")/../../hack/lib/ksn.sh"

MODULES="${1:-core}"
export E2E_INSTALL="${E2E_INSTALL:-helm}"   # smoke tests read it (pipelines.sh)
case "$E2E_INSTALL" in helm|root-app|helmrelease) ;; *) fail "unknown E2E_INSTALL '$E2E_INSTALL' (use helm, root-app or helmrelease)" ;; esac
shift || true
E2E_TIMEOUT="${E2E_TIMEOUT:-30m}"
RELEASE=keelson
CHART="$E2E_ROOT/charts/keelson"

# 2. Scenario: e2e installs exactly what the golden snapshot shows.
# hack/e2e_matrix.py parses these labels (two-space indent, "name)"): keep the format.
case "$MODULES" in
  core) SCENARIO="$E2E_ROOT/tests/golden/kind-core/values.yaml" ;;
  profiles) SCENARIO="$E2E_ROOT/tests/golden/profiles/values.yaml" ;;
  # lite (#205): profiles with Pipelines off, for smaller machines. Logs memory use after the smoke tests.
  lite) SCENARIO="$E2E_ROOT/tests/golden/kind-lite/values.yaml" ;;
  # mlflow (#161): two profiles with an MLflow server each. ArgoCD pulls the MLflow chart from
  # ghcr.io and the nodes pull ghcr.io/mlflow/mlflow:v3.19.0-full (large): set E2E_TIMEOUT=45m.
  mlflow) SCENARIO="$E2E_ROOT/tests/golden/mlflow-profiles/values.yaml" ;;
  external-mysql) SCENARIO="$E2E_ROOT/tests/golden/pipelines-external-mysql/values.yaml" ;;
  # katib-external-db (#167): the katib scenario with katib-db-manager on the external MySQL server.
  katib-external-db) SCENARIO="$E2E_ROOT/tests/golden/katib-external-mysql/values.yaml" ;;
  # hub: the opt-in Hub modules (#162). Run it alone: the registry UI requests 2Gi of memory.
  # profiles.py and model-registry.sh use its hub.modelRegistry.profile (read below, in the venv).
  hub) SCENARIO="$E2E_ROOT/tests/golden/hub/values.yaml" ;;
  # hub-external-db: hub with both Hub databases on upstream's PostgreSQL in e2e-db (#169,
  # tests/e2e/db-postgres.sh). Run it alone, as hub.
  hub-external-db) SCENARIO="$E2E_ROOT/tests/golden/hub-external-db/values.yaml" ;;
  # knative: core plus the opt-in knative-serving and cluster-local-gateway modules (#156, ADR 0008).
  knative) SCENARIO="$E2E_ROOT/tests/golden/knative/values.yaml" ;;
  # kserve: the knative scenario plus the opt-in kserve and kserve-ui modules (#157, ADR 0008).
  kserve) SCENARIO="$E2E_ROOT/tests/golden/kserve/values.yaml" ;;
  # kserve-jwt (#172): kserve plus the JWT check at cluster-local-gateway; upstream tests 1 to 7 must pass.
  kserve-jwt) SCENARIO="$E2E_ROOT/tests/golden/kserve-jwt/values.yaml" ;;
  # katib: core plus the opt-in katib module, pipelines and workspaces off (one add-on per Kind run, #158).
  katib) SCENARIO="$E2E_ROOT/tests/golden/katib/values.yaml" ;;
  # trainer: kind-core plus the opt-in trainer module (#159).
  trainer) SCENARIO="$E2E_ROOT/tests/golden/trainer/values.yaml" ;;
  # spark (#206): kind-core plus the opt-in spark-operator module. Pulls spark:3.5.2 from Docker Hub.
  spark) SCENARIO="$E2E_ROOT/tests/golden/spark-operator/values.yaml" ;;
  # dashboard-links (#216): kind-core with the dashboard menu block; dashboard.py check 4 sees the patched menu.
  dashboard-links) SCENARIO="$E2E_ROOT/tests/e2e/scenarios/dashboard-links/values.yaml" ;;
  # tls: a fresh install with tls.issuer selfsigned from the start (#23), so the keelson-tls wave
  # must come after istio-system exists. kind-core plus the tls_selfsigned.sh overlay.
  tls) SCENARIO="$E2E_CACHE/tls-fresh-values.yaml" ;;
  # private (#445): the profiles scenario, with a chart registry that needs a login and a Git login.
  # Flux and helm only. It needs E2E_GIT_TOKEN. Then tests/e2e/flux/70-private-sources.sh.
  private) SCENARIO="$E2E_ROOT/tests/golden/profiles/values.yaml" ;;
  all)  fail "MODULES=all has no scenario yet; it maps to a broader golden scenario once one exists" ;;
  *)    fail "unknown MODULES '$MODULES' (use core, profiles, lite, mlflow, external-mysql, katib-external-db, tls, hub, hub-external-db, knative, kserve, kserve-jwt, katib, trainer, spark, dashboard-links, private or all)" ;;
esac

to_seconds() {
  local v="$1"
  case "$v" in
    *h) echo $(( ${v%h} * 3600 )) ;;
    *m) echo $(( ${v%m} * 60 )) ;;
    *s) echo "${v%s}" ;;
    *)  echo "$v" ;;
  esac
}
timeout_s="$(to_seconds "$E2E_TIMEOUT")"
[[ "$timeout_s" =~ ^[0-9]+$ ]] || fail "E2E_TIMEOUT '$E2E_TIMEOUT' is not a duration like 30m"

# 1. Prerequisites.
for bin in kubectl helm python3 curl; do
  command -v "$bin" >/dev/null || fail "missing '$bin' on PATH"
done
kubectl cluster-info >/dev/null 2>&1 || fail "no reachable cluster in the current kube context; run 'make kind-up' (#3)"
# Record in the log whether the Kind nodes use the local image cache (#251). A proof run (the run
# that lifts "Not yet verified end to end", or a release proof) sets E2E_PROOF=1 and fails here
# unless every node is cold.
case "${E2E_PROOF:-}" in ""|0) proof_flag=() ;; 1) proof_flag=(--proof) ;; *) fail "E2E_PROOF must be 1, 0 or empty, got '$E2E_PROOF'" ;; esac
ctx="$(kubectl config current-context 2>/dev/null || true)"
if [[ "$ctx" == kind-* ]]; then
  # ${a[@]+"${a[@]}"}: an empty array is safe under set -u on bash older than 4.4.
  "$E2E_ROOT/hack/kind-cache-status.sh" ${proof_flag[@]+"${proof_flag[@]}"} "${ctx#kind-}" \
    || fail "E2E_PROOF=1: the Kind image cache check failed (see the line above); for a warm cluster run 'make kind-down && make kind-up'"
elif (( ${#proof_flag[@]} )); then
  log "E2E_PROOF=1 on a non-Kind context ($ctx): the Kind image cache check does not apply"
fi

mkdir -p "$E2E_CACHE"
if [[ ! -x "$E2E_VENV/bin/python" ]]; then
  log "Creating $E2E_VENV"
  python3 -m venv "$E2E_VENV"
fi
"$E2E_VENV/bin/pip" install -q --disable-pip-version-check -r "$E2E_ROOT/tests/e2e/requirements.txt"
if [[ "$MODULES" == hub || "$MODULES" == hub-external-db ]]; then
  PROFILE="$(py -c "import yaml,sys;print(yaml.safe_load(open(sys.argv[1]))['hub']['modelRegistry']['profile'])" \
    "$SCENARIO")" || fail "could not read hub.modelRegistry.profile from $SCENARIO"
  export KEELSON_PROFILE="$PROFILE" PROFILE
fi
if [[ "$MODULES" == tls ]]; then
  py - "$E2E_ROOT/tests/golden/kind-core/values.yaml" "$E2E_ROOT/tests/e2e/scenarios/tls-selfsigned/values.yaml" >"$SCENARIO" <<'EOF'
import sys, yaml
values = {}
for f in sys.argv[1:]:
    values.update(yaml.safe_load(open(f)) or {})  # the two files share no top-level key
print(yaml.safe_dump(values, sort_keys=False), end="")
EOF
fi
if [[ -n "${E2E_SCENARIO:-}" ]]; then
  [[ -f "$E2E_SCENARIO" ]] || fail "E2E_SCENARIO '$E2E_SCENARIO' not found"
  SCENARIO="$E2E_SCENARIO"
fi

E2E_ENGINE_NS="$(engine_namespace "$CHART/values.yaml" "$SCENARIO")"
export E2E_ENGINE_NS   # engine_namespace answers with it from here on, in hooks and Python tests too
engine_preflight

# 6. Diagnostics on any failure from here on.
DIAG="$E2E_CACHE/diagnostics"
# Bounded kubectl, so a struggling API server can't hang collection or the wait loop.
kd() { kubectl --request-timeout=20s "$@"; }
collect_diagnostics() {
  rm -rf "$DIAG"; mkdir -p "$DIAG"
  log "Collecting diagnostics into $DIAG"
  local engine_table
  engine_table="$(engine_diagnostics "$DIAG" 2>&1)" || true
  kd get pods -A --field-selector=status.phase!=Running,status.phase!=Succeeded -o wide >"$DIAG/pods-not-running.txt" 2>&1 || true
  kd get events -A --sort-by=.lastTimestamp >"$DIAG/events.txt" 2>&1 || true
  kd -n auth logs -l app=dex --all-containers --tail=500 >"$DIAG/dex.log" 2>&1 || true
  kd -n oauth2-proxy logs -l app.kubernetes.io/name=oauth2-proxy --all-containers --tail=500 >"$DIAG/oauth2-proxy.log" 2>&1 || true
  # The dashboard's sidecar: it shows why the dashboard answered 503 (#391). Empty without the dashboard module.
  kd -n kubeflow logs -l app=kubeflow-dashboard -c istio-proxy --tail=500 >"$DIAG/dashboard-istio-proxy.log" 2>&1 || true
  # The external MySQL of MODULES=external-mysql (#234), and pods killed or evicted on the runner.
  if [[ "$MODULES" == external-mysql || "$MODULES" == katib-external-db ]]; then
    kd -n e2e-db get pods -o yaml >"$DIAG/e2e-db-pods.yaml" 2>&1 || true
    kd -n e2e-db get events --sort-by=.lastTimestamp >"$DIAG/e2e-db-events.txt" 2>&1 || true
    kd -n e2e-db logs deploy/mysql --tail=500 >"$DIAG/e2e-db-mysql.log" 2>&1 || true
    kd -n e2e-db logs deploy/mysql --previous --tail=500 >"$DIAG/e2e-db-mysql-previous.log" 2>&1 || true
  fi
  if [[ "$MODULES" == hub-external-db ]]; then
    kd -n e2e-db get pods -o yaml >"$DIAG/e2e-db-pods.yaml" 2>&1 || true
    kd -n e2e-db logs deploy/postgres --tail=500 >"$DIAG/e2e-db-postgres.log" 2>&1 || true
    kd -n "${PROFILE:-ml-team}" logs deploy/model-registry-deployment --all-containers --tail=500 >"$DIAG/model-registry.log" 2>&1 || true
    kd -n kubeflow logs deploy/model-catalog-server --all-containers --tail=500 >"$DIAG/model-catalog.log" 2>&1 || true
  fi
  if [[ "$MODULES" == kserve || "$MODULES" == kserve-jwt ]]; then   # an InferenceService the KServe controller never reconciled (#265)
    kd -n kserve logs deploy/kserve-controller-manager -c manager --tail=500 >"$DIAG/kserve-controller.log" 2>&1 || true
    kd -n kserve logs deploy/kserve-controller-manager -c manager --previous --tail=500 >"$DIAG/kserve-controller-previous.log" 2>&1 || true
    kd get inferenceservices.serving.kserve.io -A -o yaml >"$DIAG/inferenceservices.yaml" 2>&1 || true
    kd -n kserve get pods -o wide >"$DIAG/kserve-pods.txt" 2>&1 || true
    kd -n knative-serving logs deploy/controller --tail=200 >"$DIAG/knative-controller.log" 2>&1 || true
  fi
  # OOM matches the kubelet's SystemOOM (a node-level OOM; Kind runs no node-problem-detector) and
  # OOMKilling. Upstream's MySQL has no memory limit, so SystemOOM is the likely one (#234).
  warn_events="$(kd get events -A --field-selector type=Warning 2>/dev/null | grep -E 'OOM|Evict|BackOff' || true)"
  if [[ -n "$warn_events" ]]; then
    log "Warning events: OOM, eviction, back-off (#234)"
    sed 's/^/  /' <<<"$warn_events" >&2
  fi
  # Gateway path (#139): why was a request denied? Pods, istiod, gateway logs, and the Envoy
  # rbac counters of each gateway pod.
  kd -n istio-system get pods -o wide >"$DIAG/istio-pods.txt" 2>&1 || true
  kd -n istio-system logs -l app=istiod --tail=500 >"$DIAG/istiod.log" 2>&1 || true
  kd -n istio-system logs -l app=istio-ingressgateway --all-containers --tail=200 >"$DIAG/istio-ingressgateway.log" 2>&1 || true
  for pod in $(kd -n istio-system get pods -l app=istio-ingressgateway -o name 2>/dev/null); do
    kd -n istio-system exec "$pod" -c istio-proxy -- pilot-agent request GET stats 2>&1 \
      | grep -E 'rbac|error|Error' >"$DIAG/gateway-stats-${pod#pod/}.txt" || true
  done
  sed 's/^/  /' <<<"$engine_table" >&2 || true
}
run_exit_diagnostics() {  # registered with on_exit: reads E2E_EXIT_RC, and lib.sh exits with it
  if [[ -n "${E2E_REG_PF:-}" ]]; then kill "$E2E_REG_PF" 2>/dev/null || true; fi   # registry port-forward (#129)
  if (( E2E_EXIT_RC != 0 )); then
    # The job uploads $DIAG, also when it is cancelled. With passwords in the cluster (MODULES=private, #445),
    # collect somewhere else, and move the files there only after a clean scan.
    if [[ -s "${E2E_PRIVATE_DIR:-/nonexistent}/patterns" ]]; then
      local upload="$DIAG"
      rm -rf "$upload"
      DIAG="$E2E_PRIVATE_DIR/diagnostics"
      collect_diagnostics
      private_publish "$E2E_PRIVATE_DIR/patterns" "$DIAG" "$upload" || true
    else
      collect_diagnostics
    fi
  fi
  if [[ -n "${E2E_PRIVATE_DIR:-}" ]]; then rm -rf "$E2E_PRIVATE_DIR"; fi
}
# on_exit, not a raw trap: a raw EXIT trap is replaced by the first on_exit call (#226).
on_exit run_exit_diagnostics
run_hook() {   # run_hook <variable name> <command>
  local -a cmd
  read -r -a cmd <<<"$2"
  engine_ported "${cmd[0]}" || fail "$1: ${cmd[0]} is not ported to engine $E2E_ENGINE"
  log "$1: ${cmd[*]}"
  E2E_CHART_VERSION="${E2E_CHART_VERSION:-}" E2E_REG_REPO="$E2E_REG_REPO" "${cmd[@]}" \
    || fail "$1 failed: ${cmd[*]}"
}

# 3. Install.
if [[ "$MODULES" == private ]]; then
  # shellcheck source=tests/e2e/lib/private_sources.sh
  source "$E2E_ROOT/tests/e2e/lib/private_sources.sh"
  private_prepare
fi
# The external-mysql and katib-external-db scenarios need their database server and Secret before
# the install (#39, #167).
if [[ "$MODULES" == external-mysql ]]; then
  bash "$E2E_ROOT/tests/e2e/db-mysql.sh" || fail "tests/e2e/db-mysql.sh failed"
fi
if [[ "$MODULES" == hub-external-db ]]; then
  bash "$E2E_ROOT/tests/e2e/db-postgres.sh" start || fail "tests/e2e/db-postgres.sh start failed"
fi
if [[ "$MODULES" == katib-external-db ]]; then
  bash "$E2E_ROOT/tests/e2e/db-mysql.sh" katib || fail "tests/e2e/db-mysql.sh katib failed"
fi
if [[ "$E2E_INSTALL" == root-app ]]; then
  log "Installing Keelson ($MODULES: ${SCENARIO#"$E2E_ROOT"/}) through a root Application (#22)"
  engine_install
elif [[ "$E2E_INSTALL" == helmrelease ]]; then
  log "Installing Keelson ($MODULES: ${SCENARIO#"$E2E_ROOT"/}) through a HelmRelease (#441)"
  engine_install "$@"
else
  log "Installing Keelson ($MODULES: ${SCENARIO#"$E2E_ROOT"/}) into namespace '$E2E_ENGINE_NS'"
  self_source=()
  if [[ "$MODULES" == profiles || "$MODULES" == lite || "$MODULES" == mlflow || "$MODULES" == tls || "$MODULES" == hub || "$MODULES" == hub-external-db || "$MODULES" == private ]]; then
    # The scenario has a component Application: serve the chart under test from the registry.
    e2e_registry_push   # it also registers the registry with the engine
    mapfile -t self_source < <(engine_self_source_args)
    if [[ "$MODULES" == private ]]; then
      private_apply <"$E2E_PRIVATE_DIR/secrets.json" || fail "could not create the two Secrets of the private sources"
      mapfile -t -O "${#self_source[@]}" self_source < <(private_source_args)
    fi
  fi
  engine_install ${self_source[@]+"${self_source[@]}"} "$@"
fi
expected="$(engine_expected "$@")"
# What the wait below waits for, in the words of the engine.
if [[ "$E2E_ENGINE" == flux ]]; then objs="Kustomizations and HelmReleases" goal="Ready"; else objs="Applications" goal="Synced and Healthy"; fi
(( expected > 0 )) || fail "the release rendered no $objs"
# The registry Secret goes in the profile namespace, which exists only after the install (#169).
if [[ "$MODULES" == hub-external-db ]]; then
  bash "$E2E_ROOT/tests/e2e/db-postgres.sh" registry-secret || fail "tests/e2e/db-postgres.sh registry-secret failed"
fi
if [[ -n "${E2E_BEFORE_WAIT:-}" ]]; then run_hook E2E_BEFORE_WAIT "$E2E_BEFORE_WAIT"; fi

# 4. Wait for every Application to be Synced + Healthy (Flux: every Kustomization and HelmRelease Ready).
log "Waiting up to $E2E_TIMEOUT for $expected $objs to be $goal"
start=$SECONDS
while :; do
  # A failed or timed-out read counts as "API not answering" and is retried until the deadline.
  present=0 not_ready="(API server not answering)"
  if status="$(engine_status 2>/dev/null)"; then
    not_ready=""
    while read -r name _ state _ detail; do
      [[ -n "$name" ]] || continue
      present=$(( present + 1 ))
      [[ "$state" == ready ]] || not_ready+="${not_ready:+ }$name=$detail"
    done <<<"$status"
  fi
  if (( present == expected )) && [[ -z "${not_ready:-}" ]]; then
    break
  fi
  elapsed=$(( SECONDS - start ))
  if (( elapsed >= timeout_s )); then
    fail "$(ksn KSN-004 "timed out after ${elapsed}s: $present/$expected $objs present; not ready: ${not_ready:-none}")"
  fi
  log "[${elapsed}s] $present/$expected present; not ready: ${not_ready:-none}"
  sleep 30
done
log "All $expected $objs $goal after $(( SECONDS - start ))s"
# Every Application shows its Docs, Troubleshooting and Stability rows in ArgoCD (#214).
engine_info_check || fail "spec.info check failed"
if [[ "${E2E_SKIP_WAVE_ORDER:-0}" != 1 ]]; then
  engine_order_check
fi
# The database check runs right after Healthy, before the smoke tests load the cluster (#234).
if [[ "$MODULES" == external-mysql ]]; then
  bash "$E2E_ROOT/tests/e2e/db-mysql.sh" check || fail "external MySQL check failed"
fi
if [[ "$MODULES" == hub-external-db ]]; then
  bash "$E2E_ROOT/tests/e2e/db-postgres.sh" check || fail "external PostgreSQL check failed"
  export KEELSON_HUB_DB=external   # model-registry.sh expects no bundled model-registry-db
fi
if [[ "$MODULES" == katib-external-db ]]; then
  bash "$E2E_ROOT/tests/e2e/db-mysql.sh" check-katib || fail "external Katib database check failed"
fi
if [[ -n "${E2E_BEFORE_SMOKE:-}" ]]; then run_hook E2E_BEFORE_SMOKE "$E2E_BEFORE_SMOKE"; fi

# 5. Smoke tests: the distinct smokeTest paths of the enabled modules, in wave order.
# Capture the list first. With `done < <(...)`, a failure inside the substitution is silent,
# and the run would pass with no smoke tests.
smoke_list="$(engine_modules | py -c '
import sys, yaml, pathlib
root = pathlib.Path(sys.argv[1])
mods = []
for name in filter(None, (l.strip() for l in sys.stdin)):
    m = yaml.safe_load((root / "charts/keelson/modules" / f"{name}.yaml").read_text())
    mods.append((m.get("wave", 0), name, str(m.get("smokeTest", "none")).strip()))
seen = []
for _, _, t in sorted(mods):
    if t != "none" and t not in seen:
        seen.append(t)
print("\n".join(seen))
' "$E2E_ROOT")" || fail "could not list the smoke tests of the enabled modules"
smoke_tests=()
while IFS= read -r t; do [[ -n "$t" ]] && smoke_tests+=("$t"); done <<<"$smoke_list"
if (( ${#smoke_tests[@]} == 0 )); then
  log "No smoke tests for the enabled modules; Healthy is the check"
fi
for t in ${smoke_tests[@]+"${smoke_tests[@]}"}; do   # before the first one runs
  engine_ported "$t" || fail "smoke test $t is not ported to engine $E2E_ENGINE"
done
for t in ${smoke_tests[@]+"${smoke_tests[@]}"}; do
  [[ -f "$E2E_ROOT/$t" ]] || fail "smokeTest '$t' not found"
  log "Smoke test: $t"
  smoke_start=$SECONDS
  bash "$E2E_ROOT/$t" || fail "smoke test $t failed"
  log "Smoke test $t passed in $(( SECONDS - smoke_start ))s"
done

# A mysqld restart during the smoke tests shows up only as a smoke failure. Record the count on a
# green run too; this logs and never fails (#234).
if [[ "$MODULES" == external-mysql ]]; then
  log "mysql.e2e-db after the smoke tests: $(kd -n e2e-db get pods -l app=mysql -o jsonpath='{range .items[*]}{.metadata.name} restarts={.status.containerStatuses[0].restartCount}{" "}{end}' 2>&1 || true)"
fi
if [[ "$MODULES" == hub-external-db ]]; then
  bash "$E2E_ROOT/tests/e2e/db-postgres.sh" check-after-smoke || fail "external PostgreSQL check after the smoke tests failed"
fi
# lite (#205): log what the cluster uses, for the docs' memory figure. Logs and never fails.
if [[ "$MODULES" == lite ]]; then
  log "Memory use (kubectl top, metrics-server from kind-up):"
  # not kd: 5s, so the log never delays PASS (amendment 5)
  { kubectl --request-timeout=5s top nodes 2>&1 | sed 's/^/  /' >&2; } || true
  { kubectl --request-timeout=5s top pods -A --sum 2>&1 | tail -n 2 | sed 's/^/  /' >&2; } || true
fi
log "e2e ($MODULES): PASS in $(( SECONDS ))s"

if [[ "${KEEP:-0}" == 1 ]]; then
  if [[ -n "${E2E_PRIVATE_DIR:-}" ]]; then rm -rf "$E2E_PRIVATE_DIR"; fi   # the exit handler never runs from here
  trap - EXIT
  keep_gateway_forward
fi
