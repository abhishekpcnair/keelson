"""`gitops.engine` (#385, #392): ArgoCD output does not change. `flux` renders the upstream source and one
Kustomization per kustomize module, and fails the render, with a message that names the key or the module,
on anything it cannot honour. Run: python3 -m unittest hack/test_flux_check.py (needs helm)"""
import os
import pathlib
import re
import shutil
import subprocess
import tempfile
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
FLUX = "gitops: {engine: flux}"
KEEP_ARGO, KEEP_FLUX = "argocd.argoproj.io/sync-options: Prune=false", "kustomize.toolkit.fluxcd.io/prune: disabled"
ARGOCD_ONLY = {  # values text -> the key the message must name
    "advanced: {modules: {kserve: {appSpecOverride: {syncPolicy: {automated: {prune: false}}}}}}":
        "advanced.modules.kserve.appSpecOverride",
    "argocd: {extraSourceRepos: ['https://example.com/patches.git']}": "argocd.extraSourceRepos",
    "argocd: {destinationServer: 'https://10.0.0.1:6443'}": "argocd.destinationServer",
    "argocd: {pruneProtection: {crds: false}}": "argocd.pruneProtection.crds",
    "argocd: {pruneProtection: {pvcs: false}}": "argocd.pruneProtection.pvcs",
    "argocd: {pruneProtection: {namespaces: false}}": "argocd.pruneProtection.namespaces",
}
PROFILE = "profiles: [{name: %s, owner: a@example.com}]"


def render(*values, command="template", chart=ROOT / "charts/keelson"):
    with tempfile.TemporaryDirectory() as tmp:
        f = pathlib.Path(tmp) / "values.yaml"
        f.write_text("\n".join(values) + "\n")
        extra = ["--dry-run=client"] if command == "install" else []
        return subprocess.run(["helm", command, "keelson", str(chart), "-f", str(f), *extra],
                              capture_output=True, text=True, env={**os.environ, "KUBECONFIG": os.devnull})


def objects(*values, chart=ROOT / "charts/keelson"):
    r = render(*values, chart=chart)
    if r.returncode:
        raise AssertionError(r.stderr)
    return [d for d in yaml.safe_load_all(r.stdout) if d]


def by_name(docs, kind):
    return {d["metadata"]["name"]: d for d in docs if d["kind"] == kind}


