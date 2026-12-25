#!/usr/bin/env bash
# scopes: profiles:helmrelease@flux
# Keelson installed by a HelmRelease (#441): the OCIRepository and HelmRelease example of docs/flux.md,
# applied by run.sh with E2E_INSTALL=helmrelease.
# Step 1, ownership:
#   - the Helm release keelson is deployed, and helm-controller made it;
#   - every Keelson Flux object carries helm-controller's labels, so the Helm release owns it;
#   - the HelmRelease reports a chart version with "+<digest>", and the chart source of the component
#     releases has the tag without it (ADR 0012 point 7). keelson.selfSource.targetRevision is empty
#     in this mode, so the name and the tag come from the version that helm-controller passes in.
# Step 2, a values change: a second profile with a contributor under spec.values settles.
# Step 3, a version change: the chart is pushed again under a new version, and only ref.tag moves. The
#   chart source of the component releases is replaced, and step 1 holds for the new version.
# Step 4, the engine-change guard (ADR 0012 point 8): with a stand-in Keelson Application in the cluster, a
#   values change is refused. The HelmRelease shows the guard's message, and nothing of the change lands.
#   Without the stand-in the same change lands.
# Step 6, detach and adopt: a suspended HelmRelease is deleted without an uninstall. Applied again, it
#   adopts the Helm release.
# Step 7, removal: the HelmRelease is deleted, not suspended. The Keelson Flux objects and the access
#   objects go; workloads, data, Profiles and namespaces stay. It runs last: Keelson is uninstalled after it.
# The plan's step 5 (drift detection) is not tested: the example does not set it.
# After every step `track` (lib/flux_track.sh) compares UIDs: no workload or data object may be lost or replaced.
# Usage: E2E_ENGINE=flux tests/e2e/flux/60-helmrelease.sh  (after `E2E_INSTALL=helmrelease make e2e MODULES=profiles`)
set -euo pipefail
# shellcheck source=tests/e2e/lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/../lib.sh"
# shellcheck source=tests/e2e/lib/root-app.sh
source "$(dirname "${BASH_SOURCE[0]}")/../lib/root-app.sh"   # e2e_registry_push, for step 3

NS="$(engine_namespace)"
PARENT=keelson RELEASE=keelson CHART="$E2E_ROOT/charts/keelson"
KS=kustomizations.kustomize.toolkit.fluxcd.io
HR=helmreleases.helm.toolkit.fluxcd.io
OCI=ocirepositories.source.toolkit.fluxcd.io
OWNED="gitrepositories.source.toolkit.fluxcd.io,$OCI,$KS,$HR"
KEELSON=(-l app.kubernetes.io/part-of=keelson)
P1=kubeflow-user-example-com P2=keelson-e2e-added P3=keelson-e2e-solo
CAROL="user-carol-example-com-clusterrole-edit"
RB=rolebindings.rbac.authorization.k8s.io AP=authorizationpolicies.security.istio.io
CRD=applications.argoproj.io GUARD_NS=keelson-guard-check
SETTLE=1200
W="$(mktemp -d)"   # the objects as files: together they are too long for an argument list
k() { kubectl --request-timeout=60s "$@"; }
conditions() { k -n "$NS" get "$HR" "$PARENT" -o jsonpath='{range .status.conditions[*]}{.type}={.status}/{.reason}: {.message}{"\n"}{end}' || true; }
on_failure() {  # registered with on_exit: the plan's stop conditions ask for the conditions and the helm-controller log
  if [[ -n "${E2E_REG_PF:-}" ]]; then kill "$E2E_REG_PF" 2>/dev/null || true; fi
  if (( E2E_EXIT_RC != 0 )); then
    conditions
    mkdir -p "$E2E_CACHE/diagnostics/flux-helmrelease"
    E2E_INSTALL=helmrelease engine_diagnostics "$E2E_CACHE/diagnostics/flux-helmrelease" || true
  fi
  # Only ever delete what this script made: guard_stub fails first when either exists.
  if [[ -e "$W/stub" ]]; then kubectl delete crd "$CRD" --ignore-not-found --timeout=60s; kubectl delete namespace "$GUARD_NS" --ignore-not-found --timeout=60s; fi
  rm -rf "$W"
}
on_exit on_failure
# track, uid, present, gone, uids, wait_until, no_object, all_ready and access_objects
# shellcheck source=tests/e2e/lib/flux_track.sh
source "$(dirname "${BASH_SOURCE[0]}")/../lib/flux_track.sh"

