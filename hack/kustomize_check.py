#!/usr/bin/env python3
"""Build every patched module offline, the way ArgoCD does.

For each rendered Application with inline `spec.source.kustomize.patches`, with
`spec.source.kustomize.namespace` or with `spec.ignoreDifferences`, set the namespace and add the
patches to the upstream path's kustomization (from .cache/upstream/<tag>) and run
`kustomize build`. Fails when a patch does not apply, or applies but changes
nothing (for example, a target that matches no resource).

ignoreDifferences guard: each entry must name a resource (group, kind, name) in the
unpatched upstream build. An upstream rename then fails here instead of silently
disabling the rule. A `/rules` entry on a ClusterRole also needs `aggregationRule`.

Flux pointer guard (#387, ADR 0012 point 5): Flux ignores fields by JSON pointer only. For each module
file with `flux.ignore` or a `jsonPointers` entry in ignoreDifferences, the unpatched build has each target
exactly once, and each pointer resolves there or is listed in `injected` (upstream ships no such key; a
controller adds it). An `injected` pointer that does resolve is stale and fails. A `/webhooks/0/` target has
exactly one webhook. A run that checks no pointer is an error.

Dex drift guard: when a patch replaces the Dex config.yaml, every key except
DEX_MANAGED (and staticPasswords, when kept; issuer, with connectors) must equal upstream's at
the tag, so an upstream bump that changes them fails here instead of being silently overwritten.

KServe ingress guard (#164): when a patch changes the `ingress` JSON of ConfigMap
inferenceservice-config, it must keep upstream's key set and every value except
KSERVE_INGRESS_MANAGED, so an upstream bump that changes a key fails here
(update keelson.kserve.upstreamIngress).

Dex issuer guard (#257): every connector redirectURI must be the Dex issuer + /callback, and
the dex-jwt RequestAuthentication and oauth2-proxy must expect the issuer that Dex signs with.

Kind issuer guard: the namespace RequestAuthentication for profiles with groups (#66)
lists keelson.profiles.kindServiceAccountIssuers. Their issuer and jwksUri must equal the
jwtRules of RequestAuthentication m2m-token-issuer in upstream's m2m-dex-and-kind overlay.

Local gateway JWT guard (#172): in the unpatched build of upstream's cluster-local-gateway
overlays/m2m-auth, every jwtRule of RequestAuthentication cluster-local-gateway-jwt, minus issuer
and jwksUri, equals keelson.clusterLocalGateway.jwtRule (the jwtRules patch restates those fields),
and the (issuer, jwksUri) pairs equal keelson.profiles.kindServiceAccountIssuers.

Also checks every restated upstream file (charts/keelson/restated/, see
RESTATED) against the upstream file at upstream.manifestsRef. Drift fails.

KFP config guard (#220): restated/kfp-apiserver-config.yaml must equal kubeflow/pipelines
config.json at the appVersion in pipeline-install-config (reference copy from `make upstream-cache`
in .cache/upstream/<tag>/.kfp/<appVersion>/; missing or empty fails), minus the left-out
keys. Each left-out key needs its replacement in the built overlay: OBJECTSTORECONFIG_* on
ml-pipeline-api-server, and CACHE_IMAGE on cache-server from pipeline-install-config/cacheImage.
ml-pipeline-api-server must have no command, no args and no mount at /config.

Root Sidecar guard (#220): the build of the istio module's source.path has a Sidecar istio-system/default
without a workloadSelector, whose spec is exactly {egress: [{hosts: <restated/istio-default-sidecar-egress.yaml>}]};
no upstream Sidecar in kubeflow (istio and pipelines builds) has no workloadSelector, or selects a subset of
the built Deployment ml-pipeline's pod labels; and in the pipelines build Deployment ml-pipeline exists, and only
it has pod label app: ml-pipeline, with serviceAccountName ml-pipeline.

External MySQL guard (#39): with database.mode external, the patched pipelines build must have
no bundled MySQL object and no reference to upstream's mysql-secret.

Hub catalog guard (#162): the unpatched model-catalog build has exactly one init container on
Deployment/model-catalog-server, perf-data-init. The patched build has no init container and no
--performance-metrics arg.

Hub external database guard (#169): with hub.<module>.database.mode external, exactly the bundled
PostgreSQL objects are gone, nothing names them, PGUSER and PGPASSWORD come from a secretKeyRef, and
the registry DSN has no credentials and the sidecar port exclusion's port. The unpatched server's
database wiring must be what the patch expects, so a bump that changes it fails here.

KServe ART guard (#223): the unpatched kserve build's ConfigMap/inferenceservice-config `explainers`
parses to exactly upstream's {art: {image: kserve/art-explainer, defaultImageVersion: latest}}. The
patched build's is the same with the tag of the kserve-controller image in that build. Every other key
is byte-identical except `ingress` (the KServe ingress guard, #164), and no key KServe reads (all but `_example`) still names art-explainer with latest.
It fails closed: a missing ConfigMap, key or controller image is an error, and so is a run where no
scenario built the kserve module with its patches.

Namespace guard (#162): with `spec.source.kustomize.namespace`, every namespaced object and every
ClusterRoleBinding subject in the build is in that namespace.

Flux namespace guard (#389): a Flux Kustomization sets no `targetNamespace` (ADR 0012 point 1), so nothing places
an object that has no namespace; ArgoCD puts it in the destination namespace. In the final build of every Application
of a ported module (modules/<module>.yaml has `flux:` and `source.type: kustomize`), each object without a namespace
must be of a kind in CLUSTER_KINDS. It fails closed: any other kind counts as namespaced. A run that checks no build
of a ported module is an error. hack/flux_parity.py relies on this guard.

Hub registry guard (#162): for model-registry, every VirtualService route host and DestinationRule
host is `<service>.<namespace>.svc.cluster.local` for a Service in the build, and, in any other
namespace than upstream's, no `kubeflow-user-example-com` is left anywhere.

Hub registry API guard (#173): in the final model-registry build, every rule of
AuthorizationPolicy model-registry-service that can match the ingress gateway (no `from`; a principal
that is the gateway's, `*` or in istio-system; namespace istio-system; notPrincipals or notNamespaces) has a
request.headers[kubeflow-userid] condition, and its values all start with
system:serviceaccount:<namespace>:. A missing policy is an error.

Hub registry PVC guard (#170): the unpatched model-registry build has exactly one
PersistentVolumeClaim, metadata-postgres. The final build has it with
argocd.argoproj.io/sync-options Prune=false and Delete=false (compared as a set, not as a string).
With hub.modelRegistry.database.mode external (#169) the PVC is deleted, and no patch targets it.

Untagged image guard (hard rule 3): no image in any built Application lacks a tag or a digest.
This covers every kustomize source: each distinct (path, targetRevision) that no check above
builds unpatched is built once, deduplicated across all rendered scenarios.

Unpublished image guard (#179): each module named in hack/unpublished_images.py is built (with
its patches) and its entries are checked: the workload is present, is the only user of the image
in that module, and cannot schedule. A bump that changes the image or the node affinity fails here.
Config image guard (#180): the same builds run hack/config_images.py extract(). A bump that adds,
moves or turns on an image named only in config fails here.

Keep guard (#166, #289): on every built source, the module's registry `keep` names every kind
(crds, pvcs, namespaces) of CRD, PVC or Namespace in the final build, and each kept kind is in the
unpatched build (a translation may delete a kept object); a keep-patched kind has Prune=false on every object after all patches; and
upstream sets no argocd.argoproj.io/sync-options on them.

Dashboard menu guards (#216): restated/dashboard-links.yaml must equal, as parsed JSON, data.links of
ConfigMap dashboard-config in the unpatched build of the dashboard module's source.path. Every relative
menu link (section items included) and quick link in that value starts with a prefix in
keelson.dashboard.menuOwners (templates/_translate_dashboard.tpl), every prefix is used, and every
module it names has a file in modules/. A bump that adds, moves or drops a menu entry fails here.

Upstream names guard: every upstream object that a Keelson template refers to by name
(see UPSTREAM_REFS) must still exist in its upstream directory at upstream.manifestsRef.

Flux scenarios (#381): this tool builds ArgoCD Applications only. A golden scenario with a `twin` file is a
Flux scenario; the file names the ArgoCD scenario that covers it, and the tool skips it. A Flux object or
`gitops.engine: flux` in any other scenario is an error, and so is a run that builds no scenario.

Usage:
  hack/kustomize_check.py --rendered <file-or-dir> [--cache .cache/upstream] [--golden tests/golden]
The kustomize binary ($KUSTOMIZE, default `kustomize`) must match the version
upstream pins in tests/kustomize_install.sh at the tag.
"""
import argparse
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import config_images  # noqa: E402
import kustomize_run  # noqa: E402
import unpublished_images  # noqa: E402

KUSTOMIZE = os.environ.get("KUSTOMIZE", "kustomize")
PARSED = {}  # text -> parsed documents; each build output is checked several times (#166)


def load_all(text: str):
    """yaml.safe_load_all with libyaml when present, cached by text. Callers must not change the result."""
    if text not in PARSED:
        PARSED[text] = list(yaml.load_all(text, Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader)))
    return PARSED[text]


KFILES = ("kustomization.yaml", "kustomization.yml", "Kustomization")
DEX_MANAGED = {"connectors", "enablePasswordDB", "staticPasswords"}  # keys Keelson may change
KSERVE_INGRESS_MANAGED = {"ingressDomain", "urlScheme"}  # keys Keelson may change (#164)
UNPUBLISHED_MODULES = {e["module"] for e in unpublished_images.UNPUBLISHED.values()}
GUARDED_MODULES = UNPUBLISHED_MODULES | set(config_images.CONFIG_IMAGES)

# Modules that wrap an upstream path with extra objects and delete the rest:
# after all patches, only these kinds may remain (#14). Catches new upstream objects at bump time.
ONLY_KINDS = {"workspace-kinds": {"WorkspaceKind"}}
# The values.schema.json enum for workspaces.kinds must name exactly the WorkspaceKinds upstream ships.
SCHEMA = pathlib.Path(__file__).resolve().parents[1] / "charts/keelson/values.schema.json"


TEMPLATE = SCHEMA.parent / "templates/_translate_workspaceKinds.tpl"


def schema_kinds():
    return set(json.loads(SCHEMA.read_text())["properties"]["workspaces"]["properties"]["kinds"]["items"]["enum"])


def template_kinds():
    """Names in the keelson.workspaceKinds.all define (Helm can't read the schema, so it keeps a copy)."""
    m = re.search(r'define "keelson\.workspaceKinds\.all" -}}\n(.*?)\{\{- end', TEMPLATE.read_text(), re.S)
    return {line.strip()[2:] for line in m.group(1).splitlines() if line.strip().startswith("- ")} if m else set()


# Chart data file → the upstream file it restates. Both must parse to the same YAML.
RESTATED = {
    "restated/profile-namespace-labels.yaml":
        "applications/dashboard/upstream/profile-controller/overlays/kubeflow-pss/namespace-labels-kubeflow-pss.yaml",
}