class Engine(unittest.TestCase):
    def fails(self, want, *values):
        r = render(*values)
        self.assertNotEqual(r.returncode, 0, "the render must fail")
        self.assertIn(want, r.stderr)
        return r.stderr

    def test_argocd_is_the_default_and_changes_nothing(self):
        base = render()
        self.assertEqual(base.returncode, 0, base.stderr)
        self.assertIn("kind: Application", base.stdout)
        for values in ("gitops: {engine: argocd}", "gitops: {}", "gitops: {flux: {namespace: flux}}"):
            self.assertEqual(render(values).stdout, base.stdout, values)

    def test_secret_names_do_nothing_under_argocd(self):  # #445
        flux = "flux: {upstream: {secretRef: {name: a}}, selfSource: {secretRef: {name: b}, certSecretRef: {name: c}}}"
        self.assertEqual(render("gitops: {%s}" % flux).stdout, render().stdout)
        http = "upstream: {manifestsRepo: 'http://git.example.com/manifests'}"
        self.assertEqual(render("gitops: {%s}" % flux, http).stdout, render(http).stdout)

    def test_a_git_secret_needs_an_https_or_ssh_url(self):  # #445
        secret = "gitops: {engine: flux, flux: {upstream: {secretRef: {name: git-login}}}}"
        repo = "upstream: {manifestsRepo: '%s'}"
        for url in ("http://git.example.com/manifests", "git@git.example.com:org/manifests", "git://git.example.com/manifests"):
            err = self.fails("gitops.flux.upstream.secretRef.name: upstream.manifestsRepo must start with https:// or ssh://",
                             secret, repo % url)
            self.assertNotIn(url, err)  # the URL may hold a login
            self.assertEqual(render(FLUX, repo % url).returncode, 0, "without a Secret the render does not change")
        for url in ("https://git.example.com/manifests", "ssh://git@git.example.com/org/manifests"):
            self.assertEqual(by_name(objects(secret, repo % url), "GitRepository").popitem()[1]["spec"]["url"], url)

    def test_flux_renders_no_argocd_object(self):
        """A broken engine guard in applications.yaml or appproject.yaml must not pass (#392)."""
        for values in (FLUX, "gitops: {engine: flux, flux: {namespace: gitops}}", FLUX + "\nargocd: {namespace: cd, project: p}"):
            docs = objects(values)
            self.assertEqual({d["apiVersion"].split("/")[0] for d in docs},
                             {"source.toolkit.fluxcd.io", "kustomize.toolkit.fluxcd.io"}, values)
            self.assertEqual({d["metadata"]["namespace"] for d in docs}, {"gitops" if "gitops}" in values else "flux-system"})
            self.assertNotIn("argoproj.io", render(values).stdout)
        r = render(FLUX, command="install")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("kind: Kustomization", r.stdout)

    def test_unknown_engine_is_rejected_by_the_schema(self):
        self.fails("/gitops/engine", "gitops: {engine: fluxcd}")

    def test_argocd_only_settings_fail_under_flux_and_name_the_key(self):
        for values, key in ARGOCD_ONLY.items():
            with self.subTest(key=key):
                self.fails(key + ":", FLUX, values)
                self.assertEqual(render(values).returncode, 0, "under argocd the setting still renders")

    def test_default_argocd_settings_render_under_flux(self):
        docs = objects(FLUX, "argocd: {destinationServer: 'https://kubernetes.default.svc', "
                       "extraSourceRepos: [], pruneProtection: {crds: true, pvcs: true, namespaces: true}}")
        self.assertEqual(docs, objects(FLUX))

    def test_flux_namespace_is_a_reserved_profile_name_under_flux_only(self):
        want = 'profiles[0].name: "%s" is a system namespace'
        self.fails(want % "flux-system", "gitops: {engine: flux}", PROFILE % "flux-system")
        self.fails(want % "gitops", "gitops: {engine: flux, flux: {namespace: gitops}}", PROFILE % "gitops")
        for values in ("", "gitops: {engine: argocd}"):
            r = render(values, PROFILE % "flux-system")
            self.assertEqual(r.returncode, 0, r.stderr)