# OWNERSHIP_PY <namespace> <name> <directory>: step 1, on parent.json (the HelmRelease), sources.json (the
# OCIRepositories), owned.json (the Keelson Flux objects) and values.json (all values of the Helm release).
# Prints two lines, or every problem and exit code 1. tests/e2e/test_flux_check_parts.py runs it offline.
# shellcheck disable=SC2016  # Python, not shell
OWNERSHIP_PY='import json, re, sys
ns, name = sys.argv[1:3]
parent, sources, owned, values = (json.load(open(f"{sys.argv[3]}/{f}.json")) for f in ("parent", "sources", "owned", "values"))
problems = []
def nm(o): return o["metadata"]["name"]
def ref(o, key): return (o["spec"].get(key) or {})
def kind_of(o): return o["kind"]
def tag_of(o): return ref(o, "ref").get("tag")

# The newest Helm action of the HelmRelease: the version helm-controller gave the chart.
hist = max((parent.get("status") or {}).get("history") or [{}], key=lambda h: h.get("version", 0))
version, state = hist.get("chartVersion") or "", hist.get("status")
base, plus, digest = version.partition("+")
if state != "deployed" or not (base and plus and digest):
    problems.append(f"the HelmRelease {name} reports chart version {version!r} with status {state!r}: want deployed and <version>+<digest>")
source = [s for s in sources["items"] if nm(s) == ref(parent, "chartRef").get("name")]
tag = ref(source[0], "ref").get("tag") if source else None
if tag != base:
    problems.append(f"the tag of the source of {name} is {tag!r}, the chart version without its digest is {base!r}")
if ((values.get("keelson") or {}).get("selfSource") or {}).get("targetRevision"):
    problems.append("keelson.selfSource.targetRevision is set: the child chart source would not come from the chart version")

# Every Keelson Flux object belongs to the Helm release.
want = {"helm.toolkit.fluxcd.io/name": name, "helm.toolkit.fluxcd.io/namespace": ns}
kinds = {}
for o in owned["items"]:
    kinds[o["kind"]] = kinds.get(o["kind"], 0) + 1
    labels = o["metadata"].get("labels") or {}
    got = {key: labels.get(key) for key in want}
    if got != want:
        problems.append(f"{kind_of(o)}/{nm(o)} has the labels {got}, want {want}")
for kind in ("GitRepository", "OCIRepository", "Kustomization", "HelmRelease"):
    if not kinds.get(kind):
        problems.append(f"no Keelson {kind} found: the label check would pass on nothing")

# The chart source of the component releases: named and tagged by the version without the digest.
slug = re.sub("[^a-z0-9]+", "-", base.lower())
charts = [o for o in owned["items"] if o["kind"] == "OCIRepository"]
for o in charts:
    if tag_of(o) != base or nm(o) != "keelson-chart-" + slug:
        problems.append(f"the chart source is {nm(o)} with tag {tag_of(o)!r}, want keelson-chart-{slug} with tag {base!r}")
names = [nm(o) for o in charts]
refs = sorted({str(ref(o, "chartRef").get("name")) for o in owned["items"] if o["kind"] == "HelmRelease"})
if len(names) != 1 or refs != names:
    problems.append(f"want one Keelson chart source that every component HelmRelease uses, got sources {names} and chartRef names {refs}")

if problems:
    sys.exit("\n".join(problems))
print(f"the HelmRelease {name} deployed chart {version}; the component releases use {names[0]} with tag {base}")
print("owned by the Helm release: " + ", ".join(f"{n} {kind}" for kind, n in sorted(kinds.items())))'