# Upstream objects that Keelson templates name: (upstream dir, kind, name) -> the template that uses it.
UPSTREAM_REFS = {
    ("common/cert-manager/overlays/kubeflow", "ClusterIssuer", "kubeflow-self-signing-issuer"):
        "templates/components/tls.yaml",
    ("common/istio/kubeflow-istio-resources/base", "Gateway", "kubeflow-gateway"):
        "templates/components/mlflow.yaml",
}


def check_upstream_refs(upstream: pathlib.Path):
    """Errors for each UPSTREAM_REFS object that is not in its upstream directory at the pinned tag."""
    errors = []
    for (path, kind, name), user in UPSTREAM_REFS.items():
        d = upstream / path
        found = False
        for f in sorted(d.glob("*.yaml")) if d.is_dir() else []:
            for doc in yaml.safe_load_all(f.read_text()):
                if isinstance(doc, dict) and doc.get("kind") == kind and (doc.get("metadata") or {}).get("name") == name:
                    found = True
        if not found:
            errors.append(f"{user}: uses upstream {kind}/{name}, which is not in {path} at {upstream.name}")
    return errors


def _diff(a, b, path=""):
    """Paths (a.b[2].c) where two parsed YAML/JSON values differ; works for nested dicts and lists."""
    if isinstance(a, dict) and isinstance(b, dict):
        return [p for k in sorted(a.keys() | b.keys(), key=str)
                for p in _diff(a.get(k, ...), b.get(k, ...), f"{path}.{k}" if path else str(k))]
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        return [p for i, (x, y) in enumerate(zip(a, b)) for p in _diff(x, y, f"{path}[{i}]")]
    return [] if a == b else [path or "(root)"]


def check_restated(chart: pathlib.Path, upstream: pathlib.Path):
    """Errors for each restated file that differs from upstream at the pinned tag."""
    errors = []
    for ours, theirs in RESTATED.items():
        want = upstream / theirs
        if not want.is_file():
            errors.append(f"{chart / ours}: upstream file {theirs} is missing at {upstream.name}")
            continue
        a = yaml.safe_load((chart / ours).read_text())
        b = yaml.safe_load(want.read_text())
        if a != b:
            diff = _diff(a, b)
            errors.append(f"{chart / ours}: drift from upstream {theirs} at {upstream.name}: {diff}")
    return errors


# The KFP API server config.json (#220). Its upstream is kubeflow/pipelines, not kubeflow/manifests:
# `make upstream-cache` puts a reference copy at .cache/upstream/<tag>/.kfp/<appVersion>/<KFP_CONFIG_JSON>.
# The copy is for this check only; no template reads it.
RESTATED_KFP = "restated/kfp-apiserver-config.yaml"
KFP_CONFIG_JSON = "backend/src/apiserver/config/config.json"   # also in the Makefile
KFP_PATH = "applications/pipeline/overlays"   # source.path in modules/pipelines.yaml
KFP_API_DEPLOYMENT, KFP_API_CONTAINER = "ml-pipeline", "ml-pipeline-api-server"
# Left-out key -> the environment variable that must be on ml-pipeline-api-server instead.
KFP_LEFT_OUT_ENV = {"ObjectStoreConfig.AccessKey": "OBJECTSTORECONFIG_ACCESSKEY",
                    "ObjectStoreConfig.SecretAccessKey": "OBJECTSTORECONFIG_SECRETACCESSKEY"}
# Left-out key that the API server does not read: cache-server must set it from this ConfigMap key.
KFP_LEFT_OUT_CACHE = ("CACHE_IMAGE", "cache-server", "pipeline-install-config", "cacheImage")


def _flat(d, prefix=""):
    out = {}
    for k, v in (d or {}).items():
        if isinstance(v, dict) and v:
            out.update(_flat(v, f"{prefix}{k}."))
        else:
            out[f"{prefix}{k}"] = v
    return out


def check_restated_kfp(chart: pathlib.Path, upstream: pathlib.Path, built: str):
    """Errors for the re-stated KFP config.json against the reference copy and the built pipelines overlay."""
    import json
    docs = [d for d in yaml.safe_load_all(built) if isinstance(d, dict)]
    obj = {(d.get("kind"), (d.get("metadata") or {}).get("name")): d for d in docs}
    ver = ((obj.get(("ConfigMap", "pipeline-install-config")) or {}).get("data") or {}).get("appVersion")
    if not ver:
        return [f"{KFP_PATH}: ConfigMap pipeline-install-config has no appVersion at {upstream.name}"]
    ref = upstream / ".kfp" / str(ver) / KFP_CONFIG_JSON
    if not ref.is_file() or not ref.read_text().strip():
        # make upstream-cache reads appVersion from the base install config, this check from the built overlay.
        have = sorted(d.name for d in (upstream / ".kfp").glob("*") if d.is_dir())
        return [f"{ref}: KFP reference config.json is missing or empty; run 'make upstream-cache' "
                f"(the built overlay says appVersion {ver}; .kfp has: {', '.join(have) or 'nothing'}; if they differ "
                f"after a rerun, an overlay patches appVersion and the Makefile must read it from the build)"]
    ours, theirs = _flat(yaml.safe_load((chart / RESTATED_KFP).read_text())), _flat(json.loads(ref.read_text()))
    errors, where = [], chart / RESTATED_KFP
    for key in [*KFP_LEFT_OUT_ENV, KFP_LEFT_OUT_CACHE[0]]:
        if key in ours:
            errors.append(f"{where}: {key} must be left out")
        if key not in theirs:
            errors.append(f"{where}: left-out key {key} is no longer in upstream config.json {ver}; update the header")
        theirs.pop(key, None)
    if ours != theirs:
        diff = sorted(k for k in ours.keys() | theirs.keys() if ours.get(k, ...) != theirs.get(k, ...))
        errors.append(f"{where}: drift from kubeflow/pipelines config.json at {ver}: {diff}")
    containers = {(n, c.get("name")): c for (k, n), d in obj.items() if k == "Deployment" for c in _containers(d)}
    api = containers.get((KFP_API_DEPLOYMENT, KFP_API_CONTAINER))
    if api is None:
        return errors + [f"{KFP_PATH}: no container {KFP_API_CONTAINER} in Deployment {KFP_API_DEPLOYMENT}"]
    if api.get("command") or api.get("args"):
        errors.append(f"{KFP_PATH}: {KFP_API_CONTAINER} has command or args; a /config/config.json mount may be ignored")
    for m in api.get("volumeMounts") or []:
        if m.get("mountPath", "").rstrip("/") == "/config" or m.get("mountPath", "").startswith("/config/"):
            errors.append(f"{KFP_PATH}: {KFP_API_CONTAINER} already mounts {m['mountPath']}")
    # From a Secret only: a literal value would put the credential back in plain text.
    env = {e.get("name") for e in api.get("env") or [] if "secretKeyRef" in (e.get("valueFrom") or {})}
    for key, var in KFP_LEFT_OUT_ENV.items():
        if var not in env:
            errors.append(f"{where}: {key} is left out, but {KFP_API_CONTAINER} has no {var} from a Secret")
    key, dep, cm, cm_key = KFP_LEFT_OUT_CACHE
    want = {"configMapKeyRef": {"name": cm, "key": cm_key}}
    if not any(e.get("name") == key and e.get("valueFrom") == want
               for (n, _), c in containers.items() if n == dep for e in c.get("env") or []):
        errors.append(f"{where}: {key} is left out, but Deployment {dep} does not set it from {cm}/{cm_key}")
    return errors


# Istio's root Sidecar (#220 amendments 24, 25): its egress hosts are re-stated for the Keelson Sidecar
# keelson-ml-pipeline-mlflow (templates/_translate_mlflow.tpl), which replaces it for app: ml-pipeline.
RESTATED_SIDECAR = "restated/istio-default-sidecar-egress.yaml"
ML_PIPELINE = ("ml-pipeline", "ml-pipeline")   # (pod label app, serviceAccountName) of Deployment ml-pipeline


def _pod_templates(d):
    """(labels, pod spec) of each pod template in d: workloads, CronJob and bare Pods."""
    spec = d.get("spec") or {}
    tpl = ((spec.get("jobTemplate") or {}).get("spec") or spec).get("template")
    if d.get("kind") == "Pod":
        tpl = d
    return [((tpl.get("metadata") or {}).get("labels") or {}, tpl.get("spec") or {})] if isinstance(tpl, dict) else []


def _nsname(d):
    m = d.get("metadata") or {}
    return m.get("namespace"), m.get("name")


def check_sidecar_egress(chart: pathlib.Path, istio_built: str, kfp_built: str, istio_path: str):
    """Errors when the re-stated root Sidecar egress, or the ml-pipeline facts the Keelson Sidecar relies on, drift."""
    f, errors = chart / RESTATED_SIDECAR, []
    ours = (yaml.safe_load(f.read_text()) or {}).get("hosts") if f.is_file() else None
    if not ours:
        errors.append(f"{f}: missing or has no hosts")
    istio, kfp = _docs(istio_built), _docs(kfp_built)
    sidecars = [d for d in istio + kfp if d.get("kind") == "Sidecar"]
    root = [d for d in sidecars if _nsname(d) == ("istio-system", "default")
            and "workloadSelector" not in (d.get("spec") or {})]
    if not root:
        errors.append(f"{istio_path}: no Sidecar istio-system/default without a workloadSelector; the Keelson Sidecar "
                      "keelson-ml-pipeline-mlflow may no longer be needed (#220)")
    elif ours and root[0].get("spec") != {"egress": [{"hosts": ours}]}:
        errors.append(f"{f}: drift from Sidecar istio-system/default in {istio_path}: spec is {root[0].get('spec')}")
    api = [p for d in kfp if d.get("kind") == "Deployment" and _nsname(d)[1] == KFP_API_DEPLOYMENT
           for p in _pod_templates(d)]
    if not api:
        errors.append(f"{KFP_PATH}: Deployment {KFP_API_DEPLOYMENT} not found (#220 Sidecar, policy)")
    pod_labels = api[0][0].items() if api else {}.items()
    # (c) Istio leaves two selector Sidecars on one workload undefined, so flag any that selects a non-empty subset
    # of ml-pipeline's pod labels, as built. A Sidecar without a selector in kubeflow does not clash: Keelson's,
    # with a selector, takes precedence for ml-pipeline. But it, not istio-system/default, would then be what
    # ml-pipeline had before, so the re-stated hosts would be the wrong copy. Istio ignores the name, so flag any.
    for d in sidecars:
        ns, name = _nsname(d)
        spec = d.get("spec") or {}
        sel = (spec.get("workloadSelector") or {}).get("labels") or {}
        if ns != "kubeflow" or name == "keelson-ml-pipeline-mlflow":
            continue
        if "workloadSelector" not in spec:
            errors.append(f"upstream Sidecar kubeflow/{name} without a workloadSelector; restated hosts are from "
                          "istio-system/default (#220)")
        elif sel and sel.items() <= pod_labels:
            errors.append(f"upstream Sidecar kubeflow/{name} selects Deployment {KFP_API_DEPLOYMENT} ({sel}); two "
                          "Sidecars on one workload are undefined in Istio (#220)")
    for d in kfp:
        for labels, pod in _pod_templates(d):
            if d.get("kind") == "Deployment" and _nsname(d)[1] == KFP_API_DEPLOYMENT:
                if (labels.get("app"), pod.get("serviceAccountName")) != ML_PIPELINE:
                    errors.append(f"{KFP_PATH}: Deployment {KFP_API_DEPLOYMENT} no longer has pod label app: "
                                  f"{ML_PIPELINE[0]} and serviceAccountName {ML_PIPELINE[1]} (#220 Sidecar, policy)")
            elif labels.get("app") == ML_PIPELINE[0]:
                errors.append(f"{KFP_PATH}: {d.get('kind')}/{_nsname(d)[1]} also has pod label app: {ML_PIPELINE[0]}; "
                              "the Keelson Sidecar would select it")
    return errors


