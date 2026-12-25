"""The two in-cluster guards of `gitops.engine: flux` (#397, ADR 0012 point 8). `lookup` needs an API server, so
most cases run `helm install --dry-run=server` against a small stub. No case here is a `helm upgrade`. Two checks
cover that path on a real cluster: tests/e2e/flux/50-engine-guard.sh for the engine-change guard, and
55-old-flux-guard.sh for the old-Flux guard. Run: python3 -m unittest hack/test_flux_guard.py (needs helm)"""
import http.server
import json
import os
import pathlib
import subprocess
import tempfile
import threading
import unittest

CHART = pathlib.Path(__file__).resolve().parent.parent / "charts/keelson"
KS_CRD = "/apis/apiextensions.k8s.io/v1/customresourcedefinitions/kustomizations.kustomize.toolkit.fluxcd.io"
APPS = "/apis/argoproj.io/v1alpha1/applications"   # every namespace: ArgoCD need not run in argocd.namespace (#429)
OLD_FLUX = "gitops.engine: flux needs Flux 2.9 or newer: the Kustomization CRD in this cluster has no spec."
MANAGED = "ArgoCD already manages Keelson in this cluster (Application dex in namespace %s)"


def crd(*fields, version="v1"):
    schema = {"openAPIV3Schema": {"properties": {"spec": {"properties": {f: {} for f in ("prune", *fields)}}}}}
    return {"apiVersion": "apiextensions.k8s.io/v1", "kind": "CustomResourceDefinition", "metadata": {"name": KS_CRD.rsplit("/", 1)[1]},
            "spec": {"versions": [{"name": version, "schema": schema}, {"name": "v1beta2", "schema": {}}]}}


def apps(*labels, ns="argocd"):
    return {"apiVersion": "argoproj.io/v1alpha1", "kind": "ApplicationList", "metadata": {}, "items": [
        {"apiVersion": "argoproj.io/v1alpha1", "kind": "Application", "metadata": {"name": "dex", "namespace": ns, **({"labels": lb} if lb else {})}}
        for lb in labels]}


NEW_FLUX = {KS_CRD: crd("deletionPolicy", "ignore")}
KEELSON = {"app.kubernetes.io/part-of": "keelson"}


class Stub:
    """An API server that serves discovery, `objects` (path -> object) and 404 for the rest. It serves the ArgoCD
    group only when an object in it is given. `seen` holds every path that was read."""

    def __init__(self, objects):
        self.seen = seen = []
        kinds = {"apiextensions.k8s.io/v1": {"customresourcedefinitions": "CustomResourceDefinition"},
                 "kustomize.toolkit.fluxcd.io/v1": {"kustomizations": "Kustomization"},
                 "source.toolkit.fluxcd.io/v1": {"gitrepositories": "GitRepository"}}
        if any("/argoproj.io/" in p for p in objects):
            kinds["argoproj.io/v1alpha1"] = {"applications": "Application", "appprojects": "AppProject"}
        paths = {"/version": {"major": "1", "minor": "37", "gitVersion": "v1.37.0"}, "/api": {"kind": "APIVersions", "versions": ["v1"]},
                 "/api/v1": {"kind": "APIResourceList", "groupVersion": "v1", "resources": []},
                 "/apis": {"kind": "APIGroupList", "apiVersion": "v1", "groups": [
                     {"name": gv.split("/")[0], "versions": [{"groupVersion": gv, "version": gv.split("/")[1]}],
                      "preferredVersion": {"groupVersion": gv, "version": gv.split("/")[1]}} for gv in kinds]}, **objects}
        for gv, served in kinds.items():
            paths["/apis/" + gv] = {"kind": "APIResourceList", "apiVersion": "v1", "groupVersion": gv, "resources": [
                {"name": plural, "singularName": "", "namespaced": plural != "customresourcedefinitions", "kind": kind, "verbs": ["get", "list"]}
                for plural, kind in served.items()]}

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                path = self.path.split("?")[0]
                seen.append(path)
                body = paths.get(path)
                data = json.dumps(body or {"kind": "Status", "apiVersion": "v1", "status": "Failure", "reason": "NotFound", "code": 404}).encode()
                self.send_response(200 if body else 404)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)

    def __enter__(self):
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *_):
        self.server.shutdown()
        self.server.server_close()