# ownership: step 1, on the cluster as it is now
ownership() {
  local status
  status="$(helm status "$PARENT" -n "$NS" -o json | py -c 'import json, sys; print(json.load(sys.stdin)["info"]["status"])')" \
    || fail "could not read the Helm release $PARENT in namespace $NS"
  [[ "$status" == deployed ]] || fail "the Helm release $PARENT is '$status', want deployed"
  [[ "$(engine_status "$PARENT" | awk '{print $3}')" == ready ]] || fail "the HelmRelease $PARENT is not Ready: $(engine_status "$PARENT" 2>&1)"
  k -n "$NS" get "$HR" "$PARENT" -o json >"$W/parent.json" || fail "could not read the HelmRelease $PARENT"
  k -n "$NS" get "$OCI" -o json >"$W/sources.json" || fail "could not read the OCIRepositories in $NS"
  k -n "$NS" get "$OWNED" "${KEELSON[@]}" -o json >"$W/owned.json" || fail "could not read the Keelson Flux objects in $NS"
  helm get values "$PARENT" -n "$NS" --all -o json >"$W/values.json" || fail "could not read the values of the Helm release $PARENT"
  py -c "$OWNERSHIP_PY" "$NS" "$PARENT" "$W" || fail "ownership failed, see above"
}
revision() { helm status "$PARENT" -n "$NS" -o json | py -c 'import json, sys; print(json.load(sys.stdin)["version"])'; }
# generations: "<kind>/<name> <uid> <generation>" of every Keelson Flux object. A changed spec shows here.
generations() { k -n "$NS" get "$OWNED" "${KEELSON[@]}" -o jsonpath='{range .items[*]}{.kind}/{.metadata.name} {.metadata.uid} {.metadata.generation}{"\n"}{end}' | sort; }
# set_profiles <profile>...: write spec.values.profiles of the HelmRelease, as a commit to Git would
set_profiles() {
  local list="" p
  for p in "$@"; do
    case "$p" in
      p1) list+="{\"name\":\"$P1\",\"owner\":\"user@example.com\",\"contributors\":[\"bob@example.com\"]}," ;;
      p2) list+="{\"name\":\"$P2\",\"owner\":\"owner@example.com\",\"contributors\":[\"carol@example.com\"]}," ;;
      p3) list+="{\"name\":\"$P3\",\"owner\":\"solo@example.com\"}," ;;
    esac
  done
  k -n "$NS" patch "$HR" "$PARENT" --type merge --field-manager=keelson-e2e -p "{\"spec\":{\"values\":{\"profiles\":[${list%,}]}}}" >/dev/null \
    || fail "could not patch spec.values.profiles of the HelmRelease $PARENT"
}
# upgraded <Helm revision before> <what>: the HelmRelease ran one more Helm action for its current spec, and every Keelson object is Ready
upgraded() {
  local now
  engine_ready "$PARENT" 600 || { conditions; fail "$2: the HelmRelease $PARENT is not Ready after 600s"; }
  now="$(revision)" || fail "$2: could not read the Helm revision"
  (( now == $1 + 1 )) || fail "$2: the Helm revision is $now, want $(( $1 + 1 )): want exactly one upgrade"
  all_ready "$SETTLE"
}

[[ "$E2E_ENGINE" == flux ]] || fail "this check needs E2E_ENGINE=flux"
all_ready "$SETTLE"
log "1. Ownership"
ownership
log "helmrelease step 1 (ownership): OK"
printf 'apiVersion: v1\nkind: PersistentVolumeClaim\nmetadata: {name: keelson-e2e-user-data, namespace: %s}\nspec: {accessModes: [ReadWriteOnce], resources: {requests: {storage: 1Mi}}}\n' "$P1" \
  | k apply -f - >/dev/null || fail "could not create a PVC in $P1"
track "at the start"