# Central dashboard menu (#216): upstream's `links` JSON, re-stated, and the module that serves each relative link.
RESTATED_DASHBOARD = "restated/dashboard-links.yaml"
DASHBOARD_TEMPLATE = "templates/_translate_dashboard.tpl"


def relative_menu_links(links):
    """Relative links of menu entries (section items included) and quick links in a parsed `links` value.
    A link with no URL scheme is relative, also without a leading `/` (`katib/`), so the owner guard sees it."""
    items = [i for e in links.get("menuLinks") or []
             for i in ((e.get("items") or []) if e.get("type") == "section" else [e])]
    return [e["link"] for e in items + (links.get("quickLinks") or [])
            if e.get("link") and not re.match(r"^([A-Za-z][A-Za-z0-9+.-]*:|//)", str(e["link"]))]


def check_dashboard_menu(chart: pathlib.Path, built: str, path: str):
    """Errors when the re-stated menu drifts from the build's (parsed JSON), or a menu owner is missing or wrong."""
    cms = [d for d in _docs(built) if d.get("kind") == "ConfigMap" and _nsname(d)[1] == "dashboard-config"]
    raw = (cms[0].get("data") or {}).get("links") if len(cms) == 1 else None
    if raw is None:
        return [f"{path}: want one ConfigMap dashboard-config with data key links, found {len(cms)} ConfigMap(s) (#216)"]
    f, where, theirs = chart / RESTATED_DASHBOARD, chart / DASHBOARD_TEMPLATE, json.loads(raw)
    try:
        ours = json.loads((yaml.safe_load(f.read_text()) or {})["links"])
    except (OSError, KeyError, TypeError, ValueError) as e:
        return [f"{f}: missing, or has no `links` JSON: {e!r}"]
    diff = _diff(ours, theirs)
    errors = [f"{f}: drift from data.links of ConfigMap dashboard-config in {path}: {diff}"] if diff else []
    m = re.search(r'define "keelson\.dashboard\.menuOwners" -}}\n(.*?)\{\{- end', where.read_text(), re.S)
    owners, rel = (yaml.safe_load(m.group(1)) or {}) if m else {}, relative_menu_links(theirs)
    errors += [f"{where}: no keelson.dashboard.menuOwners map"] if not owners else []
    errors += [f"{where}: upstream menu link {x} in {path} has no prefix in keelson.dashboard.menuOwners"
               for x in rel if not any(x.startswith(p) for p in owners)]
    errors += [f"{where}: menuOwners prefix {p} matches no upstream menu link in {path}"
               for p in owners if not any(x.startswith(p) for x in rel)]
    return errors + [f"{where}: menuOwners prefix {p} names module {mod}, which is not in modules/"
                     for p, mod in owners.items() if not (chart / "modules" / f"{mod}.yaml").is_file()]


PROFILES_TEMPLATE = SCHEMA.parent / "templates/_translate_profiles.tpl"
KIND_M2M_OVERLAY = "common/oauth2-proxy/overlays/m2m-dex-and-kind"


def kind_sa_issuers(text: str):
    """The (issuer, jwksUri) pairs in the keelson.profiles.kindServiceAccountIssuers define."""
    m = re.search(r'define "keelson\.profiles\.kindServiceAccountIssuers" -}}\n(.*?)\{\{- end', text, re.S)
    return [(r.get("issuer"), r.get("jwksUri")) for r in (yaml.safe_load(m.group(1)) or [])] if m else []


def jwt_rules(built: str, name: str):
    """The jwtRules of RequestAuthentication <name> in a build, or None when there is none."""
    for d in yaml.safe_load_all(built):
        if isinstance(d, dict) and d.get("kind") == "RequestAuthentication" \
                and d.get("metadata", {}).get("name") == name:
            return d.get("spec", {}).get("jwtRules") or []
    return None


def m2m_issuers(built: str, name: str = "m2m-token-issuer"):
    """The (issuer, jwksUri) pairs of RequestAuthentication <name> in a build."""
    rules = jwt_rules(built, name)
    return None if rules is None else [(r.get("issuer"), r.get("jwksUri")) for r in rules]


def check_kind_sa_issuers(ours, built: str):
    theirs = m2m_issuers(built)
    if theirs is None:
        return [f"{KIND_M2M_OVERLAY}: no RequestAuthentication m2m-token-issuer (update keelson.profiles.kindServiceAccountIssuers)"]
    if not ours:
        return [f"{PROFILES_TEMPLATE.name}: no keelson.profiles.kindServiceAccountIssuers define"]
    if ours != theirs:
        return [f"{PROFILES_TEMPLATE.name}: kindServiceAccountIssuers {ours} differ from upstream "
                f"{KIND_M2M_OVERLAY} m2m-token-issuer jwtRules {theirs}"]
    return []


CLG_TEMPLATE = SCHEMA.parent / "templates/_translate_clusterLocalGateway.tpl"
CLG_M2M_OVERLAY = "common/istio/cluster-local-gateway/overlays/m2m-auth"
CLG_JWT = "cluster-local-gateway-jwt"


def clg_jwt_rule(text: str):
    """The map in the keelson.clusterLocalGateway.jwtRule define, or None."""
    m = re.search(r'define "keelson\.clusterLocalGateway\.jwtRule" -}}\n(.*?)\{\{- end', text, re.S)
    return yaml.safe_load(m.group(1)) if m else None


def check_clg_jwt(ours, kind_issuers, built: str):
    """Local gateway JWT guard (#172); see the module docstring."""
    rules = jwt_rules(built, CLG_JWT)
    if not rules:
        return [f"{CLG_M2M_OVERLAY}: no RequestAuthentication {CLG_JWT} with jwtRules (update {CLG_TEMPLATE.name})"]
    if not ours:
        return [f"{CLG_TEMPLATE.name}: no keelson.clusterLocalGateway.jwtRule define"]
    errors = []
    for i, r in enumerate(rules):
        rest = {k: v for k, v in r.items() if k not in ("issuer", "jwksUri")}
        if rest != ours:
            errors.append(f"{CLG_TEMPLATE.name}: keelson.clusterLocalGateway.jwtRule {ours} differs from upstream "
                          f"{CLG_M2M_OVERLAY} {CLG_JWT} jwtRules[{i}] {rest}")
    if (pairs := [(r.get("issuer"), r.get("jwksUri")) for r in rules]) != kind_issuers:
        errors.append(f"{CLG_M2M_OVERLAY}: {CLG_JWT} issuers {pairs} differ from "
                      f"keelson.profiles.kindServiceAccountIssuers {kind_issuers}")
    return errors


def checked_apps(rendered: pathlib.Path):
    files = sorted(rendered.glob("*.yaml")) if rendered.is_dir() else [rendered]
    for f in files:
        for doc in yaml.safe_load_all(f.read_text()):
            if not isinstance(doc, dict) or doc.get("kind") != "Application":
                continue
            src = doc.get("spec", {}).get("source", {})
            patches = (src.get("kustomize") or {}).get("patches") or []
            ignore = doc.get("spec", {}).get("ignoreDifferences") or []
            ns = (src.get("kustomize") or {}).get("namespace")
            # Only kustomize paths can be built. A Helm chart source has no `path`.
            if src.get("chart") and not src.get("path"):
                if src.get("chart") != "keelson":
                    # A third-party chart (ADR 0005): `make helm-check` renders it instead.
                    print(f"NOTE {f.name}:{doc['metadata']['name']}: chart source {src.get('repoURL')}/{src['chart']} "
                          "skipped (make helm-check renders it)")
                continue
            if (patches or ignore or ns or doc["metadata"]["name"] in GUARDED_MODULES) and src.get("path"):
                yield f"{f.name}:{doc['metadata']['name']}", src, patches, ignore


def plain_sources(rendered: pathlib.Path):
    """(path, targetRevision) -> first 'file:app' for every kustomize source with no patches and
    no kustomize namespace, deduplicated across scenarios. The untagged image guard builds each
    one that checked_apps did not already build unpatched."""
    files = sorted(rendered.glob("*.yaml")) if rendered.is_dir() else [rendered]
    out = {}
    for f in files:
        for doc in yaml.safe_load_all(f.read_text()):
            if not isinstance(doc, dict) or doc.get("kind") != "Application":
                continue
            src = doc.get("spec", {}).get("source", {})
            k = src.get("kustomize") or {}
            if src.get("path") and not k.get("patches") and not k.get("namespace"):
                out.setdefault((src["path"], str(src["targetRevision"])), f"{f.name}:{doc['metadata']['name']}")
    return out


# The upstream repo under both names (#201), as in hack/check_rules.py UPSTREAM_REPOS (a test keeps them equal).
UPSTREAM_REPO_URLS = ("https://github.com/kubeflow/manifests", "https://github.com/kubeflow/community-distribution")


def stale_render(rendered: pathlib.Path, tag: str):
    """Errors when the render is missing, or any upstream source in it has a targetRevision other
    than the pinned tag (#283). Without this, a run after a manifestsRef change checks the old
    render against the old tag and passes."""
    files = sorted(rendered.glob("*.yaml")) if rendered.is_dir() else ([rendered] if rendered.is_file() else [])
    if not files:
        return [f"{rendered}: no rendered scenarios; run 'make golden-check' first"]
    stale = {}
    for f in files:
        for doc in yaml.safe_load_all(f.read_text()):
            if not isinstance(doc, dict) or doc.get("kind") != "Application":
                continue
            src = doc.get("spec", {}).get("source", {})  # Keelson renders no multi-source (spec.sources) Application
            rev = str(src.get("targetRevision"))
            if src.get("repoURL") in UPSTREAM_REPO_URLS and rev != tag:
                stale.setdefault(rev, []).append(f"{f.name}:{doc['metadata']['name']}")
    return [f"{rendered} was rendered at {rev}, upstream.manifestsRef is {tag} ({len(apps)} source(s), "
            f"first {apps[0]}); run 'make clean golden-check' first (golden-check does not delete the render "
            "of a removed scenario)" for rev, apps in sorted(stale.items())]


FLUX_GROUP = "toolkit.fluxcd.io"  # the end of every Flux API group


