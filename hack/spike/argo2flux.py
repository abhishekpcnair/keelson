#!/usr/bin/env python3
"""SPIKE (#369), never merged: turn the Argo CD Applications Keelson renders into Flux v2.10 objects.

Usage: argo2flux.py --values tests/golden/profiles/values.yaml --upstream .cache/upstream/<tag> --out DIR
                    --artifact-url oci://... --artifact-tag TAG [--insecure]
                    [--components rendered|helmrelease --chart-url oci://... --chart-tag TAG]

Writes DIR/root.yaml (kubectl apply it), DIR/artifact/ (pushed as the OCI artifact root.yaml points at),
DIR/argo/*.yaml (the Applications, for offline_check.py), DIR/plan.json (order, for e2e.sh) and
DIR/untranslated.txt (also printed).
"""
import argparse
import copy
import json
import pathlib
import re
import subprocess
import sys

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
NS = "flux-system"
KAPI, SAPI = "kustomize.toolkit.fluxcd.io/v1", "source.toolkit.fluxcd.io/v1"
WAVE, OPTS = "argocd.argoproj.io/sync-wave", "argocd.argoproj.io/sync-options"
KEEP = "kustomize.toolkit.fluxcd.io/prune"
notes = []


def health_exprs():
    # hack/argocd's Lua check for Workspace, as CEL. Paused is Argo's "Suspended"; Flux has no such state.
    # The CEL environment has the object's top-level fields as variables, and evaluates inProgress first.
    # An object without .status makes it error, which Flux reports and polls again until the timeout.
    return [{"apiVersion": "kubeflow.org/v1beta1", "kind": "Workspace",
             "inProgress": "!has(status.state) || status.state in ['', 'Pending', 'Terminating', 'Unknown']",
             "failed": "status.state == 'Error'",
             "current": "status.state in ['Running', 'Paused']"}]


def note(app, what, how):
    notes.append(f"{app}: {what} -> {how}")


def run(*cmd):
    r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True)
    if r.returncode:
        sys.exit(f"{' '.join(map(str, cmd))}\n{r.stderr}")
    return r.stdout


def docs(text):
    return [d for d in yaml.safe_load_all(text) if d]


def dump(objs):
    return yaml.safe_dump_all(objs, sort_keys=False, width=4096)


def translate_patch(app, p):
    p = copy.deepcopy(p)
    if p.pop("options", None):
        note(app, "patch options (allowNameChange/allowKindChange)", "DROPPED: Flux patches have no options")
    m = re.search(re.escape(OPTS) + r':\s*"?([^\s"]+)"?', p["patch"])
    if m:
        for opt in m.group(1).split(","):
            if opt not in ("Prune=false", "Delete=false"):
                note(app, f"sync-options {opt} in a patch", "DROPPED: no Flux equivalent known")
        # One Flux annotation covers both: garbage collection skips the object on prune and on delete.
        p["patch"] = p["patch"][:m.start()] + KEEP + ": disabled" + p["patch"][m.end():]
        p["patch"] = p["patch"].replace("ArgoCD never prunes", "Flux never prunes")
    if "argocd.argoproj.io" in p["patch"]:
        note(app, "an argocd.argoproj.io annotation in a patch", "LEFT IN: means nothing to Flux")
    return p


def expand_jq(expr, obj):
    """`.webhooks[]?.clientConfig.caBundle` -> one JSON pointer per list item of the built object."""
    toks = re.findall(r"\.([A-Za-z0-9_-]+)|(\[\])\??", expr)
    if "".join(f".{a}" if a else b for a, b in toks) != expr.replace("?", ""):
        return None
    out = [("", obj)]
    for name, brackets in toks:
        nxt = []
        for ptr, val in out:
            if brackets:
                nxt += [(f"{ptr}/{i}", v) for i, v in enumerate(val or [])]
            else:
                nxt.append((f"{ptr}/{name}", val.get(name) if isinstance(val, dict) else None))
        out = nxt
    return [ptr for ptr, _ in out]


