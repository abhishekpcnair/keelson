#!/usr/bin/env bash
# Root-Application install mode for tests/e2e/run.sh (#22). Source this file; don't run it.
# Runs on main and nightly (E2E_INSTALL=root-app). ArgoCD pulls the chart under test from an
# in-cluster OCI registry (ADR 0004 point 8), so the sync waves order the install.
# Needs: log, fail, py, kubectl, helm, the engine_* functions (lib.sh), E2E_ROOT, E2E_CACHE, CHART, SCENARIO.

E2E_REG_PORT="${E2E_REG_PORT:-5555}"
E2E_REG_REPO="registry.e2e-registry.svc:5000/charts"

# e2e_registry_push: start the registry and push the chart under test. Sets E2E_CHART_VERSION. This
# part is the same for every engine. It ends with engine_register_registry, the engine's own part
# (#383), so a caller needs one call. Also used by the helm mode when the scenario has a component
# Application (MODULES=profiles, ADR 0004): component Applications pull this chart from
# keelson.selfSource, and the chart under test is not published (#129).
# With E2E_REG_PRIVATE set (MODULES=private, lib/private_sources.sh) the registry needs a login (#445).
e2e_registry_push() {
  if [[ -n "${E2E_REG_PRIVATE:-}" ]]; then
    private_registry_apply
  else
    kubectl apply -f "$E2E_ROOT/tests/e2e/registry.yaml" >/dev/null || fail "could not apply tests/e2e/registry.yaml"
  fi
  kubectl -n e2e-registry rollout status deployment/registry --timeout=180s >/dev/null \
    || fail "the e2e registry did not roll out"

  local base sha ver pkg tgz pf
  base="$(py -c "import yaml;print(yaml.safe_load(open('$CHART/Chart.yaml'))['version'])")"
  sha="$(git -C "$E2E_ROOT" rev-parse --short=8 HEAD)"
  # Unique per run, so a rerun never reuses a chart version (ArgoCD caches by version). The "g" keeps
  # an all-digit SHA that starts with 0 valid SemVer (R2 needs an exact version).
  ver="$base-e2e.$(date +%s).g$sha"
  pkg="$E2E_CACHE/root-app"
  mkdir -p "$pkg"
  helm package "$CHART" --version "$ver" -d "$pkg" >/dev/null || fail "helm package failed"
  tgz="$pkg/keelson-$ver.tgz"

  # Push through a port-forward. The forward lives only for this push.
  kubectl -n e2e-registry port-forward "svc/registry" "$E2E_REG_PORT:5000" >"$pkg/port-forward.log" 2>&1 &
  pf=$!
  E2E_REG_PF=$pf   # run.sh's exit handler kills it, also on an interrupt or an early exit
  local ready=0
  for _ in $(seq 1 30); do
    kill -0 "$pf" 2>/dev/null || fail "the registry port-forward exited ($(cat "$pkg/port-forward.log" 2>/dev/null))"
    if curl -fs -o /dev/null "http://localhost:$E2E_REG_PORT/v2/"; then ready=1; break; fi
    if [[ -n "${E2E_REG_PRIVATE:-}" && "$(_registry_code "http://localhost:$E2E_REG_PORT/v2/")" == 401 ]]; then ready=1; break; fi
    sleep 1
  done
  (( ready )) || fail "the e2e registry did not answer on localhost:$E2E_REG_PORT after 30 tries ($(cat "$pkg/port-forward.log" 2>/dev/null))"
  if [[ -n "${E2E_REG_PRIVATE:-}" ]]; then private_registry_login "localhost:$E2E_REG_PORT"; fi
  if ! helm push "$tgz" "oci://localhost:$E2E_REG_PORT/charts" --plain-http >/dev/null; then
    kill "$pf" 2>/dev/null || true
    E2E_REG_PF=
    fail "helm push to the e2e registry failed"
  fi
  if [[ -n "${E2E_REG_PRIVATE:-}" ]]; then private_registry_refuses "http://localhost:$E2E_REG_PORT" "$ver"; fi
  kill "$pf" 2>/dev/null || true
  E2E_REG_PF=
  log "Pushed keelson $ver to the e2e registry"
  E2E_CHART_VERSION="$ver"

  engine_register_registry
}

# root_app_install: push the chart under test, register the registry with ArgoCD, apply the root.
root_app_install() {
  e2e_registry_push
  local ver="$E2E_CHART_VERSION"

  # The root Application renders the chart under test with the same values as the helm mode.
  py - "$SCENARIO" "$(engine_namespace)" "$ver" "$E2E_REG_REPO" <<'PYEOF' | kubectl apply -f - >/dev/null || fail "could not apply the root Application"
import json, sys, yaml
scenario, ns, ver, repo = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
values = yaml.safe_load(open(scenario)) or {}
# Component Applications (ADR 0004) pull the chart from the same registry (#129).
values.setdefault("keelson", {}).setdefault("selfSource", {}).update(
    {"repoURL": repo, "targetRevision": ver})
root = {
    "apiVersion": "argoproj.io/v1alpha1",
    "kind": "Application",
    "metadata": {"name": "keelson-root", "namespace": ns},
    "spec": {
        "project": "default",
        "source": {
            "repoURL": repo,
            "chart": "keelson",
            "targetRevision": ver,
            "helm": {"releaseName": "keelson", "valuesObject": values},
        },
        "destination": {"server": "https://kubernetes.default.svc", "namespace": ns},
        "syncPolicy": {"automated": {"prune": True, "selfHeal": True}, "syncOptions": ["CreateNamespace=true"]},
    },
}
print(json.dumps(root))
PYEOF
  log "Applied the root Application keelson-root (chart $ver)"
}
