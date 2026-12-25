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
# Usage: E2E_ENGINE=flux tests/e2e/flux/60-helmrelease.sh  (after `E2E_INSTALL=helmrelease make e2e MODULES=profiles`)
set -euo pipefail
# shellcheck source=tests/e2e/lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/../lib.sh"

NS="$(engine_namespace)"
PARENT=keelson
HR=helmreleases.helm.toolkit.fluxcd.io
OCI=ocirepositories.source.toolkit.fluxcd.io
OWNED="gitrepositories.source.toolkit.fluxcd.io,$OCI,kustomizations.kustomize.toolkit.fluxcd.io,$HR"
k() { kubectl --request-timeout=60s -n "$NS" "$@"; }
W="$(mktemp -d)"   # the objects as files: together they are too long for an argument list
# shellcheck disable=SC2016  # expanded at exit, on purpose
on_exit 'rm -rf "$W"'

# OWNERSHIP_PY <namespace> <name> <directory>: step 1, on parent.json (the HelmRelease), sources.json (the
# OCIRepositories), owned.json (the Keelson Flux objects) and values.json (of the Helm release). Prints two lines, or every problem and exit code 1. tests/e2e/test_flux_check_parts.py runs it offline.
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

# 1. Ownership.
status="$(helm status "$PARENT" -n "$NS" -o json | py -c 'import json, sys; print(json.load(sys.stdin)["info"]["status"])')" \
  || fail "could not read the Helm release $PARENT in namespace $NS"
[[ "$status" == deployed ]] || fail "the Helm release $PARENT is '$status', want deployed"
[[ "$(engine_status "$PARENT" | awk '{print $3}')" == ready ]] || fail "the HelmRelease $PARENT is not Ready: $(engine_status "$PARENT" 2>&1)"

k get "$HR" "$PARENT" -o json >"$W/parent.json" || fail "could not read the HelmRelease $PARENT"
k get "$OCI" -o json >"$W/sources.json" || fail "could not read the OCIRepositories in $NS"
k get "$OWNED" -l app.kubernetes.io/part-of=keelson -o json >"$W/owned.json" || fail "could not read the Keelson Flux objects in $NS"
helm get values "$PARENT" -n "$NS" -o json >"$W/values.json" || fail "could not read the values of the Helm release $PARENT"
py -c "$OWNERSHIP_PY" "$NS" "$PARENT" "$W" || fail "step 1 (ownership) failed, see above"
log "helmrelease step 1 (ownership): OK"
