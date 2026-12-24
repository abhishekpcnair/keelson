#!/usr/bin/env python3
"""SPIKE (#369), never merged: the HelmReleases of ADR 0012 points 3, 4 and 6, for hr-live.sh.

hr_gen.py modules OUT_DIR                       the chart source plus only the Kustomizations `dashboard` needs
hr_gen.py releases URL TAG MODE [PREFIX] PROFILES_JSON
   MODE split   keelson-profiles (Profile, kept) and keelson-profiles-access (the rest, nothing kept)
        single  one release with everything, Profile kept
        nokeep  split, but without the keep patch (control)
hr_gen.py probe URL TAG                         two releases of a PVC + ConfigMap chart: PVC kept, and control
"""
import json
import pathlib
import sys

import yaml

NS = "flux-system"
HEAD = "# purpose: spike\n# upstream: none\n# remove-when: spike ends\n"
API = {"Profile": "kubeflow.org/v1", "RoleBinding": "rbac.authorization.k8s.io/v1",
       "AuthorizationPolicy": "security.istio.io/v1beta1", "RequestAuthentication": "security.istio.io/v1beta1",
       "PersistentVolumeClaim": "v1"}
ACCESS = ["RoleBinding", "AuthorizationPolicy", "RequestAuthentication"]


def drop(kind):   # kind-only target, as ADR point 6
    return {"target": {"kind": kind},
            "patch": f"{HEAD}$patch: delete\napiVersion: {API[kind]}\nkind: {kind}\nmetadata:\n  name: ignored\n"}


def keep(kind):
    return {"target": {"kind": kind},
            "patch": f"{HEAD}apiVersion: {API[kind]}\nkind: {kind}\nmetadata:\n  name: ignored\n"
                     "  annotations:\n    helm.sh/resource-policy: keep\n"}


def source(name, url, tag):
    return {"apiVersion": "source.toolkit.fluxcd.io/v1", "kind": "OCIRepository", "metadata": {"name": name, "namespace": NS},
            "spec": {"interval": "1h", "url": url, "ref": {"tag": tag}, "insecure": True, "layerSelector": {
                "mediaType": "application/vnd.cncf.helm.chart.content.v1.tar+gzip", "operation": "copy"}}}


def release(name, src, target, patches, values):
    strategy = {"strategy": {"name": "RetryOnFailure", "retryInterval": "30s"}}
    spec = {"interval": "10m", "timeout": "5m", "releaseName": name, "targetNamespace": target,
            "chartRef": {"kind": "OCIRepository", "name": src}, "install": strategy, "upgrade": strategy,
            "driftDetection": {"mode": "enabled"}, "values": values}
    if patches:
        spec["postRenderers"] = [{"kustomize": {"patches": patches}}]
    return {"apiVersion": "helm.toolkit.fluxcd.io/v2", "kind": "HelmRelease",
            "metadata": {"name": name, "namespace": NS, "labels": {"app.kubernetes.io/part-of": "keelson"}}, "spec": spec}


def out(objs):
    print(yaml.safe_dump_all(objs, sort_keys=False, width=4096), end="")


mode = sys.argv[1]
if mode == "modules":
    d = pathlib.Path(sys.argv[2]) / "artifact/cluster"
    ks = {k["metadata"]["name"]: k for k in yaml.safe_load_all((d / "kustomizations.yaml").read_text())}
    want, todo = set(), ["dashboard"]
    while todo:
        n = todo.pop()
        if n not in want:
            want.add(n)
            todo += [x["name"] for x in ks[n]["spec"].get("dependsOn", [])]
    out([s for s in yaml.safe_load_all((d / "sources.yaml").read_text()) if s["kind"] == "GitRepository"] + [ks[n] for n in sorted(want)])
elif mode == "releases":
    url, tag, how, prefix, profiles = sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5], json.loads(sys.argv[6])
    vals = {"component": "profiles", "platform": "kind", "auth": {"serviceAccountIssuers": []}, "profiles": profiles}
    objs = [source("keelson-chart", url, tag)]
    if how == "single":
        objs.append(release(prefix, "keelson-chart", "kubeflow", [keep("Profile")], vals))
    else:
        objs.append(release(prefix, "keelson-chart", "kubeflow",
                            [drop(k) for k in ACCESS] + ([keep("Profile")] if how == "split" else []), vals))
        objs.append(release(f"{prefix}-access", "keelson-chart", "kubeflow", [drop("Profile")], vals))
    out(objs)
elif mode == "probe":
    out([source("probe-chart", sys.argv[2], sys.argv[3]),
         release("probe-keep", "probe-chart", "default", [keep("PersistentVolumeClaim")], {}),
         release("probe-control", "probe-chart", "default", [], {})])