class Renderer(unittest.TestCase):
    """The Flux objects of the default modules (ADR 0012 points 1 to 5, #392)."""

    @classmethod
    def setUpClass(cls):
        cls.flux, cls.argo = objects(FLUX), objects()
        cls.ks, cls.apps = by_name(cls.flux, "Kustomization"), by_name(cls.argo, "Application")

    def test_one_kustomization_per_application_with_its_name_labels_and_order(self):
        self.assertEqual(list(self.ks), list(self.apps))
        self.assertEqual(len(self.ks), 14)
        for name, k in self.ks.items():
            self.assertEqual(k["metadata"]["labels"], self.apps[name]["metadata"]["labels"])
            self.assertEqual(k["metadata"]["namespace"], "flux-system")
            self.assertNotIn("annotations", k["metadata"])

    def test_upstream_source_carries_its_pin_in_its_name(self):
        (src,) = [d for d in self.flux if d["kind"] == "GitRepository"]
        app = self.apps["istio"]["spec"]["source"]
        self.assertEqual(src["metadata"]["name"], "keelson-upstream-" + re.sub("[^a-z0-9]+", "-", app["targetRevision"].lower()))
        self.assertEqual(src["metadata"]["labels"], {"app.kubernetes.io/part-of": "keelson"})
        self.assertEqual(src["spec"]["ref"], {"tag": app["targetRevision"]})
        self.assertEqual(src["spec"]["url"], app["repoURL"])
        self.assertEqual(src["spec"]["ignore"].split(), ["/*", "!/applications", "!/common"])
        for k in self.ks.values():
            self.assertEqual(k["spec"]["sourceRef"], {"kind": "GitRepository", "name": src["metadata"]["name"]})
        (moved,) = [d for d in objects(FLUX, "upstream: {manifestsRef: '27.03'}") if d["kind"] == "GitRepository"]
        self.assertEqual((moved["metadata"]["name"], moved["spec"]["ref"]), ("keelson-upstream-27-03", {"tag": "27.03"}))

    def test_fixed_fields_and_no_field_flux_must_not_get(self):
        fixed = {"interval": "10m", "retryInterval": "1m", "timeout": "5m", "prune": True, "deletionPolicy": "Orphan", "wait": True}
        allowed = set(fixed) | {"sourceRef", "path", "dependsOn", "patches", "ignore"}
        for name, k in self.ks.items():
            self.assertEqual({key: k["spec"][key] for key in fixed}, fixed, name)
            self.assertLessEqual(set(k["spec"]), allowed, name)  # no force, postBuild or targetNamespace
            self.assertEqual(k["spec"]["path"], "./" + self.apps[name]["spec"]["source"]["path"])

    def test_patches_are_the_argocd_ones_in_the_same_order_with_the_flux_keep_annotation(self):
        kept = 0
        for name, k in self.ks.items():
            argo = self.apps[name]["spec"]["source"].get("kustomize", {}).get("patches", [])
            got = k["spec"].get("patches", [])
            self.assertEqual([p["target"] for p in got], [p["target"] for p in argo], name)
            for a, f in zip(argo, got):
                self.assertEqual(set(f), {"target", "patch"}, name)
                if KEEP_ARGO in a["patch"]:
                    kept += 1
                    self.assertIn(KEEP_FLUX, f["patch"])
                    self.assertRegex(f["patch"], r"^# purpose: Flux never prunes .*\n# upstream: none\n# remove-when: never")
                    self.assertEqual(f["patch"].split("\napiVersion:")[1].replace(KEEP_FLUX, KEEP_ARGO), a["patch"].split("\napiVersion:")[1])
                else:
                    self.assertEqual(f, a, name)
        self.assertGreater(kept, 10)
        self.assertNotIn("argocd", render(FLUX).stdout.lower())

    def test_depends_on_is_the_registry_edges_plus_flux_after(self):
        deps = {n: [d["name"] for d in k["spec"].get("dependsOn", [])] for n, k in self.ks.items()}
        self.assertEqual(deps["cert-manager"], [])
        self.assertEqual(deps["istio"], ["istio-crds", "istio-namespace", "kubeflow-namespace"])
        self.assertEqual(deps["dashboard"], ["cert-manager-kubeflow", "istio", "kubeflow-namespace", "kubeflow-roles",
                                             "kubeflow-istio-resources", "oauth2-proxy", "dex"])
        for name, edges in deps.items():
            self.assertLessEqual(set(edges), set(self.ks) - {name}, name)
            self.assertEqual(len(edges), len(set(edges)), name)

    def test_an_edge_to_a_module_that_is_not_rendered_is_dropped(self):
        off = by_name(objects(FLUX, "workspaces: {kinds: []}"), "Kustomization")  # the translation skips workspace-kinds
        self.assertNotIn("workspace-kinds", off)
        with edited("workspaces.yaml", lambda m: m["flux"].update(after=["workspace-kinds", "pipelines"])) as chart:
            on = by_name(objects(FLUX, chart=chart), "Kustomization")["workspaces"]["spec"]["dependsOn"]
            self.assertEqual([d["name"] for d in on][-2:], ["workspace-kinds", "pipelines"])
            for values in ("workspaces: {kinds: []}", "modules: {workspace-kinds: {enabled: false}}"):
                off = by_name(objects(FLUX, values, chart=chart), "Kustomization")["workspaces"]["spec"]["dependsOn"]
                self.assertEqual([d["name"] for d in off][-2:], ["dashboard", "pipelines"], values)

    def test_patch_order_is_translation_then_keep_then_after_keep(self):
        cm = lambda name: {"target": {"kind": "ConfigMap", "name": name}, "patch": "- {op: remove, path: /data/%s}" % name}
        with edited("dex.yaml", lambda m: m["translations"].append("probe"), probe={"patches": [cm("first")], "afterKeep": [cm("last")]}) as chart:
            got = by_name(objects(FLUX, chart=chart), "Kustomization")["dex"]["spec"]["patches"]
            argo = by_name(objects(chart=chart), "Application")["dex"]["spec"]["source"]["kustomize"]["patches"]
        self.assertEqual([p["target"] for p in got], [p["target"] for p in argo])
        keep = [i for i, p in enumerate(got) if KEEP_FLUX in p["patch"]]
        self.assertEqual(len(keep), 2)  # dex keeps CRDs and Namespaces
        self.assertEqual((got[keep[0] - 1], got[-1]), (cm("first"), cm("last")))
        self.assertEqual(keep[-1], len(got) - 2)

    def test_an_edge_to_a_unit_of_another_kind_is_dropped(self):
        """Flux orders inside one kind only (ADR 0012 point 4). No HelmRelease renders yet, so the helper is called directly."""
        call = ('{{ include "keelson.flux.dependsOn" (dict "kind" "%s" "module" (dict "dependsOn" (list "a" "b" "gone") "flux" (dict "after" (list "c" "a")))'
                ' "units" (list (dict "name" "a" "kind" "Kustomization" "module" "a") (dict "name" "b-1" "kind" "HelmRelease" "module" "b")'
                ' (dict "name" "c-x" "kind" "Kustomization" "module" "c") (dict "name" "c-y" "kind" "Kustomization" "module" "c"))) | fromYaml | toJson }}')
        with edited("dex.yaml", lambda m: None) as chart:
            (chart / "templates/zz-probe.yaml").write_text("ks: %s\nhr: %s\n" % (call % "Kustomization", call % "HelmRelease"))
            r = render(FLUX, chart=chart)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('ks: {"names":["a","c-x","c-y"]}\nhr: {"names":["b-1"]}\n', r.stdout)

    def test_ignore_is_the_json_pointers_by_rule_and_flux_ignore_for_jq(self):
        hook = {"group": "admissionregistration.k8s.io", "kind": "MutatingWebhookConfiguration",
                "name": "poddefaults-webhook-mutating-webhook-configuration"}
        role = {"group": "rbac.authorization.k8s.io", "kind": "ClusterRole"}
        self.assertEqual(self.ks["dashboard"]["spec"]["ignore"], [
            {"target": hook, "paths": ["/webhooks/0/clientConfig/caBundle"]},
            {"target": {**role, "name": "poddefaults-webhook-kubeflow-poddefaults-admin"}, "paths": ["/rules"]},
            {"target": {**role, "name": "poddefaults-webhook-kubeflow-poddefaults-edit"}, "paths": ["/rules"]}])
        self.assertEqual(self.ks["istio"]["spec"]["ignore"], [{
            "target": {"group": "admissionregistration.k8s.io", "kind": "ValidatingWebhookConfiguration", "name": "istio-validator-istio-system"},
            "paths": ["/webhooks/0/failurePolicy", "/webhooks/0/clientConfig/caBundle"]}])
        for name, k in self.ks.items():  # every ArgoCD entry has a Flux entry for the same object
            argo = [(d.get("group", ""), d["kind"], d.get("name")) for d in self.apps[name]["spec"].get("ignoreDifferences", [])]
            got = [(d["target"].get("group", ""), d["target"]["kind"], d["target"].get("name")) for d in k["spec"].get("ignore", [])]
            self.assertEqual(got, argo, name)
        self.assertEqual(sum(len(k["spec"].get("ignore", [])) for k in self.ks.values()), 13)

    def test_flux_timeout_from_the_module_file(self):
        with edited("pipelines.yaml", lambda m: m["flux"].update(timeout="15m")) as chart:
            ks = by_name(objects(FLUX, chart=chart), "Kustomization")
            self.assertEqual((ks["pipelines"]["spec"]["timeout"], ks["dashboard"]["spec"]["timeout"]), ("15m", "5m"))

    def test_slug_and_version_helpers(self):
        with edited("dex.yaml", lambda m: None) as chart:
            meta = chart / "Chart.yaml"
            meta.write_text(re.sub(r"(?m)^version: .*$", "version: 0.6.0-rc.1+31c61bea2989", meta.read_text()))
            (chart / "templates/zz-probe.yaml").write_text(
                'probe: {{ include "keelson.flux.slug" "V1.2_rc+7" }} {{ include "keelson.flux.slug" 26 }} {{ include "keelson.flux.version" . }}\n')
            r = render(FLUX, chart=chart)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("probe: v1-2-rc-7 26 0.6.0-rc.1\n", r.stdout)