log "2. A values change: add profile $P2 with a contributor under spec.values"
gone profiles.kubeflow.org "" "$P2"
rev="$(revision)"
set_profiles p1 p2
upgraded "$rev" "step 2"
present "$RB" "$P2" "$CAROL"; present "$AP" "$P2" "$CAROL"
track "after the values change"
log "helmrelease step 2 (values change): OK, Helm revision $(revision)"

log "3. A version change: push the chart under a new version and move ref.tag"
old_chart="$(k -n "$NS" get "$OCI" "${KEELSON[@]}" -o jsonpath='{.items[*].metadata.name}')"
old_tag="$(k -n "$NS" get "$OCI" "$PARENT" -o jsonpath='{.spec.ref.tag}')"
access_objects "$W/access" >/dev/null
e2e_registry_push
[[ "$E2E_CHART_VERSION" != "$old_tag" ]] || fail "the new chart version is the old one, $old_tag"
rev="$(revision)"
k -n "$NS" patch "$OCI" "$PARENT" --type merge --field-manager=keelson-e2e -p "{\"spec\":{\"ref\":{\"tag\":\"$E2E_CHART_VERSION\"}}}" >/dev/null \
  || fail "could not move ref.tag of the OCIRepository $PARENT"
# The HelmRelease itself does not change, so it is Ready all the time, for the old chart. Wait for the
# Helm action, and until the newest entry of status.history names the pushed version.
chart_version() {
  k -n "$NS" get "$HR" "$PARENT" -o json | py -c 'import json, sys
hist = (json.load(sys.stdin).get("status") or {}).get("history") or [{}]
print(max(hist, key=lambda h: h.get("version", 0)).get("chartVersion", ""))'
}
# shellcheck disable=SC2329  # wait_until calls it
moved() { [[ "$(revision)" == "$(( rev + 1 ))" && "$(chart_version)" == "$E2E_CHART_VERSION+"* ]]; }
wait_until 600 "step 3: a Helm upgrade after ref.tag moved from $old_tag to $E2E_CHART_VERSION" moved
upgraded "$rev" "step 3"
wait_until 300 "step 3: the old chart source $old_chart is gone" no_object "$OCI" "$old_chart"
# Step 1 again: the new version has a "+<digest>", the new chart source has none, and every component release uses it.
owned="$(ownership)" || fail "step 3: ownership does not hold for the new version"
printf '%s\n' "$owned"
grep -qF "deployed chart $E2E_CHART_VERSION+" <<<"$owned" || fail "step 3: the HelmRelease does not report chart $E2E_CHART_VERSION"
diff "$W/access" <(uids "$W/access") || fail "step 3: an access object was lost or replaced by the version change"
track "after the version change"
log "helmrelease step 3 (version change): OK, $old_chart was replaced"

log "4. The engine-change guard: a stand-in Keelson Application, then a values change that adds profile $P3"
want="ArgoCD already manages Keelson in this cluster (Application guard-check in namespace $GUARD_NS)"
[[ -z "$(k get crd "$CRD" --ignore-not-found -o name)" ]] || fail "CRD $CRD exists: this step needs a cluster without ArgoCD"
[[ -z "$(k get namespace "$GUARD_NS" --ignore-not-found -o name)" ]] || fail "namespace $GUARD_NS exists: this step makes and deletes it"
touch "$W/stub"
k apply -f - >/dev/null <<YAML
apiVersion: apiextensions.k8s.io/v1
kind: CustomResourceDefinition
metadata: {name: $CRD}
spec:
  group: argoproj.io
  scope: Namespaced
  names: {kind: Application, listKind: ApplicationList, plural: applications, singular: application}
  versions:
    - {name: v1alpha1, served: true, storage: true, schema: {openAPIV3Schema: {type: object, x-kubernetes-preserve-unknown-fields: true}}}