def twin_error(golden: pathlib.Path, twin: str):
    """Why golden scenario `twin` can't cover a Flux scenario, or None (#381)."""
    if not twin or not (golden / twin / "expected.yaml").is_file():
        return f"twin names '{twin}', but {golden / twin / 'expected.yaml'} does not exist"
    if (golden / twin / "twin").exists():
        return f"twin names '{twin}', which is a Flux scenario too; name an ArgoCD scenario"
    if not any(isinstance(d, dict) and d.get("kind") == "Application"
               for d in load_all((golden / twin / "expected.yaml").read_text())):
        return f"twin names '{twin}', whose expected.yaml holds no ArgoCD Application, so it covers nothing"
    return None


def flux_scenarios(rendered: pathlib.Path, golden: pathlib.Path):
    """(errors, {Flux scenario: twin}) for the rendered scenarios (#381); see the module docstring.
    A skipped scenario holds no Application, so the readers of Applications need no filter."""
    errors, skipped = [], {}
    for f in sorted(rendered.glob("*.yaml")) if rendered.is_dir() else [rendered]:
        docs = [d for d in load_all(f.read_text()) if isinstance(d, dict)]
        twin_file, values = golden / f.stem / "twin", golden / f.stem / "values.yaml"
        if twin_file.is_file():
            twin = twin_file.read_text().strip()
            apps = [d["metadata"]["name"] for d in docs if d.get("kind") == "Application"]
            if problem := twin_error(golden, twin):
                errors.append(f"{f.name}: {problem}")
            elif apps:
                errors.append(f"{f.name}: has a twin file, but renders ArgoCD Application {apps[0]}, "
                              "which would go unchecked")
            else:
                skipped[f.stem] = twin
            continue
        flux = [d for d in docs if str(d.get("apiVersion")).split("/")[0].endswith(FLUX_GROUP)]
        gitops = ((yaml.safe_load(values.read_text()) or {}).get("gitops") or {}) if values.is_file() else {}
        if flux:
            errors.append(f"{f.name}: renders Flux {flux[0].get('kind')}/{(flux[0].get('metadata') or {}).get('name')}, "
                          f"which this check does not read; name an ArgoCD scenario in {twin_file}")
        elif gitops.get("engine") == "flux":
            errors.append(f"{f.name}: values set gitops.engine: flux; name an ArgoCD scenario in {twin_file}")
    return errors, skipped


def report_scenarios(tool: str, built: int, skipped: dict):
    """Print the scenario counts and each skipped Flux scenario (#381)."""
    for name, twin in sorted(skipped.items()):
        print(f"skipped {name}: covered by twin {twin}")
    print(f"{tool}: {built} scenario(s) built, {len(skipped)} skipped")


def built_scenarios(rendered: pathlib.Path):
    """Names of the rendered files with an Application that has a kustomize path (#381)."""
    files = sorted(rendered.glob("*.yaml")) if rendered.is_dir() else [rendered]
    return {f.name for f in files for d in load_all(f.read_text()) if isinstance(d, dict)
            and d.get("kind") == "Application" and ((d.get("spec") or {}).get("source") or {}).get("path")}


def unguarded(guarded):
    """Errors for each guard table row whose module no scenario built, so the guards fail closed."""
    tables = (("hack/unpublished_images.py", UNPUBLISHED_MODULES), ("hack/config_images.py", set(config_images.CONFIG_IMAGES)))
    return [f"{f}: no scenario built module {m} with its patches, so its guard did not run"
            for f, mods in tables for m in sorted(mods - guarded)]


def check_unpublished(where, built: str, errors, guarded):
    """Run the unpublished and config image guards on one module's build (with its patches)."""
    module = where.split(":")[-1]
    if module in GUARDED_MODULES:
        guarded.add(module)
        docs = list(load_all(built))
        errors += [f"{where}: {e}" for e in unpublished_images.check({module: docs}) + config_images.extract(module, docs)[1]]


BUILDS = {}  # (tree, path, patches as JSON, namespace) -> (rc, output): many scenarios share Applications


def build(tree: pathlib.Path, path: str, patches, namespace=None):
    """kustomize build of path with patches appended. `namespace` sets the kustomization's
    namespace, as ArgoCD's `kustomize edit set namespace` does for source.kustomize.namespace. Cached (#166)."""
    key = (str(tree), path, json.dumps(patches, sort_keys=True), namespace)
    if key not in BUILDS:
        BUILDS[key] = _build(tree, path, patches, namespace)
    return BUILDS[key]


def _build(tree: pathlib.Path, path: str, patches, namespace=None):
    d = tree / path
    kfile = next((d / k for k in KFILES if (d / k).exists()), None)
    if kfile is None:
        return 1, f"no kustomization file in {path}"
    original = kfile.read_text()
    try:
        k = yaml.safe_load(original)
        k["patches"] = (k.get("patches") or []) + patches
        if namespace:
            k["namespace"] = namespace
        kfile.write_text(yaml.safe_dump(k, sort_keys=False))
        r = kustomize_run.build(KUSTOMIZE, str(d))
        return r.returncode, r.stdout if r.returncode == 0 else r.stderr
    finally:
        kfile.write_text(original)


def dex_config(manifests: str):
    for doc in load_all(manifests):
        if isinstance(doc, dict) and doc.get("kind") == "ConfigMap" and doc["metadata"].get("name") == "dex":
            return yaml.safe_load(doc["data"]["config.yaml"])
    return None


def check_dex_config(where, base: str, patched: str, errors):
    up, ours = dex_config(base), dex_config(patched)
    if up is None or ours is None or up == ours:
        return
    managed = DEX_MANAGED - ({"staticPasswords"} if "staticPasswords" in ours else set())
    if ours.get("connectors"):
        managed |= {"issuer"}
    for c in ours.get("connectors") or []:
        uri = (c.get("config") or {}).get("redirectURI")
        if uri != f"{ours.get('issuer')}/callback":
            errors.append(f"{where}: Dex connector '{c.get('id')}' redirectURI {uri} is not the Dex issuer + /callback")
    for k in sorted((set(up) | set(ours)) - managed):
        if ours.get(k) != up.get(k):
            errors.append(f"{where}: Dex config key '{k}' differs from upstream (update keelson.dex.upstreamConfig)")


def kserve_ingress(manifests: str):
    """The raw `ingress` string of ConfigMap inferenceservice-config, or None."""
    for doc in yaml.safe_load_all(manifests):
        if isinstance(doc, dict) and doc.get("kind") == "ConfigMap" and \
                (doc.get("metadata") or {}).get("name") == "inferenceservice-config":
            return (doc.get("data") or {}).get("ingress")
    return None


def check_kserve_ingress(where, base: str, patched: str, errors):
    """A patched KServe `ingress` keeps upstream's keys and all values except KSERVE_INGRESS_MANAGED.
    True when the patches changed the value, so the guard ran (main fails if no scenario gets here)."""
    raw_up, raw_ours = kserve_ingress(base), kserve_ingress(patched)
    if raw_up is not None and raw_ours is None:
        errors.append(f"{where}: KServe ingress key removed by the patches (update keelson.kserve.upstreamIngress)")
    if raw_up is None or raw_ours is None or raw_up == raw_ours:
        return False
    try:
        up, ours = json.loads(raw_up), json.loads(raw_ours)
    except ValueError as e:
        errors.append(f"{where}: KServe ingress value is not valid JSON ({e}) (update keelson.kserve.upstreamIngress)")
        return True
    if not isinstance(up, dict) or not isinstance(ours, dict):
        errors.append(f"{where}: KServe ingress value is not a JSON object (update keelson.kserve.upstreamIngress)")
        return True
    if set(ours) != set(up):
        errors.append(f"{where}: KServe ingress keys differ from upstream: extra {sorted(set(ours) - set(up))}, "
                      f"missing {sorted(set(up) - set(ours))} (update keelson.kserve.upstreamIngress)")
    for k in sorted((set(up) & set(ours)) - KSERVE_INGRESS_MANAGED):
        if ours[k] != up[k]:
            errors.append(f"{where}: KServe ingress key '{k}' differs from upstream (update keelson.kserve.upstreamIngress)")
    return True


def oauth2_proxy_issuers(built: str):
    """The Dex issuer and keys URL that an oauth2-proxy build expects, or None without dex-jwt.

    Keys: jwt and jwksUri (RequestAuthentication dex-jwt), proxy (OAUTH2_PROXY_OIDC_ISSUER_URL,
    else oidc_issuer_url in oauth2_proxy.cfg) and jwks (oidc_jwks_url in oauth2_proxy.cfg).
    """
    out, env = {}, None
    for d in load_all(built):
        if not isinstance(d, dict):
            continue
        name = (d.get("metadata") or {}).get("name", "")
        if d.get("kind") == "RequestAuthentication" and name == "dex-jwt":
            rule = ((d.get("spec") or {}).get("jwtRules") or [{}])[0]
            out.update(jwt=rule.get("issuer"), jwksUri=rule.get("jwksUri"))
        elif d.get("kind") == "ConfigMap" and "oauth2_proxy.cfg" in (d.get("data") or {}):
            for key, cfg_key in (("proxy", "oidc_issuer_url"), ("jwks", "oidc_jwks_url")):
                m = re.search(rf'^{cfg_key}\s*=\s*"([^"]*)"', d["data"]["oauth2_proxy.cfg"], re.M)
                out[key] = m.group(1) if m else None
        elif d.get("kind") == "Deployment" and name == "oauth2-proxy":
            for e in d["spec"]["template"]["spec"]["containers"][0].get("env") or []:
                if e.get("name") == "OAUTH2_PROXY_OIDC_ISSUER_URL":
                    env = e.get("value")
    if "jwt" not in out:
        return None
    if env:
        out["proxy"] = env
    return out


def check_dex_issuers(where, dex_issuer, proxy, errors):
    """The issuer Dex signs with must be the one the gateway and oauth2-proxy expect (#257).

    dex-jwt must fetch keys from the same in-cluster URL as oauth2-proxy (oidc_jwks_url).
    """
    if proxy is None:
        errors.append(f"{where}: Dex issuer {dex_issuer} is patched, but no oauth2-proxy build checks dex-jwt")
        return
    for what, got in (("RequestAuthentication dex-jwt issuer", proxy.get("jwt")),
                      ("oauth2-proxy OIDC issuer", proxy.get("proxy"))):
        if got != dex_issuer:
            errors.append(f"{where}: {what} {got} differs from the Dex issuer {dex_issuer}")
    if proxy.get("jwksUri") != proxy.get("jwks"):
        errors.append(f"{where}: RequestAuthentication dex-jwt jwksUri {proxy.get('jwksUri')} "
                      f"differs from oauth2-proxy oidc_jwks_url {proxy.get('jwks')}")