class edited:
    """A copy of the chart with one module file changed by `change(module)`; the context value is the copy's path."""

    def __init__(self, file, change, probe=None):
        self.file, self.change, self.probe = file, change, probe

    def __enter__(self):
        self.tmp = tempfile.TemporaryDirectory()
        chart = pathlib.Path(self.tmp.name) / "keelson"
        shutil.copytree(ROOT / "charts/keelson", chart)
        module = yaml.safe_load((chart / "modules" / self.file).read_text())
        self.change(module)
        (chart / "modules" / self.file).write_text(yaml.safe_dump(module))
        if self.probe is not None:  # a `probe` translation that returns this dict; it alone may return afterKeep
            engine = chart / "templates/_engine.tpl"
            text = engine.read_text()
            for old, new in (('"clusterLocalGateway" -}}', '"clusterLocalGateway" "probe" -}}'), ('(ne . "hub")', '(ne . "probe")')):
                assert text.count(old) == 1, old
                text = text.replace(old, new)
            engine.write_text(text)
            (chart / "templates/_translate_probe.tpl").write_text(
                '{{- define "keelson.translate.probe" -}}\n{{ `%s` }}\n{{- end -}}\n' % yaml.safe_dump(self.probe))
        return chart

    def __exit__(self, *exc):
        self.tmp.cleanup()