YAML
k wait --for=condition=Established "crd/$CRD" --timeout=60s >/dev/null
k create namespace "$GUARD_NS" >/dev/null
printf 'apiVersion: argoproj.io/v1alpha1\nkind: Application\nmetadata: {name: guard-check, namespace: %s, labels: {app.kubernetes.io/part-of: keelson}}\n' "$GUARD_NS" | k apply -f - >/dev/null
rev="$(revision)"
generations >"$W/generations"
gone profiles.kubeflow.org "" "$P3"
set_profiles p1 p2 p3
# shellcheck disable=SC2329  # wait_until calls it
refused() { [[ "$(engine_status "$PARENT" | awk '{print $3}')" != ready ]] && conditions | grep -qF "$want"; }
wait_until 600 "step 4: the HelmRelease is not Ready and shows the guard's message. Do not retry: this is a safety gap, report it" refused
conditions | grep -F "$want"
# A retry must be refused too: wait longer than retryInterval (1m), until helm-controller counts one more failed try.
# With the RetryOnFailure strategy the count is status.failures; status.upgradeFailures stays unset.
failures() { k -n "$NS" get "$HR" "$PARENT" -o jsonpath='{.status.failures}'; }
failed="$(failures)"; failed="${failed:-0}"
# shellcheck disable=SC2329  # wait_until calls it
retried() { local now; now="$(failures)" && (( ${now:-0} > failed )) && refused; }
wait_until 300 "step 4: one more refused try after the first (status.failures is $failed), with the stand-in Application still there. Do not retry: report it" retried
log "  status.failures went from $failed to $(failures): a retry was refused too"
[[ "$(revision)" == "$rev" ]] || fail "step 4: the Helm revision moved from $rev to $(revision) while the guard refused. Do not retry: report it"
diff "$W/generations" <(generations) || fail "step 4: a Keelson Flux object changed while the guard refused (diff above). Do not retry: report it"
gone profiles.kubeflow.org "" "$P3"
# No track here: it would start to follow the stand-in CRD and namespace. The next one compares with the state before them.
log "  refused: Helm revision $rev and the $(grep -c . "$W/generations") Keelson Flux objects are unchanged, Profile $P3 does not exist"
k delete namespace "$GUARD_NS" --timeout=60s >/dev/null; k delete crd "$CRD" --timeout=60s >/dev/null
rm "$W/stub"
upgraded "$rev" "step 4, after the stand-in is gone"
present profiles.kubeflow.org "" "$P3"
track "after the refused change landed"
log "helmrelease step 4 (engine-change guard): OK"

log "6. Detach and adopt: suspend the HelmRelease and delete it, then apply it again, without profile $P2 in spec.values"
# The release that is adopted has three profiles in its values. The HelmRelease that adopts it names two.
# So the step also shows which values count after an adoption: spec.values only.
py -c 'import json, sys
o = json.load(open(sys.argv[1]))
o["spec"].pop("suspend", None)
o["spec"]["values"]["profiles"] = [p for p in o["spec"]["values"]["profiles"] if p["name"] != sys.argv[2]]
json.dump({"apiVersion": o["apiVersion"], "kind": o["kind"], "spec": o["spec"],
           "metadata": {"name": o["metadata"]["name"], "namespace": o["metadata"]["namespace"]}}, sys.stdout)' \
  <(k -n "$NS" get "$HR" "$PARENT" -o json) "$P2" >"$W/parent-again.json" || fail "could not save the HelmRelease $PARENT"