def check_ignore_differences(where, built: str, entries, errors, path=None):
    """Each ignoreDifferences entry must name a resource in the built upstream overlay.

    Without this check, an upstream rename makes the rule do nothing and the drift
    returns silently. A `/rules` entry on a ClusterRole is for aggregated roles only,
    so each matched role must still have `aggregationRule`.
    """
    docs = [d for d in load_all(built) if isinstance(d, dict) and d.get("metadata")]
    where_in = f", which is not in {path}" if path else ", which is not in the built overlay"
    for i, e in enumerate(entries):
        group, kind, name, ns = e.get("group", ""), e.get("kind"), e.get("name"), e.get("namespace")
        found = []
        for d in docs:
            api = str(d.get("apiVersion", ""))
            dgroup = api.split("/")[0] if "/" in api else ""
            if dgroup != group or d.get("kind") != kind:
                continue
            if name is not None and d["metadata"].get("name") != name:
                continue
            # kustomize may leave the namespace unset; ArgoCD fills in the destination one.
            if ns is not None and d["metadata"].get("namespace") not in (None, ns):
                continue
            found.append(d)
        label = f"{group + '/' if group else ''}{kind}" + (f" {name}" if name is not None else "")
        if not found:
            errors.append(f"{where}: ignoreDifferences[{i}] names {label}{where_in}")
        elif kind == "ClusterRole" and "/rules" in (e.get("jsonPointers") or []):
            fixed = [d["metadata"].get("name") for d in found if not d.get("aggregationRule")]
            if fixed:
                errors.append(f"{where}: ignoreDifferences[{i}] ignores /rules, but {', '.join(map(str, fixed))} has no aggregationRule")


def pointer_resolves(doc, pointer: str):
    """True when the JSON pointer (RFC 6901) names an existing field below the root of doc, even an empty one."""
    if not pointer.startswith("/"):
        return False
    for token in pointer[1:].split("/"):
        token = token.replace("~1", "/").replace("~0", "~")
        if isinstance(doc, dict) and token in doc:
            doc = doc[token]
        elif isinstance(doc, list) and token.isdecimal() and int(token) < len(doc):
            doc = doc[int(token)]
        else:
            return False
    return True


def flux_pointers(module):
    """(label, target, paths, injected) for each flux.ignore entry and each jsonPointers entry of a module file."""
    for i, e in enumerate((module.get("flux") or {}).get("ignore") or []):
        yield f"flux.ignore[{i}]", e.get("target") or {}, e.get("paths") or [], e.get("injected") or []
    for i, e in enumerate(module.get("ignoreDifferences") or []):
        if e.get("jsonPointers"):
            yield f"ignoreDifferences[{i}]", e, e["jsonPointers"], []


def check_flux_pointers(where, module, built: str, errors):
    """Flux pointer guard (#387) on one build; see the module docstring. Returns the number of pointers checked."""
    count = 0
    for label, target, paths, injected in flux_pointers(module):
        want = (target.get("group", ""), target.get("kind"), target.get("name"))
        label = f"{where}: {label} ({want[1]} {want[2]})"
        found = [d for d in _docs(built) if (str(d.get("apiVersion", "")).rpartition("/")[0], d.get("kind"),
                                             (d.get("metadata") or {}).get("name")) == want]
        if not paths:
            errors.append(f"{label} has no paths")
        errors += [f"{label}: {p} is in injected but not in paths" for p in injected if p not in paths]
        if len(found) != 1:
            errors.append(f"{label}: target in group '{want[0]}' found {len(found)} times in the build, want 1")
            continue
        hooks = len(found[0].get("webhooks") or [])
        if hooks != 1 and any(p.startswith("/webhooks/0/") for p in paths):
            errors.append(f"{label} has {hooks} webhooks; a /webhooks/0/ pointer needs exactly 1")
            continue
        for p in paths:
            count += 1
            resolves = pointer_resolves(found[0], p)
            if resolves and p in injected:
                errors.append(f"{label}: {p} is in injected, but upstream ships it; remove the marker")
            elif not resolves and p not in injected:
                errors.append(f"{label}: {p} does not resolve in the build")
    return count


def check_registry_pointers(chart: pathlib.Path, build_path, errors):
    """Run the Flux pointer guard on every module file, for source.path and each platform path.
    build_path(path) returns (rc, output). Returns (pointers checked, builds read)."""
    count = builds = 0
    for f in sorted((chart / "modules").glob("*.yaml")):
        module = yaml.safe_load(f.read_text()) or {}
        if not any(flux_pointers(module)):
            continue
        source = module.get("source") or {}
        for path in dict.fromkeys([source.get("path"), *(source.get("platformPaths") or {}).values()]):
            rc, out = build_path(path) if path else (1, "no source.path")
            if rc:
                errors.append(f"modules/{f.name}: {path}: build fails: {out.strip()}")
                continue
            builds += 1
            count += check_flux_pointers(f"modules/{f.name}: {path}", module, out, errors)
    if not count:
        errors.append("Flux pointer guard (#387): no pointer in any module file was checked")
    return count, builds


class VersionError(Exception):
    """The kustomize version check failed. The message has no prefix; each caller adds its own."""


BUNDLED_DB = {"Deployment/mysql", "Service/mysql", "ServiceAccount/mysql", "PersistentVolumeClaim/mysql-pv-claim",
              "Secret/mysql-secret", "AuthorizationPolicy/mysql", "DestinationRule/ml-pipeline-mysql"}


def external_db(patches):
    """True when the patches include the database.mode external delete patch for bundled MySQL (#39).

    Keyed on the delete patch, not on pipeline-install-config: other translations (#38) may patch
    that ConfigMap while bundled MySQL stays."""
    return any("mysql-secret" in str((p.get("target") or {}).get("name", "")) and "$patch: delete" in p.get("patch", "")
               for p in patches)


def _ids(text: str):
    return {f"{d.get('kind')}/{(d.get('metadata') or {}).get('name')}"
            for d in yaml.safe_load_all(text) if isinstance(d, dict)}


def check_external_db(where, base: str, patched: str, errors):
    """External MySQL guard (#39): exactly the bundled MySQL objects are gone, and nothing reads
    upstream's mysql-secret.

    A new upstream consumer of mysql-secret, or a new bundled object, at a bump fails here."""
    removed = _ids(base) - _ids(patched)
    if removed != BUNDLED_DB:
        errors.append(f"{where}: database.mode external must remove exactly {sorted(BUNDLED_DB)}; "
                      f"missing {sorted(BUNDLED_DB - removed)}, unexpected {sorted(removed - BUNDLED_DB)}")
    for d in yaml.safe_load_all(patched):
        if isinstance(d, dict) and d.get("kind") != "Secret" and "mysql-secret" in yaml.safe_dump(d):
            errors.append(f"{where}: {d.get('kind')}/{(d.get('metadata') or {}).get('name')} still reads mysql-secret "
                          f"after the database.mode external patches")
    left = sorted(f"{d.get('kind')}/{(d.get('metadata') or {}).get('name')}" for d in yaml.safe_load_all(patched)
                  if isinstance(d, dict) and f"{d.get('kind')}/{(d.get('metadata') or {}).get('name')}" in BUNDLED_DB)
    if left:
        errors.append(f"{where}: database.mode external leaves bundled MySQL objects: {left}")


BUNDLED_KATIB_DB = {"Deployment/katib-mysql", "Service/katib-mysql", "PersistentVolumeClaim/katib-mysql",
                    "Secret/katib-mysql-secrets"}
KATIB_DB_ENV = {"DB_USER", "DB_PASSWORD", "KATIB_MYSQL_DB_HOST", "KATIB_MYSQL_DB_PORT", "KATIB_MYSQL_DB_DATABASE"}
# Upstream's own external-database patch: its env names are the variables db-manager reads (#167).
KATIB_EXTERNAL_DB_PATCH = "applications/katib/upstream/installs/katib-external-db/patches/db-manager.yaml"


def katib_external_db(patches):
    """True when the patches include the database.external.katib delete patch (#167)."""
    return any("katib-mysql" in str((p.get("target") or {}).get("name", "")) and "$patch: delete" in p.get("patch", "")
               for p in patches)


def _db_manager_env(text: str):
    """The env names of container katib-db-manager in Deployment katib-db-manager, or None."""
    for d in _docs(text):
        if _id(d) == "Deployment/katib-db-manager":
            for c in _containers(d):
                if c.get("name") == "katib-db-manager":
                    return {e.get("name") for e in c.get("env") or []}
    return None


def check_katib_external_db(where, base: str, patched: str, upstream_patch: str, errors):
    """database.external.katib guard (#167): exactly bundled Katib MySQL is gone, nothing reads it,
    and db-manager sets the variables of upstream's installs/katib-external-db patch.

    A new upstream DB variable, consumer or bundled object at a bump fails here."""
    removed = _ids(base) - _ids(patched)
    if removed != BUNDLED_KATIB_DB:
        errors.append(f"{where}: database.external.katib must remove exactly {sorted(BUNDLED_KATIB_DB)}; "
                      f"missing {sorted(BUNDLED_KATIB_DB - removed)}, unexpected {sorted(removed - BUNDLED_KATIB_DB)}")
    for d in _docs(patched):
        if "katib-mysql-secrets" in yaml.safe_dump(d):
            errors.append(f"{where}: {_id(d)} still names katib-mysql-secrets")
        for e in (e for c in _pod_containers(d) for e in c.get("env") or []):
            if e.get("value") == "katib-mysql":
                errors.append(f"{where}: {_id(d)} env {e.get('name')} still points at katib-mysql")
    names, want = _db_manager_env(patched) or set(), _db_manager_env(upstream_patch)
    if not KATIB_DB_ENV <= names:
        errors.append(f"{where}: katib-db-manager lacks {sorted(KATIB_DB_ENV - names)}")
    if want != names:
        errors.append(f"{where}: upstream's {KATIB_EXTERNAL_DB_PATCH} sets {sorted(want or [])}, but "
                      f"katib-db-manager has {sorted(names)} after the database.external.katib patches")


def _containers(doc, key="containers"):
    spec = (((doc.get("spec") or {}).get("template") or {}).get("spec") or doc.get("spec") or {})
    return spec.get(key) or []