class FailClosed(unittest.TestCase):
    """Anything the Flux renderer cannot honour fails the render and names its cause (ADR 0012 point 1)."""

    def fails(self, want, *values, chart=ROOT / "charts/keelson"):
        r = render(FLUX, *values, chart=chart)
        self.assertNotEqual(r.returncode, 0, "the render must fail")
        self.assertIn(want, r.stderr)
        self.assertEqual(render(*values, chart=chart).returncode, 0, "under argocd the same input renders")

    def edit_fails(self, want, file, change, *values):
        with edited(file, change) as chart:
            self.fails(want, *values, chart=chart)

    def test_a_module_that_is_not_ported_fails_and_is_named(self):
        self.fails("modules.katib.enabled: module katib is not ported to gitops.engine: flux", "modules: {katib: {enabled: true}}")
        self.edit_fails("module dex is not ported", "dex.yaml", lambda m: m.pop("flux"))
        self.edit_fails("module dex is not ported", "dex.yaml", lambda m: m.update(flux=None))
        self.edit_fails("modules/dex.yaml: flux must be a map", "dex.yaml", lambda m: m.update(flux=["after"]))

    def test_a_module_that_values_turn_on_does_not_name_its_switch(self):
        r = render(FLUX, "profiles: [{name: team-a, owner: a@example.com, mlflow: {enabled: true}}]")
        self.assertIn("module keelson-mlflow is not ported to gitops.engine: flux yet (ADR 0012 point 14). Values under profiles turn it on "
                      "(docs/modules/mlflow.md). Remove the values that turn it on", r.stderr)
        self.assertNotIn("modules.keelson-mlflow.enabled", r.stderr)

    def test_require_jwt_is_checked_under_flux_too(self):
        """A security setting for a module that is not ported must not be accepted and then ignored (ADR 0012 point 1)."""
        jwt = "auth: {clusterLocalGateway: {requireJwt: true}}"
        for values in ((FLUX, jwt), (FLUX, jwt, "platform: kind"), (jwt,)):
            r = render(*values)
            self.assertNotEqual(r.returncode, 0, values)
            self.assertIn("auth.clusterLocalGateway.requireJwt needs modules.cluster-local-gateway.enabled: true", r.stderr)
        r = render(FLUX, jwt, "modules: {cluster-local-gateway: {enabled: true}}")
        self.assertIn("module cluster-local-gateway is not ported to gitops.engine: flux", r.stderr)
        self.assertEqual(objects(FLUX, "auth: {clusterLocalGateway: {requireJwt: false}}"), objects(FLUX))

    def test_a_patch_flux_cannot_carry_fails(self):
        target = {"kind": "ConfigMap", "name": "dex"}
        for patch, want in (({"target": target, "patch": "- {op: remove, path: /data/x}", "options": {"allowNameChange": True}},
                             "module dex: patch 0 under gitops.engine: flux.options: not allowed (allowed: patch, target)"),
                            ({"target": target, "patch": "metadata: {annotations: {argocd.argoproj.io/sync-options: Replace=true}}"},
                             "module dex: patch 0 writes an argocd.argoproj.io annotation")):
            with edited("dex.yaml", lambda m: m.update(translations=["probe"]), probe={"patches": [patch]}) as chart:
                self.fails(want, chart=chart)

    def test_a_translated_namespace_fails(self):
        """It would need targetNamespace. Only model-registry does this, and it needs profiles, so the helper is called directly."""
        call = ('{{- if eq ((.Values.gitops).engine | default "argocd") "flux" }}{{- range (include "keelson.enabledModules" . | fromYaml).modules }}'
                '{{- if eq .name "dex" }}\nprobe: {{ include "keelson.flux.kustomization" (dict "root" $ "module" (merge (dict %s) .) "units" list) | fromYaml | toJson }}'
                '{{- end }}{{- end }}{{- end }}\n')
        with edited("dex.yaml", lambda m: None) as chart:
            (chart / "templates/zz-probe.yaml").write_text(call % "")
            self.assertIn('\nprobe: {"deletionPolicy":"Orphan"', render(FLUX, chart=chart).stdout)  # the probe itself renders
            (chart / "templates/zz-probe.yaml").write_text(call % '"kustomizeNamespace" "team-a"')
            self.fails("module dex: its translation moves it to namespace team-a, which gitops.engine: flux cannot do yet", chart=chart)

    def test_unknown_or_bad_flux_keys_fail(self):
        self.edit_fails("modules/dashboard.yaml: flux.afterr: not allowed (allowed: after, ignore, releases, timeout)",
                        "dashboard.yaml", lambda m: m["flux"].update(afterr=m["flux"].pop("after")))
        self.edit_fails('modules/dashboard.yaml: flux.after: "dexx" is not a module', "dashboard.yaml", lambda m: m["flux"].update(after=["dexx"]))
        self.edit_fails("modules/dashboard.yaml: flux.after must be a list", "dashboard.yaml", lambda m: m["flux"].update(after="dex"))
        self.edit_fails("modules/dex.yaml: flux.timeout", "dex.yaml", lambda m: m["flux"].update(timeout=5))
        self.edit_fails("modules/dex.yaml: flux.ignore must be a list", "dex.yaml", lambda m: m["flux"].update(ignore={}))

    def test_a_jq_entry_needs_its_flux_ignore_entry(self):
        want = ("modules/istio.yaml: ignoreDifferences[0] (ValidatingWebhookConfiguration istio-validator-istio-system) uses "
                "jqPathExpressions; add its JSON pointers under flux.ignore")
        self.edit_fails(want, "istio.yaml", lambda m: m["flux"].pop("ignore"))
        self.edit_fails(want, "istio.yaml", lambda m: m["flux"].update(ignore=[]))
        self.edit_fails("modules/istio.yaml: flux.ignores: not allowed", "istio.yaml", lambda m: m["flux"].update(ignores=m["flux"].pop("ignore")))
        for key, bad in (("name", "istio-validator"), ("kind", "MutatingWebhookConfiguration"), ("group", "admissionregistration")):
            self.edit_fails(want, "istio.yaml", lambda m, key=key, bad=bad: m["flux"]["ignore"][0]["target"].update({key: bad}))

    def test_a_flux_ignore_entry_must_match_and_be_well_formed(self):
        extra = {"target": {"group": "", "kind": "ConfigMap", "name": "x"}, "paths": ["/data"]}
        self.edit_fails("modules/dex.yaml: flux.ignore[0] (ConfigMap x) matches no jqPathExpressions entry of ignoreDifferences",
                        "dex.yaml", lambda m: m["flux"].update(ignore=[extra]))
        for change, want in ((lambda e: e.pop("paths"), "flux.ignore[0].paths must be a non-empty list of JSON pointers"),
                             (lambda e: e.update(paths=["webhooks/0"]), "flux.ignore[0].paths must be a non-empty list of JSON pointers"),
                             (lambda e: e.update(path=[]), "flux.ignore[0].path: not allowed"),
                             (lambda e: e["target"].pop("kind"), "flux.ignore[0].target must be a map with a kind")):
            self.edit_fails("modules/istio.yaml: " + want, "istio.yaml", lambda m, change=change: change(m["flux"]["ignore"][0]))

    def test_managed_fields_managers_has_no_flux_form(self):
        entry = {"group": "apps", "kind": "Deployment", "name": "dex", "managedFieldsManagers": ["kube-controller-manager"]}
        self.edit_fails("modules/dex.yaml: ignoreDifferences[0] (Deployment dex) uses managedFieldsManagers", "dex.yaml",
                        lambda m: m.update(ignoreDifferences=[entry]))


if __name__ == "__main__":
    unittest.main()