def translate_ignore(app, rules, objs):
    out = []
    for r in rules:
        paths = [p.rstrip("/") for p in r.get("jsonPointers", [])]
        for expr in r.get("jqPathExpressions", []):
            target = [o for o in objs if o["kind"] == r["kind"] and r.get("name") in (None, o["metadata"]["name"])]
            ptrs = expand_jq(expr, target[0]) if len(target) == 1 else None
            if not ptrs:
                note(app, f"ignoreDifferences jq {expr}", "DROPPED: not expandable to JSON pointers")
                continue
            note(app, f"ignoreDifferences jq {expr}",
                 f"expanded by index to {len(ptrs)} pointer(s); breaks silently if upstream adds a webhook")
            paths += ptrs
        if r.get("managedFieldsManagers"):
            note(app, "ignoreDifferences.managedFieldsManagers", "DROPPED: no Flux equivalent")
        target = {k: r[k].replace(".", "\\.") if k == "name" else r[k]
                  for k in ("group", "kind", "name", "namespace") if r.get(k)}
        if paths:
            out.append({"paths": paths, "target": target})
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--values", required=True)
    ap.add_argument("--upstream", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--artifact-url", required=True)
    ap.add_argument("--artifact-tag", required=True)
    ap.add_argument("--insecure", action="store_true")
    ap.add_argument("--components", choices=["rendered", "helmrelease"], default="rendered")
    ap.add_argument("--chart-url")
    ap.add_argument("--chart-tag")
    ap.add_argument("--timeout", default="10m")
    a = ap.parse_args()
    out = pathlib.Path(a.out)
    for d in ("artifact/cluster", "artifact/components", "argo"):
        (out / d).mkdir(parents=True, exist_ok=True)

    rendered = docs(run("helm", "template", "keelson", ROOT / "charts/keelson", "-n", "argocd", "-f", a.values))
    apps = [d for d in rendered if d["kind"] == "Application"]
    for d in rendered:
        if d["kind"] != "Application":
            note(d["metadata"]["name"], f"{d['kind']} (source and destination allow-list)",
                 "DROPPED: Flux has no project object; serviceAccountName plus RBAC is the nearest, and limits no source")
    apps.sort(key=lambda d: (int(d["metadata"]["annotations"][WAVE]), d["metadata"]["name"]))
    waves = sorted({int(d["metadata"]["annotations"][WAVE]) for d in apps})
    by_wave = {w: [d["metadata"]["name"] for d in apps if int(d["metadata"]["annotations"][WAVE]) == w] for w in waves}
    names = {d["metadata"]["name"] for d in apps}

    git, ks, plan, shipped_ns = {}, [], [], set()
    for app in apps:
        name, spec = app["metadata"]["name"], app["spec"]
        (out / "argo" / f"{name}.yaml").write_text(dump([app]))
        module = app["metadata"]["labels"]["keelson.io/module"]
        reg = yaml.safe_load((ROOT / f"charts/keelson/modules/{module}.yaml").read_text())
        wave = int(app["metadata"]["annotations"][WAVE])
        prev = by_wave[waves[waves.index(wave) - 1]] if wave != waves[0] else []
        deps = sorted(set(prev) | {d for d in reg.get("dependsOn") or [] if d in names})
        src, sync = spec["source"], spec["syncPolicy"]
        auto = sync.get("automated") or {}
        if not auto.get("selfHeal"):
            note(name, "selfHeal: false", "Flux always corrects drift at each interval")
        k = {
            "apiVersion": KAPI, "kind": "Kustomization",
            "metadata": {"name": name, "namespace": NS,
                         "labels": {**app["metadata"]["labels"], "keelson.io/wave": f"w{wave}".replace("w-", "m")}},
            "spec": {
                "interval": "10m",
                "retryInterval": sync["retry"]["backoff"]["duration"],
                "timeout": a.timeout,
                "prune": bool(auto.get("prune")),
                "wait": True,
                # Argo Applications have no finalizer: turning a module off leaves its workloads and data running.
                "deletionPolicy": "Orphan",
            },
        }
        if deps:
            k["spec"]["dependsOn"] = [{"name": d} for d in deps]
        s = k["spec"]
        if "path" in src:
            objs = build_objs(a.upstream, src["path"], src.get("kustomize", {}).get("patches", []))
            repo = (src["repoURL"], src["targetRevision"])
            git.setdefault(repo, "kubeflow-manifests" if not git else f"git-{len(git)}")
            s["sourceRef"] = {"kind": "GitRepository", "name": git[repo]}
            s["path"] = "./" + src["path"]
            kz = src.get("kustomize", {})
            if kz.get("patches"):
                s["patches"] = [translate_patch(name, p) for p in kz["patches"]]
            if kz.get("namespace"):
                s["targetNamespace"] = kz["namespace"]
            if kz.get("namePrefix"):
                s["namePrefix"] = kz["namePrefix"]
            if kz.get("nameSuffix"):
                s["nameSuffix"] = kz["nameSuffix"]
            if kz.get("commonLabels") or kz.get("commonAnnotations"):
                s["commonMetadata"] = {k2: v for k2, v in (("labels", kz.get("commonLabels")),
                                                           ("annotations", kz.get("commonAnnotations"))) if v}
                note(name, "kustomize.commonLabels", "commonMetadata sets metadata only, never selectors or pod templates")
            if kz.get("replicas"):
                note(name, "kustomize.replicas", "DROPPED: write a patch")
            ign = translate_ignore(name, spec.get("ignoreDifferences") or [], objs)
            if ign:
                s["ignore"] = ign
            shipped_ns |= {o["metadata"]["name"] for o in objs if o["kind"] == "Namespace"}
            dest = spec["destination"]["namespace"]
            bare = [f"{o['kind']}/{o['metadata']['name']}" for o in objs
                    if not o["metadata"].get("namespace") and o["kind"] in NAMESPACED]
            if bare:
                note(name, f"namespaced objects without a namespace ({', '.join(bare)}); Argo puts them in {dest}",
                     "NEEDS targetNamespace: Flux refuses them")
            uses = any(o["metadata"].get("namespace") == dest for o in objs)
            if "CreateNamespace=true" in sync["syncOptions"] and dest not in shipped_ns and uses:
                note(name, f"CreateNamespace=true for {dest}", "NEEDS a Namespace object: no earlier module ships it")
            s["healthCheckExprs"] = health_exprs() if module == "workspaces" else []
            if not s["healthCheckExprs"]:
                del s["healthCheckExprs"]
            ks.append(k)
            plan.append({"name": name, "wave": wave, "module": module})
        elif reg["source"]["type"] == "keelson" and a.components == "rendered":
            for i, part in enumerate(render_component(out, app, k)):
                ks.append(part)
                plan.append({"name": part["metadata"]["name"], "wave": wave + i / 10, "module": module})
        elif reg["source"]["type"] == "keelson":
            ks.append(helmrelease_component(out, app, k))
            plan.append({"name": name, "wave": wave, "module": module})
        else:
            note(name, "a helm-source Application", "NOT TRANSLATED by this spike")
        retry = sync["retry"]
        note("every module", f"retry limit {retry['limit']}, factor {retry['backoff']['factor']}, "
             f"maxDuration {retry['backoff']['maxDuration']}",
             "fixed retryInterval, no limit: a broken module retries forever")
        note("every module", "spec.info rows (Docs, Troubleshooting, Stability)", "DROPPED: Flux has no UI rows")
        note("every module", "spec.project", "DROPPED")

    sources = [{"apiVersion": SAPI, "kind": "GitRepository", "metadata": {"name": n, "namespace": NS},
                "spec": {"interval": "1h", "timeout": "5m", "url": url, "ref": {"tag": tag},
                         # Any non-empty ignore replaces the default, which drops *.tar.gz (model-catalog needs one).
                         "ignore": "\n".join(["/*"] + sorted({"!/" + d["spec"]["path"].split("/")[1] for d in ks
                                                              if d["spec"]["sourceRef"]["name"] == n}))}}
               for (url, tag), n in git.items()]
    if a.components == "helmrelease":
        sources.append({"apiVersion": SAPI, "kind": "OCIRepository", "metadata": {"name": "keelson-chart", "namespace": NS},
                        "spec": {"interval": "1h", "url": a.chart_url, "ref": {"tag": a.chart_tag}, "insecure": a.insecure,
                                 "layerSelector": {"mediaType": "application/vnd.cncf.helm.chart.content.v1.tar+gzip",
                                                   "operation": "copy"}}})
    # Not part of the install: e2e.sh applies this to prove the Workspace health expression.
    fixture = pathlib.Path(a.upstream) / "tests/workspace.test.kubeflow-user-example-com.yaml"
    (out / "artifact/checks/workspace").mkdir(parents=True, exist_ok=True)
    (out / "artifact/checks/workspace/workspace.yaml").write_text(fixture.read_text())
    (out / "check-workspace.yaml").write_text(dump([
        {"apiVersion": KAPI, "kind": "Kustomization", "metadata": {"name": "e2e-workspace", "namespace": NS},
         "spec": {"interval": "10m", "retryInterval": "10s", "timeout": "10m", "prune": True, "wait": True,
                  "path": "./checks/workspace", "healthCheckExprs": health_exprs(),
                  "sourceRef": {"kind": "OCIRepository", "name": "keelson-flux"}}}]))
    write_live(out, a)
    (out / "artifact/cluster/sources.yaml").write_text(dump(sources))
    (out / "artifact/cluster/kustomizations.yaml").write_text(dump(ks))
    (out / "root.yaml").write_text(dump([
        {"apiVersion": SAPI, "kind": "OCIRepository", "metadata": {"name": "keelson-flux", "namespace": NS},
         "spec": {"interval": "1h", "url": a.artifact_url, "ref": {"tag": a.artifact_tag}, "insecure": a.insecure}},
        # wait: false on purpose. A waiting root holds one of kustomize-controller's 4 workers for the whole install.
        {"apiVersion": KAPI, "kind": "Kustomization", "metadata": {"name": "keelson-root", "namespace": NS},
         "spec": {"interval": "10m", "retryInterval": "10s", "timeout": "5m", "prune": True, "path": "./cluster",
                  "sourceRef": {"kind": "OCIRepository", "name": "keelson-flux"}}}]))
    (out / "plan.json").write_text(json.dumps(plan, indent=1))
    text = "\n".join(dict.fromkeys(notes)) + "\n"
    (out / "untranslated.txt").write_text(text)
    print(f"{len(apps)} Applications -> {len(ks)} Kustomizations ({a.components} components)\n-- not 1:1 --\n{text}", end="")


NAMESPACED = {"ConfigMap", "Secret", "Service", "ServiceAccount", "Deployment", "StatefulSet", "DaemonSet", "Job", "CronJob",
              "Role", "RoleBinding", "PersistentVolumeClaim", "NetworkPolicy", "PodDisruptionBudget",
              "HorizontalPodAutoscaler", "Certificate", "Issuer", "VirtualService", "DestinationRule", "Gateway",
              "AuthorizationPolicy", "RequestAuthentication", "PeerAuthentication", "ServiceEntry", "Sidecar",
              "EnvoyFilter", "PodDefault"}


def build_objs(upstream, path, patches):
    """kustomize build of path with the Application's own patches, as Argo CD renders it."""
    import tempfile
    base = (pathlib.Path(upstream) / path).resolve()
    with tempfile.TemporaryDirectory(dir=base.parent) as t:
        rel = f"../{base.name}"
        (pathlib.Path(t) / "kustomization.yaml").write_text(yaml.safe_dump({"resources": [rel], "patches": patches}))
        return docs(run("kustomize", "build", t))


def component_objs(app):
    vals = json.dumps(app["spec"]["source"]["helm"]["valuesObject"])
    r = subprocess.run(["helm", "template", app["metadata"]["name"], str(ROOT / "charts/keelson"), "-n",
                        app["spec"]["destination"]["namespace"], "-f", "-"], input=vals, capture_output=True, text=True)
    if r.returncode:
        sys.exit(r.stderr)
    return docs(r.stdout)


def render_component(out, app, k):
    """One Kustomization per in-Application sync wave. The last one keeps the Application's name."""
    name, waves = app["metadata"]["name"], {}
    for o in component_objs(app):
        ann = o["metadata"].get("annotations") or {}
        w = int(ann.pop(WAVE, 0))
        if "Prune=false" in ann.pop(OPTS, ""):
            ann[KEEP] = "disabled"
        if ann:
            o["metadata"]["annotations"] = ann
        else:
            o["metadata"].pop("annotations", None)
        waves.setdefault(w, []).append(o)
    order, prev = sorted(waves), None
    parts = []
    for i, w in enumerate(order):
        part = copy.deepcopy(k)
        part["metadata"]["name"] = name if w == order[-1] else f"{name}-wave{i}"
        d = out / "artifact/components" / part["metadata"]["name"]
        d.mkdir(parents=True, exist_ok=True)
        (d / "objects.yaml").write_text(dump(waves[w]))
        part["spec"].update(sourceRef={"kind": "OCIRepository", "name": "keelson-flux"},
                            path=f"./components/{part['metadata']['name']}")
        if prev:
            part["spec"]["dependsOn"] = [{"name": prev}]
        if w != order[-1]:
            # Argo just retries the next wave until the profile controller has made the namespace. Here: wait for it.
            later = {o["metadata"]["namespace"] for w2 in order[i + 1:] for o in waves[w2] if o["metadata"].get("namespace")}
            part["spec"]["wait"] = False
            part["spec"]["healthChecks"] = [{"apiVersion": "v1", "kind": "Namespace", "name": n} for n in sorted(later)]
        prev = part["metadata"]["name"]
        parts.append(part)
    if len(order) > 1:
        note(name, "sync waves inside one Application", f"{len(order)} Kustomizations with a health check on the namespaces between them")
    note(name, "Argo renders the component from the chart in the cluster",
         "objects rendered ahead of time into the artifact; a values change needs a new artifact")
    return parts


def helmrelease_component(out, app, k):
    name = app["metadata"]["name"]
    hr = {"apiVersion": "helm.toolkit.fluxcd.io/v2", "kind": "HelmRelease", "metadata": {"name": name, "namespace": NS},
          "spec": {"interval": "10m", "timeout": "5m", "releaseName": name,
                   "targetNamespace": app["spec"]["destination"]["namespace"],
                   "storageNamespace": app["spec"]["destination"]["namespace"],
                   "chartRef": {"kind": "OCIRepository", "name": "keelson-chart"},
                   "driftDetection": {"mode": "enabled"},
                   "install": {"strategy": {"name": "RetryOnFailure", "retryInterval": "10s"}},
                   "upgrade": {"strategy": {"name": "RetryOnFailure", "retryInterval": "10s"}},
                   # Helm does not read Argo's Prune=false: without this, dropping a profile deletes its namespace and data.
                   "postRenderers": [{"kustomize": {"patches": [{
                       "target": {"kind": "Profile"},
                       "patch": "- op: add\n  path: /metadata/annotations/helm.sh~1resource-policy\n  value: keep\n"}]}}],
                   "values": app["spec"]["source"]["helm"]["valuesObject"]}}
    d = out / "artifact/components" / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "helmrelease.yaml").write_text(dump([hr]))
    k["spec"].update(sourceRef={"kind": "OCIRepository", "name": "keelson-flux"}, path=f"./components/{name}")
    note(name, "a HelmRelease cannot dependsOn a Kustomization", "wrapped in a Kustomization")
    note(name, "sync waves inside one Application", "LOST: Helm installs RoleBindings before the Profile that makes their namespace")
    return k