helm get values "$PARENT" -n "$NS" -o json >"$W/values-detached.json" || fail "could not read the values of the Helm release"
rev="$(revision)"
generations >"$W/generations"
access_objects "$W/access" >/dev/null
(( $(grep -c . "$W/generations") > 0 )) || fail "step 6: no Keelson Flux object before the step"
k -n "$NS" patch "$HR" "$PARENT" --type merge --field-manager=keelson-e2e -p '{"spec":{"suspend":true}}' >/dev/null
k -n "$NS" delete "$HR" "$PARENT" --timeout=180s >/dev/null || fail "step 6: could not delete the suspended HelmRelease"
sleep 60   # an uninstall would show by now
[[ "$(revision)" == "$rev" ]] || fail "step 6: the Helm release is not at revision $rev after its HelmRelease was deleted"
diff "$W/generations" <(generations) || fail "step 6: a Keelson Flux object changed or went with the suspended HelmRelease (diff above). Do not retry: report it"
track "after the suspended HelmRelease was deleted"
log "  detached: the Helm release (revision $rev) and the $(grep -c . "$W/generations") Keelson Flux objects are still there"
k apply -f "$W/parent-again.json" >/dev/null || fail "step 6: could not apply the HelmRelease again"
engine_ready "$PARENT" 600 || { conditions; fail "step 6: the HelmRelease is not Ready 600s after it was applied again"; }
all_ready "$SETTLE"
diff <(cut -d' ' -f1,2 "$W/generations") <(generations | cut -d' ' -f1,2) || fail "step 6: a Keelson Flux object was replaced by the adoption (diff above). Do not retry: report it"
# The values of the adopted release are spec.values, and nothing of the values it had before.
helm get values "$PARENT" -n "$NS" -o json >"$W/values-adopted.json" || fail "could not read the values of the Helm release"
py -c 'import json, sys
before, after, spec = (json.load(open(f)) for f in sys.argv[1:4])
names = lambda v: [p["name"] for p in v.get("profiles") or []]
print(f"  profiles in the values of the Helm release: {names(before)} before, {names(after)} after the adoption")
if after != spec["spec"]["values"] or names(before) == names(after):
    sys.exit("the values of the adopted release are not exactly spec.values of the HelmRelease, or the step changed nothing")' \
  "$W/values-detached.json" "$W/values-adopted.json" "$W/parent-again.json" || fail "step 6: the adopted release does not use spec.values only"
# So the access objects of the profile that left spec.values are gone, as after any values change. The rest is not replaced.
while read -r r n name _; do if [[ "$n" == "$P2" ]]; then gone "$r" "$n" "$name"; fi; done <"$W/access"
grep -q " $P2 " "$W/access" || fail "step 6: profile $P2 had no access object before the step"
diff <(grep -v " $P2 " "$W/access") <(uids <(grep -v " $P2 " "$W/access")) || fail "step 6: an access object of a profile that stays was lost or replaced by the adoption"
present profiles.kubeflow.org "" "$P2"
ownership
track "after the HelmRelease adopted the release"
log "helmrelease step 6 (detach and adopt): OK, Helm revision $rev before, $(revision) after the adoption"

log "7. Removal: delete the HelmRelease, not suspended"
access_objects "$W/access"
access="$(grep -vc ' -$' "$W/access" || true)"
(( access > 0 )) || fail "step 7: no access object before the removal: the step would prove nothing"
track "before the removal"
t0=$SECONDS
k -n "$NS" delete "$HR" "$PARENT" --timeout=600s >/dev/null \
  || fail "step 7: the HelmRelease was not deleted in 10 minutes: the uninstall hangs. Do not retry: report it"
wait_until 300 "step 7: the Keelson Flux objects are gone" no_object "$OWNED" "${KEELSON[@]}"
no_object secrets -l "owner=helm,name=$RELEASE" || fail "step 7: the HelmRelease is gone, but the record of the Helm release is not: no uninstall ran"
removed=$(( SECONDS - t0 ))
sleep 60   # a deletion that follows the uninstall would show by now
track "after the removal"
kept="$(py -c 'import json, sys; print(len(json.load(open(sys.argv[1]))["objects"]))' "$W/state.json")"
(( kept > 0 )) || fail "step 7: no kept object was tracked: the step would prove nothing"
while read -r r n name _; do gone "$r" "$n" "$name"; done <"$W/access"
for p in "$P1" "$P2" "$P3"; do present profiles.kubeflow.org "" "$p"; present namespaces "" "$p"; done
log "helmrelease step 7 (removal): OK after ${removed}s. $kept workload and data objects kept, 0 lost or replaced; $access access objects deleted; 3 Profiles and their namespaces stay"
log "helmrelease ($PARENT in $NS): OK"