def helm(stub, *args):
    """`helm <args>` for the chart against the stub, with no other cluster or helm state in reach."""
    with tempfile.TemporaryDirectory() as tmp:
        config = pathlib.Path(tmp) / "config"
        url = "http://127.0.0.1:%d" % stub.server.server_port if stub else "http://127.0.0.1:1"
        config.write_text(json.dumps({"apiVersion": "v1", "kind": "Config", "current-context": "stub",
                                      "clusters": [{"name": "stub", "cluster": {"server": url}}], "users": [],
                                      "contexts": [{"name": "stub", "context": {"cluster": "stub", "user": ""}}]}))
        env = {k: v for k, v in os.environ.items() if k.lower() not in ("http_proxy", "https_proxy", "all_proxy")}
        return subprocess.run(["helm", *args], capture_output=True, text=True, timeout=120,
                              env={**env, "KUBECONFIG": str(config), "HOME": tmp})


class InCluster(unittest.TestCase):
    def install(self, objects, *flags, engine="flux"):
        """(result, paths read) of a server-side dry-run install."""
        with Stub(objects) as stub:
            r = helm(stub, "install", "keelson", str(CHART), "--dry-run=server", "--disable-openapi-validation", "--set", f"gitops.engine={engine}", *flags)
        return r, stub.seen

    def passes(self, objects, *flags, **kw):
        r, seen = self.install(objects, *flags, **kw)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r, seen

    def fails(self, want, objects, *flags):
        r, _ = self.install(objects, *flags)
        self.assertNotEqual(r.returncode, 0, "the render must fail")
        self.assertIn(want, r.stderr)

    def test_current_flux_without_argocd_passes_and_never_reads_applications(self):
        r, seen = self.passes(NEW_FLUX)
        self.assertIn("kind: Kustomization", r.stdout)
        self.assertIn(KS_CRD, seen)
        self.assertFalse([p for p in seen if "argoproj.io" in p])

    def test_no_kustomization_crd_is_not_an_old_flux(self):
        _, seen = self.passes({})
        self.assertIn(KS_CRD, seen)

    def test_an_old_flux_fails_and_names_the_missing_field(self):
        self.fails(OLD_FLUX + "deletionPolicy", {KS_CRD: crd()})
        self.fails(OLD_FLUX + "ignore", {KS_CRD: crd("deletionPolicy")})   # Flux 2.8
        self.fails(OLD_FLUX + "deletionPolicy", {KS_CRD: crd("deletionPolicy", "ignore", version="v1beta1")})

    def test_a_keelson_application_fails_in_any_namespace_and_names_it(self):
        self.fails(MANAGED % "argocd", {**NEW_FLUX, APPS: apps(None, {"app.kubernetes.io/part-of": "other"}, KEELSON)})
        self.fails(MANAGED % "gitops-tools", {**NEW_FLUX, APPS: apps(KEELSON, ns="gitops-tools")})   # argocd.namespace is still argocd
        self.fails(MANAGED % "cd", {**NEW_FLUX, APPS: apps(KEELSON, ns="cd")}, "--set", "argocd.namespace=elsewhere")

    def test_other_applications_do_not_matter(self):
        for found in (apps(), apps(None, {"app.kubernetes.io/part-of": "other"})):
            _, seen = self.passes({**NEW_FLUX, APPS: found})
            self.assertIn(APPS, seen)

    def test_the_argocd_engine_reads_nothing(self):
        r, seen = self.passes({KS_CRD: crd(), APPS: apps(KEELSON)}, engine="argocd")
        self.assertIn("kind: Application", r.stdout)
        self.assertFalse([p for p in seen if p == KS_CRD or p.endswith("/applications")])


class Offline(unittest.TestCase):
    def test_not_guarded_see_adr_0012_point_8(self):
        """NOT cover: this is how ArgoCD renders a root Application. `lookup` answers nothing, so the render succeeds
        also where Keelson Applications exist. Only the docs stop that move."""
        base = ("template", "keelson", str(CHART), "--set", "gitops.engine=flux")
        plain, argo = helm(None, *base), helm(None, *base, "--api-versions", "argoproj.io/v1alpha1/Application")
        self.assertEqual((plain.returncode, argo.returncode), (0, 0), plain.stderr + argo.stderr)
        self.assertIn("kind: Kustomization", plain.stdout)
        self.assertEqual(plain.stdout, argo.stdout)


if __name__ == "__main__":
    unittest.main()