def write_live(out, a):
    """Objects for live.sh. They use their own profiles, never the scenario's."""
    def values(name, contributors):
        return {"component": "profiles", "platform": "kind", "auth": {"serviceAccountIssuers": []},
                "profiles": [{"name": name, "owner": "spike@example.com", "contributors": contributors}]}
    app = {"metadata": {"name": "one-unit"}, "spec": {"destination": {"namespace": "kubeflow"},
           "source": {"helm": {"valuesObject": values("spike-one-unit", ["bob@example.com"])}}}}
    d = out / "artifact/checks/one-unit"
    d.mkdir(parents=True, exist_ok=True)
    (d / "objects.yaml").write_text(dump(component_objs(app)))
    (out / "live-one-unit.yaml").write_text(dump([
        {"apiVersion": KAPI, "kind": "Kustomization", "metadata": {"name": "one-unit", "namespace": NS},
         "spec": {"interval": "10m", "retryInterval": "10s", "timeout": "2m", "prune": True, "wait": True,
                  "path": "./checks/one-unit", "sourceRef": {"kind": "OCIRepository", "name": "keelson-flux"}}}]))
    # (f) A HelmRelease that needs the Profile CRD, applied before any module. One with default settings, one that retries.
    hrs = [{"apiVersion": "helm.toolkit.fluxcd.io/v2", "kind": "HelmRelease", "metadata": {"name": n, "namespace": NS},
            "spec": {"interval": "10m", "releaseName": n, "targetNamespace": "default", "timeout": "2m",
                     "chartRef": {"kind": "OCIRepository", "name": "keelson-chart"}, "values": values(n, who), **extra}}
           # hr-rb fails after Helm stored a release (its RoleBinding needs the namespace the Profile makes), with defaults.
           for n, who, extra in (("hr-default", [], {}), ("hr-rb", ["bob@example.com"], {}),
                                 ("hr-retry", [], {"install": {"strategy": {"name": "RetryOnFailure", "retryInterval": "10s"}}}))]
    (out / "live-hr.yaml").write_text(dump(hrs))


if __name__ == "__main__":
    main()