def _pod_containers(obj):
    """Every container, init container and ephemeral container in obj, at any depth (CronJob too)."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in ("containers", "initContainers", "ephemeralContainers") and isinstance(v, list):
                yield from (c for c in v if isinstance(c, dict))
            else:
                yield from _pod_containers(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _pod_containers(v)


def untagged_images(text: str):
    """Sorted 'Kind/name: image' for each container image with no tag and no digest."""
    out = set()
    for d in load_all(text):
        if not isinstance(d, dict):
            continue
        for c in _pod_containers(d.get("spec")):
            img = str(c.get("image") or "")
            if img and "@" not in img and ":" not in img.rsplit("/", 1)[-1]:
                out.add(f"{d.get('kind')}/{(d.get('metadata') or {}).get('name')}: {img}")
    return sorted(out)


def check_untagged_images(where, built: str, errors):
    for i in untagged_images(built):
        errors.append(f"{where}: image without a tag or digest (hard rule 3): {i}")


CATALOG_DEPLOYMENT = "model-catalog-server"
CATALOG_INIT = "perf-data-init"


def _deployment(text: str, name: str):
    for d in yaml.safe_load_all(text):
        if isinstance(d, dict) and d.get("kind") == "Deployment" and (d.get("metadata") or {}).get("name") == name:
            return d
    return None


def check_model_catalog(where, base: str, patched: str, errors):
    """Hub catalog guard (#162): the demo init container is the only one, and the patch drops it and its arg."""
    b, p = _deployment(base, CATALOG_DEPLOYMENT), _deployment(patched, CATALOG_DEPLOYMENT)
    if b is None or p is None:
        errors.append(f"{where}: no Deployment/{CATALOG_DEPLOYMENT} in the build")
        return
    names = [c.get("name") for c in _containers(b, "initContainers")]
    if names != [CATALOG_INIT]:
        errors.append(f"{where}: upstream Deployment/{CATALOG_DEPLOYMENT} init containers are {names}, "
                      f"expected exactly [{CATALOG_INIT}] (update keelson.translate.hub)")
    if _containers(p, "initContainers"):
        errors.append(f"{where}: Deployment/{CATALOG_DEPLOYMENT} still has init containers after the patches")
    args = [a for c in _containers(p) for a in (c.get("args") or []) if str(a).startswith("--performance-metrics")]
    if args:
        errors.append(f"{where}: Deployment/{CATALOG_DEPLOYMENT} still has {args} after the patches")


# Hub external database guard (#169), per module: the server Deployment and container, the
# bundled objects the delete patch removes, and the names no object may still contain.
HUB_DB = {
    "model-registry": {
        "deployment": "model-registry-deployment", "container": "rest-container",
        "bundled": {"Deployment/model-registry-db", "Service/model-registry-db", "PersistentVolumeClaim/metadata-postgres",
                    "Secret/model-registry-db-secrets", "ConfigMap/model-registry-db-parameters"},
        "left": ("model-registry-db-secrets", "model-registry-db-parameters", "$(POSTGRES_"),
    },
    "model-catalog": {
        "deployment": CATALOG_DEPLOYMENT, "container": "catalog",
        "bundled": {"StatefulSet/model-catalog-postgres", "Service/model-catalog-postgres", "Secret/model-catalog-postgres"},
        "left": ("model-catalog-postgres",),
    },
}
CATALOG_PG_ENV = ["PGHOST", "PGUSER", "PGPASSWORD"]  # the catalog server's PG* env at the tag
REGISTRY_ENV_FROM = ["model-registry-configmap", "model-registry-db-secrets", "model-registry-db-parameters"]
REGISTRY_DSN = "--embedmd-database-dsn="
PORT_ANNOTATION = "traffic.sidecar.istio.io/excludeOutboundPorts"


def hub_external_db(module, patches):
    """True when the patches include the hub.<module>.database.mode external delete patch (#169)."""
    return module in HUB_DB and any(
        "$patch: delete" in p.get("patch", "") and
        any(n.split("/")[1] in str((p.get("target") or {}).get("name", "")) for n in HUB_DB[module]["bundled"])
        for p in patches)


def _container(text: str, deployment: str, name: str):
    d = _deployment(text, deployment)
    return d, next((c for c in (_containers(d) if d else []) if c.get("name") == name), None)


def check_hub_external_db(where, module, base: str, patched: str, errors):
    """Hub external database guard (#169). See the module docstring."""
    spec = HUB_DB[module]
    dep, name = spec["deployment"], spec["container"]
    _, b = _container(base, dep, name)
    d, p = _container(patched, dep, name)
    if b is None or p is None:
        errors.append(f"{where}: no container {name} in Deployment/{dep} in the build")
        return
    if module == "model-registry":
        env_from = [(e.get("configMapRef") or e.get("secretRef") or {}).get("name") for e in b.get("envFrom") or []]
        args = b.get("args") or []
        if env_from != REGISTRY_ENV_FROM or b.get("env") or len(args) != 5 or not str(args[4]).startswith(REGISTRY_DSN):
            errors.append(f"{where}: upstream {dep} database wiring changed: envFrom {env_from}, env {b.get('env')}, "
                          f"args {args}; expected envFrom {REGISTRY_ENV_FROM}, no env, the DSN at args[4] "
                          f"(update keelson.translate.hub.registryDb)")
    if module == "model-catalog":
        pg_env = [e.get("name") for e in b.get("env") or [] if str(e.get("name")).startswith("PG")]
        if pg_env != CATALOG_PG_ENV:
            errors.append(f"{where}: upstream {dep} PG* env is {pg_env}, expected {CATALOG_PG_ENV} "
                          f"(update keelson.translate.hub.catalogDb)")
        # The patch is a strategic merge keyed by env name: it is only right for this base shape.
        for e in b.get("env") or []:
            var = e.get("name")
            if var == "PGHOST" and set(e) != {"name", "value"}:
                bad = e
            elif var in ("PGUSER", "PGPASSWORD") and not (
                    set(e) == {"name", "valueFrom"} and set(e["valueFrom"] or {}) == {"secretKeyRef"}
                    and set(e["valueFrom"]["secretKeyRef"] or {}) == {"name", "key"}):
                bad = e
            else:
                continue
            errors.append(f"{where}: upstream {dep} env {var} has shape {bad}; expected PGHOST with only value, "
                          f"PGUSER and PGPASSWORD with only valueFrom.secretKeyRef {{name, key}} "
                          f"(update keelson.translate.hub.catalogDb)")
    removed = _ids(base) - _ids(patched)
    if removed != spec["bundled"]:
        errors.append(f"{where}: database.mode external must remove exactly {sorted(spec['bundled'])}; "
                      f"missing {sorted(spec['bundled'] - removed)}, unexpected {sorted(removed - spec['bundled'])}")
    for doc in _docs(patched):
        if found := [s for s in spec["left"] if s in yaml.safe_dump(doc)]:
            errors.append(f"{where}: {_id(doc)} still names the bundled database ({', '.join(found)}) "
                          f"after the database.mode external patches")
    env = {e.get("name"): e for e in p.get("env") or []}
    for var in ("PGUSER", "PGPASSWORD"):
        if not ((env.get(var) or {}).get("valueFrom") or {}).get("secretKeyRef"):
            errors.append(f"{where}: {dep} container {name} has no {var} from a secretKeyRef")
    if module == "model-registry":
        dsn = next((str(a)[len(REGISTRY_DSN):] for a in p.get("args") or [] if str(a).startswith(REGISTRY_DSN)), "")
        m = re.match(r"^postgresql://([^/@]+):([0-9]+)/", dsn)
        if "@" in dsn or not m:
            errors.append(f"{where}: {dep} DSN {dsn!r} must be postgresql://<host>:<port>/... with no credentials")
        ann = ((((d.get("spec") or {}).get("template") or {}).get("metadata") or {}).get("annotations") or {}).get(PORT_ANNOTATION)
        if m and str(ann) != m.group(2):
            errors.append(f"{where}: {dep} annotation {PORT_ANNOTATION} is {ann!r}, the DSN port is {m.group(2)}")


KSERVE_CONFIG = "inferenceservice-config"
KSERVE_CONTROLLER = ("kserve-controller-manager", "manager", "kserve/kserve-controller:")
ART_UPSTREAM = {"art": {"image": "kserve/art-explainer", "defaultImageVersion": "latest"}}
KSERVE_UNREAD_KEYS = {"_example"}  # upstream's commented sample; KServe does not read it
KSERVE_GUARDED_ELSEWHERE = {"ingress"}  # the domain patch changes it; check_kserve_ingress guards it (#164)


def check_kserve_art(where, base: str, patched: str, errors):
    """KServe ART guard (#223): the patch pins explainers.art.defaultImageVersion to the controller tag."""
    data, tags, explainers = {}, {}, {}
    for name, text in (("unpatched", base), ("patched", patched)):
        docs = _docs(text)
        cm = next((d for d in docs if _id(d) == f"ConfigMap/{KSERVE_CONFIG}"), None)
        data[name] = (cm or {}).get("data") or {}
        dep = next((d for d in docs if _id(d) == f"Deployment/{KSERVE_CONTROLLER[0]}"), None)
        tags[name] = next((c["image"][len(KSERVE_CONTROLLER[2]):] for c in (_containers(dep) if dep else [])
                           if c.get("name") == KSERVE_CONTROLLER[1]
                           and str(c.get("image")).startswith(KSERVE_CONTROLLER[2])), None)
        if tags[name] is None:
            errors.append(f"{where}: no {KSERVE_CONTROLLER[2]} image on Deployment/{KSERVE_CONTROLLER[0]} "
                          f"container {KSERVE_CONTROLLER[1]} in the {name} build")
        try:
            explainers[name] = json.loads(data[name]["explainers"])
        except (KeyError, ValueError) as e:
            errors.append(f"{where}: no JSON explainers in ConfigMap/{KSERVE_CONFIG} in the {name} build ({e!r})")
    if len(explainers) < 2 or None in tags.values():
        return
    if explainers["unpatched"] != ART_UPSTREAM:
        errors.append(f"{where}: upstream explainers is {explainers['unpatched']}, expected {ART_UPSTREAM} "
                      f"(update or remove keelson.translate.kserve)")
    want = {"art": {**ART_UPSTREAM["art"], "defaultImageVersion": tags["patched"]}}
    if explainers["patched"] != want or tags["unpatched"] != tags["patched"]:
        errors.append(f"{where}: patched explainers is {explainers['patched']}, expected {want}: the ART tag "
                      f"must equal the kserve-controller tag (update keelson.translate.kserve)")
    b, p = data["unpatched"], data["patched"]
    for key in sorted((set(b) | set(p)) - {"explainers"} - KSERVE_GUARDED_ELSEWHERE):
        if b.get(key) != p.get(key):
            errors.append(f"{where}: ConfigMap/{KSERVE_CONFIG} key {key} differs after the patches")
    for key in sorted(set(p) - KSERVE_UNREAD_KEYS):
        if "art-explainer" in str(p[key]) and "latest" in str(p[key]):
            errors.append(f"{where}: ConfigMap/{KSERVE_CONFIG} key {key} still names art-explainer with latest")


# Cluster-scoped kinds for the namespace guard (#162) and the Flux namespace guard (#389). Hand-kept and
# fails closed: a cluster-scoped kind missing here (for example ClusterServingRuntime, IngressClass) is
# reported as having no namespace. Add kinds when a new module uses kustomize.namespace or gets a `flux:`
# key, and only a kind that is built in as cluster-scoped or whose CRD says `scope: Cluster`.
CLUSTER_KINDS = {"Namespace", "ClusterRole", "ClusterRoleBinding", "CustomResourceDefinition",
                 "MutatingWebhookConfiguration", "ValidatingWebhookConfiguration", "PriorityClass",
                 "StorageClass", "PersistentVolume", "APIService", "ClusterIssuer", "WorkspaceKind",
                 # kserve (#435): both CRDs say `scope: Cluster` in the build of applications/kserve/kserve
                 "ClusterServingRuntime", "ClusterStorageContainer"}
REGISTRY_UPSTREAM_NS = "kubeflow-user-example-com"


def _docs(text: str):
    return [d for d in load_all(text) if isinstance(d, dict)]


def _id(d):
    return f"{d.get('kind')}/{(d.get('metadata') or {}).get('name')}"


def check_namespace(where, built: str, ns: str, errors):
    """Namespace guard (#162): source.kustomize.namespace moved every namespaced object and
    every ClusterRoleBinding subject."""
    for d in _docs(built):
        got = (d.get("metadata") or {}).get("namespace")
        if (got or d.get("kind") not in CLUSTER_KINDS) and got != ns:
            errors.append(f"{where}: {_id(d)} is in namespace {got!r}, not {ns}")
        if d.get("kind") == "ClusterRoleBinding":
            for s in d.get("subjects") or []:
                if s.get("kind") == "ServiceAccount" and s.get("namespace") != ns:
                    errors.append(f"{where}: {_id(d)} subject {s.get('name')} is in namespace "
                                  f"{s.get('namespace')!r}, not {ns}")


def check_flux_namespaces(where, built: str, destination, errors):
    """Flux namespace guard (#389) on one build; see the module docstring."""
    for d in _docs(built):
        if not (d.get("metadata") or {}).get("namespace") and d.get("kind") not in CLUSTER_KINDS:
            errors.append(f"{where}: {_id(d)} has no namespace; ArgoCD puts it in {destination}, but a Flux Kustomization sets "
                          "no targetNamespace. Set the namespace in a patch, or add the kind to CLUSTER_KINDS if it is cluster-scoped (#389)")


class FluxNamespaces:
    """Runs the Flux namespace guard (#389) on the builds of ported kustomize modules and counts them."""

    def __init__(self, chart: pathlib.Path, rendered: pathlib.Path):
        files = {f.stem: yaml.safe_load(f.read_text()) or {} for f in sorted((chart / "modules").glob("*.yaml"))}
        self.ported = {name for name, m in files.items() if "flux" in m and (m.get("source") or {}).get("type") == "kustomize"}
        self.modules, self.checked = app_modules(rendered), 0
        self.destinations = {f"{f.name}:{d['metadata']['name']}": (d["spec"].get("destination") or {}).get("namespace")
                             for f in (sorted(rendered.glob("*.yaml")) if rendered.is_dir() else [rendered])
                             for d in load_all(f.read_text()) if isinstance(d, dict) and d.get("kind") == "Application"}

    def check(self, where, built: str, errors):
        if self.modules.get(where) in self.ported:
            self.checked += 1
            check_flux_namespaces(where, built, self.destinations.get(where), errors)

    def report(self, errors):
        print(f"kustomize_check: Flux namespace guard: {self.checked} build(s) checked")
        if self.ported and not self.checked:
            errors.append(f"Flux namespace guard (#389): {len(self.ported)} ported kustomize module(s), but no build of one was checked")


def check_model_registry(where, built: str, ns: str, errors):
    """Hub registry guard (#162): the hosts name Services in ns, and no upstream namespace is left."""
    docs = _docs(built)
    services = {f"{(d.get('metadata') or {}).get('name')}.{ns}.svc.cluster.local"
                for d in docs if d.get("kind") == "Service"}
    for d in docs:
        hosts = []
        if d.get("kind") == "VirtualService":
            hosts = [((r.get("destination") or {}).get("host")) for h in (d.get("spec") or {}).get("http") or []
                     for r in h.get("route") or []]
        elif d.get("kind") == "DestinationRule":
            hosts = [(d.get("spec") or {}).get("host")]
        for h in hosts:
            if h not in services:
                errors.append(f"{where}: {_id(d)} host {h!r} is not a Service in namespace {ns} "
                              f"(update keelson.translate.hub)")
    if ns != REGISTRY_UPSTREAM_NS and REGISTRY_UPSTREAM_NS in built:
        left = sorted({_id(d) for d in docs if REGISTRY_UPSTREAM_NS in yaml.safe_dump(d)})
        errors.append(f"{where}: {REGISTRY_UPSTREAM_NS} is still in {left} after the move to {ns} "
                      f"(update keelson.translate.hub)")


REGISTRY_POLICY = "model-registry-service"
GATEWAY_PRINCIPAL = "cluster.local/ns/istio-system/sa/istio-ingressgateway-service-account"
USERID = "request.headers[kubeflow-userid]"


def admits_gateway(rule):
    """True if an ALLOW rule can match the ingress gateway: no `from`, or a source with the gateway
    principal, `*`, any istio-system principal, namespace istio-system, notPrincipals or notNamespaces."""
    sources = [f.get("source") or {} for f in rule.get("from") or []]
    if not sources:
        return True
    for src in sources:
        if src.get("notPrincipals") or src.get("notNamespaces") or "istio-system" in (src.get("namespaces") or []):
            return True
        if any(p in (GATEWAY_PRINCIPAL, "*") or str(p).startswith("cluster.local/ns/istio-system/")
               for p in src.get("principals") or []):
            return True
    return False


def check_registry_api(where, built: str, ns: str, errors):
    """Hub registry API guard (#173): every rule of the registry policy that admits the ingress
    gateway also requires kubeflow-userid, and only ServiceAccounts of ns."""
    pols = [d for d in _docs(built) if d.get("kind") == "AuthorizationPolicy"
            and (d.get("metadata") or {}).get("name") == REGISTRY_POLICY]
    if not pols:
        errors.append(f"{where}: no AuthorizationPolicy/{REGISTRY_POLICY} in the build (update keelson.translate.hub, #173)")
    for pol in pols:
        for i, rule in enumerate((pol.get("spec") or {}).get("rules") or []):
            if not admits_gateway(rule):
                continue
            users = [v for w in rule.get("when") or [] if w.get("key") == USERID for v in w.get("values") or []]
            if not users or any(not str(v).startswith(f"system:serviceaccount:{ns}:") for v in users):
                errors.append(f"{where}: AuthorizationPolicy/{REGISTRY_POLICY} rule {i} admits every gateway user "
                              f"(update keelson.translate.hub, #173)")


REGISTRY_PVC = "metadata-postgres"
REGISTRY_PVC_OPTIONS = {"Prune=false", "Delete=false"}


def _pvcs(text: str):
    return {(d.get("metadata") or {}).get("name"): d for d in _docs(text) if d.get("kind") == "PersistentVolumeClaim"}


def check_registry_pvc(where, base: str, patched: str, errors, patches=()):
    """Hub registry PVC guard (#170): upstream's only PVC is metadata-postgres, and the patch keeps it.
    With an external database (#169) the PVC is deleted, so no patch may target it by name."""
    names = sorted(_pvcs(base), key=str)
    if names != [REGISTRY_PVC]:
        errors.append(f"{where}: upstream PersistentVolumeClaims are {names}, expected exactly "
                      f"[{REGISTRY_PVC!r}] (update keelson.translate.hub.registryPvc)")
    if hub_external_db("model-registry", patches):
        if any((p.get("target") or {}).get("kind") == "PersistentVolumeClaim"
               and (p.get("target") or {}).get("name") == REGISTRY_PVC for p in patches):
            errors.append(f"{where}: the PVC patch for {REGISTRY_PVC} is rendered with an external database; "
                          f"skip it in keelson.translate.hub (#170, #169)")
        return
    pvc = _pvcs(patched).get(REGISTRY_PVC)
    if pvc is None:
        errors.append(f"{where}: no PersistentVolumeClaim/{REGISTRY_PVC} in the build")
        return
    raw = ((pvc.get("metadata") or {}).get("annotations") or {}).get("argocd.argoproj.io/sync-options") or ""
    opts = sorted({o.strip() for o in str(raw).split(",") if o.strip()})
    if set(opts) != REGISTRY_PVC_OPTIONS:
        errors.append(f"{where}: PersistentVolumeClaim/{REGISTRY_PVC} has sync-options {opts}, expected "
                      f"{sorted(REGISTRY_PVC_OPTIONS)} (update keelson.translate.hub.registryPvc)")


def check_final(where, src, built: str, errors, flux_namespaces):
    """Checks on the final build (patched, or unpatched when there are no patches)."""
    check_untagged_images(where, built, errors)
    flux_namespaces.check(where, built, errors)
    ns = (src.get("kustomize") or {}).get("namespace")
    if ns:
        check_namespace(where, built, ns, errors)
    if where.split(":")[-1] == "model-registry":
        check_model_registry(where, built, ns or REGISTRY_UPSTREAM_NS, errors)
        check_registry_api(where, built, ns or REGISTRY_UPSTREAM_NS, errors)


KEEP_KINDS = {"CustomResourceDefinition": "crds", "PersistentVolumeClaim": "pvcs", "Namespace": "namespaces"}  # #289
SYNC_OPTIONS = "argocd.argoproj.io/sync-options"


def app_modules(rendered: pathlib.Path):
    """'file:app' -> module name (label keelson.io/module, else the Application name)."""
    files = sorted(rendered.glob("*.yaml")) if rendered.is_dir() else [rendered]
    return {f"{f.name}:{d['metadata']['name']}": (d["metadata"].get("labels") or {}).get("keelson.io/module")
            or d["metadata"]["name"] for f in files for d in yaml.safe_load_all(f.read_text())
            if isinstance(d, dict) and d.get("kind") == "Application"}


def registry_keep(chart: pathlib.Path, module: str):
    """The module's registry `keep` list as a set, or None when there is no modules/<module>.yaml."""
    f = chart / "modules" / f"{module}.yaml"
    return set((yaml.safe_load(f.read_text()) or {}).get("keep") or []) if f.is_file() else None


def prune_disabled(d):
    opts = ((d.get("metadata") or {}).get("annotations") or {}).get(SYNC_OPTIONS, "")
    return "Prune=false" in [o.strip() for o in str(opts).split(",")]


def keep_patched(patches):
    """The keep kinds (crds, pvcs, namespaces) that the patches protect: a patch whose target kind is a keep
    kind and that sets Prune=false in argocd.argoproj.io/sync-options."""
    return {KEEP_KINDS[k] for p in patches if (k := (p.get("target") or {}).get("kind")) in KEEP_KINDS
            and SYNC_OPTIONS in str(p.get("patch", "")) and "Prune=false" in str(p.get("patch", ""))}


def check_keep(where, module, keep, base: str, final: str, patches, errors):
    """Keep guard (#166); see the module docstring. keep is None for a module with no registry file."""
    if keep is None:
        return
    f = f"modules/{module}.yaml"
    found = {}
    for d in _docs(final):
        if d.get("kind") in KEEP_KINDS:
            found.setdefault(KEEP_KINDS[d["kind"]], []).append(d)
    for k, docs in sorted(found.items()):
        if k not in keep:
            for d in docs:
                errors.append(f"{where}: module {module} ships {_id(d)}; add {k} to keep in {f} (#166)")
    # Rule 4 reads the unpatched build: a translation may delete a kept object (#169 drops the
    # metadata PVC with an external database), and keep still applies to the default build.
    base_kinds = {KEEP_KINDS[d["kind"]] for d in _docs(base) if d.get("kind") in KEEP_KINDS}
    for k in sorted(keep - base_kinds):
        errors.append(f"{where}: {f} keeps {k}, but the build has none; remove it from keep (#166)")
    for k in sorted(keep_patched(patches)):
        for d in found.get(k, []):
            if not prune_disabled(d):
                errors.append(f"{where}: {_id(d)} has no Prune=false in {SYNC_OPTIONS} after all patches; "
                              f"a later patch drops the keep annotation (#166)")
    if keep:
        for d in _docs(base):
            if d.get("kind") in KEEP_KINDS and SYNC_OPTIONS in ((d.get("metadata") or {}).get("annotations") or {}):
                errors.append(f"{where}: upstream sets {SYNC_OPTIONS} on {_id(d)}; the keep patch would "
                              f"overwrite it, so decide how to merge them in {f} (#166)")


def check_version(upstream: pathlib.Path):
    m = re.search(r'KUSTOMIZE_VERSION="(v[0-9.]+)"', (upstream / "tests/kustomize_install.sh").read_text())
    if not m:
        raise VersionError(f"no KUSTOMIZE_VERSION in {upstream}/tests/kustomize_install.sh")
    want = m.group(1)
    got = subprocess.run([KUSTOMIZE, "version"], capture_output=True, text=True).stdout.strip()
    if got != want:
        raise VersionError(f"{KUSTOMIZE} is {got or 'missing'}, upstream pins {want}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rendered", type=pathlib.Path, required=True)
    ap.add_argument("--cache", type=pathlib.Path, default=pathlib.Path(".cache/upstream"))
    ap.add_argument("--chart", type=pathlib.Path, default=pathlib.Path("charts/keelson"))
    ap.add_argument("--golden", type=pathlib.Path, default=pathlib.Path("tests/golden"))
    a = ap.parse_args()
    errors, checked, trees, guarded, issuers = [], 0, {}, set(), {}
    art_checked = ingress_checked = False
    tag = str(yaml.safe_load((a.chart / "values.yaml").read_text())["upstream"]["manifestsRef"])
    if not (a.cache / tag).is_dir():
        sys.exit(f"kustomize_check: {a.cache / tag} missing; run 'make upstream-cache TAG={tag}'")
    stale = stale_render(a.rendered, tag)
    if stale:
        sys.exit("kustomize_check: " + "\nkustomize_check: ".join(stale))
    flux_errors, skipped = flux_scenarios(a.rendered, a.golden)
    scenarios = len(built_scenarios(a.rendered))
    if not scenarios:
        flux_errors.append(f"{a.rendered}: no scenario to build")
    if flux_errors:  # before the builds, which take minutes
        sys.exit("kustomize_check: " + "\nkustomize_check: ".join(flux_errors))
    errors += check_restated(a.chart, a.cache / tag)
    errors += check_upstream_refs(a.cache / tag)
    kfp_path = yaml.safe_load((a.chart / "modules/pipelines.yaml").read_text())["source"]["path"]
    if kfp_path != KFP_PATH:
        errors.append(f"modules/pipelines.yaml: source.path is {kfp_path}, KFP_PATH is {KFP_PATH}; update hack/kustomize_check.py")
    try:
        check_version(a.cache / tag)
    except VersionError as e:
        sys.exit(f"kustomize_check: {e}")
    r = kustomize_run.build(KUSTOMIZE, str(a.cache / tag / KIND_M2M_OVERLAY))
    if r.returncode:
        errors.append(f"{KIND_M2M_OVERLAY}: build fails: {r.stderr.strip()}")
    else:
        errors += check_kind_sa_issuers(kind_sa_issuers(PROFILES_TEMPLATE.read_text()), r.stdout)
    r = kustomize_run.build(KUSTOMIZE, str(a.cache / tag / CLG_M2M_OVERLAY))
    if r.returncode:
        errors.append(f"{CLG_M2M_OVERLAY}: build fails: {r.stderr.strip()}")
    else:
        errors += check_clg_jwt(clg_jwt_rule(CLG_TEMPLATE.read_text()), kind_sa_issuers(PROFILES_TEMPLATE.read_text()), r.stdout)
    r = kustomize_run.build(KUSTOMIZE, str(a.cache / tag / KFP_PATH))
    if r.returncode:
        errors.append(f"{KFP_PATH}: build fails: {r.stderr.strip()}")
    else:
        errors += check_restated_kfp(a.chart, a.cache / tag, r.stdout)
        istio_path = yaml.safe_load((a.chart / "modules/istio.yaml").read_text())["source"]["path"]
        ri = kustomize_run.build(KUSTOMIZE, str(a.cache / tag / istio_path))
        errors += ([f"{istio_path}: build fails: {ri.stderr.strip()}"] if ri.returncode
                   else check_sidecar_egress(a.chart, ri.stdout, r.stdout, istio_path))
    dash_path = (yaml.safe_load((a.chart / "modules/dashboard.yaml").read_text()).get("source") or {}).get("path")
    plain, plain_built = plain_sources(a.rendered), 0
    flux_namespaces = FluxNamespaces(a.chart, a.rendered)
    modules = flux_namespaces.modules

    def keep_of(where):
        m = modules.get(where, where.split(":")[-1])
        return m, registry_keep(a.chart, m)

    with tempfile.TemporaryDirectory() as tmp:

        def tree_for(tag):
            if tag not in trees:
                upstream = a.cache / tag
                if not upstream.is_dir():
                    sys.exit(f"kustomize_check: {upstream} missing; run 'make upstream-cache TAG={tag}'")
                try:
                    check_version(upstream)
                except VersionError as e:
                    sys.exit(f"kustomize_check: {e}")
                trees[tag] = pathlib.Path(tmp) / tag
                shutil.copytree(upstream, trees[tag], ignore=shutil.ignore_patterns(".git"))
            return trees[tag]

        # Built with build(), so the dashboard Applications' unpatched builds below reuse it (#216).
        if not dash_path:
            errors.append("modules/dashboard.yaml: no kustomize source.path, so the dashboard menu guard (#216) can't run")
        elif (rd := build(tree_for(tag), dash_path, []))[0]:
            errors.append(f"{dash_path}: build fails: {rd[1].strip()}")
        else:
            errors += check_dashboard_menu(a.chart, rd[1], dash_path)
        # Also through build(): the unpatched builds below reuse these.
        pointers, pointer_builds = check_registry_pointers(a.chart, lambda p: build(tree_for(tag), p, []), errors)
        print(f"kustomize_check: {pointers} ignore pointer(s) checked in {pointer_builds} build(s)")

        for where, src, patches, ignore in checked_apps(a.rendered):
            tree = tree_for(str(src["targetRevision"]))
            ns = (src.get("kustomize") or {}).get("namespace")
            rc, base = build(tree, src["path"], [], ns)
            if rc:
                errors.append(f"{where}: unpatched build fails: {base.strip()}")
                continue
            if where.split(":")[-1] == "workspace-kinds":
                shipped = {d["metadata"]["name"] for d in yaml.safe_load_all(base)
                           if isinstance(d, dict) and d.get("kind") == "WorkspaceKind"}
                if shipped != schema_kinds():
                    errors.append(f"{where}: upstream ships WorkspaceKinds {sorted(shipped)}, "
                                  f"values.schema.json lists {sorted(schema_kinds())}")
                if template_kinds() != schema_kinds():
                    errors.append(f"{where}: {TEMPLATE.name} lists {sorted(template_kinds())}, "
                                  f"values.schema.json lists {sorted(schema_kinds())}")
            check_ignore_differences(where, base, ignore, errors, src["path"])
            if not patches:
                check_final(where, src, base, errors, flux_namespaces)
                if where.split(":")[-1] == "model-registry":
                    check_registry_pvc(where, base, base, errors)  # fails closed: the PVC patch is missing
                check_keep(where, *keep_of(where), base, base, patches, errors)
                if not ns:
                    plain.pop((src["path"], str(src["targetRevision"])), None)
                check_unpublished(where, base, errors, guarded)
                checked += 1
                continue
            for i, p in enumerate(patches):
                rc, out = build(tree, src["path"], [p], ns)
                if rc:
                    errors.append(f"{where}:patches[{i}]: does not apply: {out.strip()}")
                elif out == base:
                    errors.append(f"{where}:patches[{i}]: applies but changes nothing")
            rc, out = build(tree, src["path"], patches, ns)
            if rc:
                errors.append(f"{where}: patches together fail: {out.strip()}")
            elif (allowed := ONLY_KINDS.get(where.split(":")[-1])) is not None:
                left = sorted({f"{d.get('kind')}/{d.get('metadata', {}).get('name')}"
                               for d in yaml.safe_load_all(out) if isinstance(d, dict) and d.get("kind") not in allowed})
                if left:
                    errors.append(f"{where}: only {sorted(allowed)} may remain after patches, found {left}")
            else:
                check_dex_config(where, base, out, errors)
                ingress_checked |= check_kserve_ingress(where, base, out, errors)
                file = where.split(":")[0]
                if (cfg := dex_config(out)) and cfg.get("issuer") != (dex_config(base) or {}).get("issuer"):
                    issuers.setdefault(file, {})["dex"] = cfg["issuer"]
                if (proxy := oauth2_proxy_issuers(out)) is not None:
                    issuers.setdefault(file, {})["proxy"] = proxy
                if where.split(":")[-1] == "pipelines" and external_db(patches):
                    check_external_db(where, base, out, errors)
                if where.split(":")[-1] == "katib" and katib_external_db(patches):
                    if (tree / KATIB_EXTERNAL_DB_PATCH).is_file():
                        check_katib_external_db(where, base, out, (tree / KATIB_EXTERNAL_DB_PATCH).read_text(), errors)
                    else:
                        errors.append(f"{where}: upstream {KATIB_EXTERNAL_DB_PATCH} not found; re-check the Katib DB env list (#167)")
                if where.split(":")[-1] == "model-catalog":
                    check_model_catalog(where, base, out, errors)
                if where.split(":")[-1] == "model-registry":
                    check_registry_pvc(where, base, out, errors, patches)
                if hub_external_db(where.split(":")[-1], patches):
                    check_hub_external_db(where, where.split(":")[-1], base, out, errors)
                if where.split(":")[-1] == "kserve":
                    check_kserve_art(where, base, out, errors)
                    art_checked = True
            if rc == 0:
                check_final(where, src, out, errors, flux_namespaces)
                check_keep(where, *keep_of(where), base, out, patches, errors)
                check_unpublished(where, out, errors, guarded)
            checked += 1
        # Untagged image guard for sources that no check above built unpatched.
        for (path, tag), where in sorted(plain.items()):
            rc, out = build(tree_for(tag), path, [])
            if rc:
                errors.append(f"{where}: build fails: {out.strip()}")
                continue
            check_untagged_images(where, out, errors)
            flux_namespaces.check(where, out, errors)
            check_keep(where, *keep_of(where), out, out, [], errors)
            plain_built += 1
    if not art_checked:
        errors.append(f"KServe ART guard (#223): no scenario built module kserve with its patches, "
                      "so its guard did not run")
    if not ingress_checked:
        errors.append("KServe ingress guard (#164): no scenario changed the KServe ingress, so its guard did not run")
    flux_namespaces.report(errors)
    errors += unguarded(guarded)
    for file, i in sorted(issuers.items()):
        if "dex" in i:
            check_dex_issuers(file, i["dex"], i.get("proxy"), errors)
    for e in errors:
        print(f"FAIL {e}")
    report_scenarios("kustomize_check", scenarios, skipped)
    print(f"kustomize_check: {checked} Application(s) built, {plain_built} more source(s) built "
          f"for the image guard, {len(errors)} problem(s)")
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()
