"""Flux HelmReleases (#393, ADR 0012 points 3, 6 and 7): a `keelson` module is the Keelson chart in component
mode, one HelmRelease per `flux.releases` entry. The split test builds each release's post-render patches with
kustomize, as helm-controller does. Run: python3 -m unittest hack/test_flux_helm.py (needs helm and kustomize)"""
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import kustomize_run  # noqa: E402
from test_flux_check import FLUX, ROOT, by_name, edited, objects, render  # noqa: E402

CHART = ROOT / "charts/keelson"
PROFILE = "profiles: [{name: team-a, owner: a@example.com, contributors: [b@example.com]}]"
TLS = "domain: kubeflow.example.com\ntls: {issuer: selfsigned}"
KEEP = "helm.sh/resource-policy"
KUSTOMIZE = os.environ.get("KUSTOMIZE", "kustomize")
HEADER = ("# purpose: ", "# upstream: ", "# remove-when: ")


def patches(release):
    renderers = release["spec"].get("postRenderers", [])
    assert len(renderers) <= 1 and all(set(r) == {"kustomize"} and set(r["kustomize"]) == {"patches"} for r in renderers)
    return renderers[0]["kustomize"]["patches"] if renderers else []


def actions(release):
    """[(delete or keep, target kind)] of a release's patches, in order."""
    return [("delete" if "$patch: delete" in p["patch"] else "keep", p["target"]["kind"]) for p in patches(release)]


def post_render(manifest: str, release) -> list:
    """The chart output after a release's post-render patches: what helm-controller hands to Helm."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = pathlib.Path(tmp)
        (tmp / "all.yaml").write_text(manifest)
        (tmp / "kustomization.yaml").write_text(yaml.safe_dump({"resources": ["all.yaml"], "patches": patches(release)}))
        r = kustomize_run.build(KUSTOMIZE, tmp)
    if r.returncode:
        raise AssertionError(r.stderr)
    return [d for d in yaml.safe_load_all(r.stdout) if d]


def ident(doc):
    return (doc["apiVersion"], doc["kind"], doc["metadata"].get("namespace"), doc["metadata"]["name"])


def kept(doc):
    return (doc["metadata"].get("annotations") or {}).get(KEEP) == "keep"


def copy_chart(tmp, **modules):
    """A copy of the chart with these module files written (file stem -> module)."""
    chart = pathlib.Path(tmp) / "keelson"
    shutil.copytree(CHART, chart)
    for name, module in modules.items():
        (chart / "modules" / f"{name}.yaml").write_text(yaml.safe_dump(module))
    return chart


class Releases(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.flux, cls.argo = objects(FLUX, PROFILE, TLS), objects(PROFILE, TLS)
        cls.hr, cls.apps = by_name(cls.flux, "HelmRelease"), by_name(cls.argo, "Application")

    def test_one_chart_source_named_after_its_version(self):
        version = yaml.safe_load((CHART / "Chart.yaml").read_text())["version"]
        sources = by_name(self.flux, "OCIRepository")
        name = "keelson-chart-" + version.replace(".", "-")
        self.assertEqual(list(sources), [name])
        self.assertEqual(sources[name]["metadata"]["namespace"], "flux-system")
        self.assertEqual(sources[name]["spec"], {
            "interval": "60m", "timeout": "5m", "url": "oci://ghcr.io/abhishekpcnair/charts/keelson", "ref": {"tag": version},
            "layerSelector": {"mediaType": "application/vnd.cncf.helm.chart.content.v1.tar+gzip", "operation": "copy"}})
        for hr in self.hr.values():
            self.assertEqual(hr["spec"]["chartRef"], {"kind": "OCIRepository", "name": name})

    def test_no_keelson_module_means_no_chart_source_and_no_release(self):
        docs = objects(FLUX)
        self.assertEqual({d["kind"] for d in docs}, {"GitRepository", "Kustomization"})

    def test_releases_are_the_module_files_entries(self):
        self.assertEqual(sorted(self.hr), ["keelson-profiles", "keelson-profiles-access", "keelson-tls"])
        for name, hr in self.hr.items():
            module = "keelson-tls" if name == "keelson-tls" else "keelson-profiles"
            self.assertEqual(hr["metadata"]["labels"], self.apps[module]["metadata"]["labels"])
            self.assertEqual(hr["metadata"]["namespace"], "flux-system")
            self.assertEqual(hr["spec"]["releaseName"], name)
            self.assertEqual(hr["spec"]["targetNamespace"], self.apps[module]["spec"]["destination"]["namespace"])

    def test_values_are_the_applications_values_and_equal_in_every_release(self):
        for name, module in (("keelson-profiles", "keelson-profiles"), ("keelson-profiles-access", "keelson-profiles"),
                             ("keelson-tls", "keelson-tls")):
            self.assertEqual(self.hr[name]["spec"]["values"], self.apps[module]["spec"]["source"]["helm"]["valuesObject"])

    def test_fixed_fields_and_no_field_a_release_must_not_get(self):
        retry = {"strategy": {"name": "RetryOnFailure", "retryInterval": "30s"}}
        for name, hr in self.hr.items():
            spec = hr["spec"]
            self.assertEqual({k: spec[k] for k in ("interval", "timeout", "install", "upgrade", "driftDetection")},
                             {"interval": "10m", "timeout": "5m", "install": retry, "upgrade": retry, "driftDetection": {"mode": "enabled"}})
            self.assertEqual(set(spec), {"chartRef", "releaseName", "targetNamespace", "interval", "timeout", "install", "upgrade",
                                         "driftDetection", "values", "postRenderers"}, name)

    def test_flux_timeout_reaches_every_release_of_the_module_only(self):
        with edited("keelson-profiles.yaml", lambda m: m["flux"].update(timeout="17m")) as chart:
            hr = by_name(objects(FLUX, PROFILE, TLS, chart=chart), "HelmRelease")
        self.assertEqual({n: h["spec"]["timeout"] for n, h in hr.items()},
                         {"keelson-profiles": "17m", "keelson-profiles-access": "17m", "keelson-tls": "5m"})

    def test_a_namespace_that_looks_like_a_number_stays_a_string(self):
        docs = objects('gitops: {engine: flux, flux: {namespace: "123"}}', PROFILE, TLS)
        self.assertEqual({d["kind"] for d in docs}, {"GitRepository", "Kustomization", "OCIRepository", "HelmRelease"})
        self.assertEqual([d["metadata"]["namespace"] for d in docs], ["123"] * len(docs))

    def test_patches_split_the_kinds_and_keep_what_the_module_file_says(self):
        access = ["RoleBinding", "AuthorizationPolicy", "RequestAuthentication"]
        self.assertEqual(actions(self.hr["keelson-profiles"]), [("delete", k) for k in access] + [("keep", "Profile")])
        self.assertEqual(actions(self.hr["keelson-profiles-access"]), [("delete", "Profile")])
        self.assertEqual(actions(self.hr["keelson-tls"]), [("keep", ".*")])

    def test_every_patch_starts_with_the_three_header_lines_and_targets_only_a_kind(self):
        for name, hr in self.hr.items():
            for p in patches(hr):
                lines = p["patch"].splitlines()
                self.assertEqual([lines[i].startswith(h) for i, h in enumerate(HEADER)], [True] * 3, (name, lines[:3]))
                self.assertEqual(set(p), {"patch", "target"})
                self.assertEqual(set(p["target"]), {"kind"})

    def test_insecure_is_written_only_when_set_and_does_nothing_under_argocd(self):
        on = "keelson: {selfSource: {repoURL: 'registry.local:5000/charts', chart: keelson, insecure: true}}"
        source = by_name(objects(FLUX, PROFILE, on), "OCIRepository").popitem()[1]
        self.assertEqual((source["spec"]["insecure"], source["spec"]["url"]), (True, "oci://registry.local:5000/charts/keelson"))
        off = on.replace("insecure: true", "insecure: false")
        self.assertNotIn("insecure", by_name(objects(FLUX, PROFILE, off), "OCIRepository").popitem()[1]["spec"])
        self.assertEqual(render(PROFILE, on).stdout, render(PROFILE, off).stdout)
        self.assertIn("/keelson/selfSource/insecure", render(FLUX, PROFILE, on.replace("true", "'yes'")).stderr)

    def test_secret_names_reach_the_two_sources_and_nothing_else(self):  # #445
        names = ("gitops: {engine: flux, flux: {upstream: {secretRef: {name: git-login}}, "
                 "selfSource: {secretRef: {name: '123'}, certSecretRef: {name: ca.internal}}}}")
        docs = objects(names, PROFILE, TLS)
        git = by_name(docs, "GitRepository").popitem()[1]["spec"]
        oci = by_name(docs, "OCIRepository").popitem()[1]["spec"]
        self.assertEqual(git.pop("secretRef"), {"name": "git-login"})
        self.assertEqual((oci.pop("secretRef"), oci.pop("certSecretRef")), ({"name": "123"}, {"name": "ca.internal"}))
        self.assertEqual(docs, self.flux)

    def test_each_secret_name_stands_alone(self):  # #445
        for path, kind, field in (("upstream: {secretRef", "GitRepository", "secretRef"),
                                  ("selfSource: {secretRef", "OCIRepository", "secretRef"),
                                  ("selfSource: {certSecretRef", "OCIRepository", "certSecretRef")):
            docs = objects("gitops: {engine: flux, flux: {%s: {name: s}}}}" % path, PROFILE, TLS)
            self.assertEqual(by_name(docs, kind).popitem()[1]["spec"].pop(field), {"name": "s"})
            self.assertEqual(docs, self.flux, "no other field or object changes")

    def test_target_revision_is_the_tag_and_the_source_name(self):
        docs = objects(FLUX, PROFILE, "keelson: {selfSource: {repoURL: ghcr.io/x/charts, chart: keelson, targetRevision: 0.6.0-rc.1}}")
        source = by_name(docs, "OCIRepository")
        self.assertEqual(list(source), ["keelson-chart-0-6-0-rc-1"])
        self.assertEqual(source["keelson-chart-0-6-0-rc-1"]["spec"]["ref"], {"tag": "0.6.0-rc.1"})
        self.assertEqual({h["spec"]["chartRef"]["name"] for h in by_name(docs, "HelmRelease").values()}, {"keelson-chart-0-6-0-rc-1"})

    def test_version_trap_the_build_part_of_the_chart_version_is_dropped(self):
        """The parent chart from an OCIRepository has version <version>+<digest> (ADR 0012 point 7)."""
        with tempfile.TemporaryDirectory() as tmp:
            chart = copy_chart(tmp)
            meta = yaml.safe_load((chart / "Chart.yaml").read_text())
            (chart / "Chart.yaml").write_text(yaml.safe_dump({**meta, "version": "0.6.0+abc"}))
            docs = objects(FLUX, PROFILE, chart=chart)
        source = by_name(docs, "OCIRepository")
        self.assertEqual(list(source), ["keelson-chart-0-6-0"])
        self.assertEqual(source["keelson-chart-0-6-0"]["spec"]["ref"], {"tag": "0.6.0"})
        self.assertEqual({h["spec"]["chartRef"]["name"] for h in by_name(docs, "HelmRelease").values()}, {"keelson-chart-0-6-0"})
        self.assertNotIn("abc", yaml.safe_dump(docs))


@unittest.skipUnless(shutil.which(KUSTOMIZE) or os.environ.get("CI") == "true", "needs kustomize (never skipped with CI=true)")
class Split(unittest.TestCase):
    """Each release's patches, run on the component's own output."""

    def component(self, scenario):
        """(chart output, its objects, HelmReleases of the parent) for a component golden. The chart is rendered with the
        values a release carries; the output must be the golden's, so the patches are tried on what ArgoCD installs."""
        golden = ROOT / "tests/golden" / scenario
        parent = {k: v for k, v in yaml.safe_load((golden / "values.yaml").read_text()).items() if k != "component"}
        hr = by_name(objects(FLUX, yaml.safe_dump(parent)), "HelmRelease")
        values = [release["spec"]["values"] for release in hr.values()]
        self.assertTrue(all(v == values[0] for v in values), scenario)
        manifest = render(yaml.safe_dump(values[0])).stdout
        docs = [d for d in yaml.safe_load_all(manifest) if d]
        self.assertEqual(docs, [d for d in yaml.safe_load_all((golden / "expected.yaml").read_text()) if d], scenario)
        return manifest, docs, hr

    def test_profiles_two_releases_hold_every_object_exactly_once(self):
        manifest, docs, hr = self.component("profiles-groups")
        self.assertEqual({d["kind"] for d in docs}, {"Profile", "RoleBinding", "AuthorizationPolicy", "RequestAuthentication"})
        data, access = post_render(manifest, hr["keelson-profiles"]), post_render(manifest, hr["keelson-profiles-access"])
        self.assertEqual({d["kind"] for d in data}, {"Profile"})
        self.assertTrue(all(map(kept, data)))
        self.assertNotIn("Profile", {d["kind"] for d in access})
        self.assertFalse(any(map(kept, access)))
        self.assertEqual(sorted(map(ident, data + access)), sorted(map(ident, docs)))
        self.assertEqual(len(set(map(ident, docs))), len(docs))
        for d in data + access:  # a patch changes nothing but the keep annotation
            d["metadata"].get("annotations", {}).pop(KEEP, None)
            if d["metadata"].get("annotations") == {}:
                del d["metadata"]["annotations"]
        self.assertEqual(sorted(data + access, key=ident), sorted(docs, key=ident))

    def test_tls_one_release_keeps_every_object(self):
        for scenario, kinds in (("tls-selfsigned-component", {"Certificate"}),
                                ("tls-letsencrypt-workload-identity-component", {"Certificate", "ClusterIssuer"})):
            manifest, docs, hr = self.component(scenario)
            out = post_render(manifest, hr["keelson-tls"])
            self.assertEqual({d["kind"] for d in docs}, kinds)
            self.assertEqual(sorted(map(ident, out)), sorted(map(ident, docs)))
            self.assertTrue(all(map(kept, out)), scenario)

    def test_owner_only_profile_leaves_the_access_release_empty(self):
        values = yaml.safe_load((ROOT / "tests/golden/profiles-owner-only/values.yaml").read_text())
        manifest = render(yaml.safe_dump({**values, "component": "profiles"})).stdout
        hr = by_name(objects(FLUX, yaml.safe_dump(values)), "HelmRelease")
        self.assertEqual([d["kind"] for d in post_render(manifest, hr["keelson-profiles"])], ["Profile"])
        self.assertEqual(post_render(manifest, hr["keelson-profiles-access"]), [])


class FailClosed(unittest.TestCase):
    def fails(self, want, *values, chart=CHART, flags=()):
        r = render(FLUX, *values, chart=chart) if not flags else subprocess.run(
            ["helm", "template", "keelson", str(chart), *flags, "--set", "gitops.engine=flux"], capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0, "the render must fail")
        self.assertIn(want, r.stderr)

    def test_releases_missing_or_empty_fail(self):
        for change in (lambda m: m["flux"].pop("releases"), lambda m: m["flux"].update(releases=[]), lambda m: m["flux"].update(releases={})):
            with edited("keelson-tls.yaml", change) as chart:
                self.fails("modules/keelson-tls.yaml: flux.releases is missing or empty", TLS, chart=chart)
                self.assertEqual(render(TLS, chart=chart).returncode, 0, "under argocd the same input renders")

    def test_a_scratch_keelson_module_without_releases_fails(self):
        scratch = {"name": "scratch", "wave": 20, "namespace": "kubeflow", "namespaces": ["kubeflow"], "defaultEnabled": True,
                   "stability": "experimental", "docs": "docs/configuration/profiles.md", "translations": [],
                   "source": {"type": "keelson", "component": "profiles", "values": ["profiles"]}}
        with tempfile.TemporaryDirectory() as tmp:
            self.fails("module scratch is not ported to gitops.engine: flux yet", PROFILE, chart=copy_chart(tmp, scratch=scratch))
        with tempfile.TemporaryDirectory() as tmp:
            chart = copy_chart(tmp, scratch={**scratch, "flux": {}})
            self.fails("modules/scratch.yaml: flux.releases is missing or empty. A keelson module needs at least one release", PROFILE, chart=chart)
            self.assertEqual(render(PROFILE, chart=chart).returncode, 0, "under argocd the same input renders")

    def test_ignore_differences_on_a_keelson_module_fails(self):
        """A HelmRelease has no `spec.ignore`, so the rule must not be dropped silently."""
        rule = {"kind": "Certificate", "group": "cert-manager.io", "name": "x", "jsonPointers": ["/spec/duration"]}
        with edited("keelson-tls.yaml", lambda m: m.update(ignoreDifferences=[rule])) as chart:
            self.fails("modules/keelson-tls.yaml: a keelson module with instances or ignoreDifferences cannot be a HelmRelease yet",
                       TLS, chart=chart)
            self.assertEqual(render(TLS, chart=chart).returncode, 0, "under argocd the same input renders")

    def test_a_release_name_over_53_characters_fails(self):
        def rename(length):
            return lambda m: m["flux"]["releases"][1].update(name="keelson-profiles-" + "a" * (length - 17))
        with edited("keelson-profiles.yaml", rename(54)) as chart:
            self.fails('modules/keelson-profiles.yaml: flux.releases[1].name: "keelson-profiles-' + "a" * 37 + '" has 54 characters', PROFILE, chart=chart)
        with edited("keelson-profiles.yaml", rename(53)) as chart:
            self.assertEqual(render(FLUX, PROFILE, chart=chart).returncode, 0)

    def test_bad_release_entries_fail(self):
        for change, want in ((lambda r: r.pop("keep"), "flux.releases[0].keep must be all or a list of kinds"),
                             (lambda r: r.update(keep="none"), "flux.releases[0].keep must be all or a list of kinds"),
                             (lambda r: r.update(kinds=[]), "flux.releases[0].kinds must be all or a list of kinds"),
                             (lambda r: r.update(kinds=[1]), "flux.releases[0].kinds must be all or a list of kinds"),
                             (lambda r: r.update(kinds="all"), "flux.releases[0].kinds: all is allowed only when the module has one release"),
                             (lambda r: r.pop("name"), "flux.releases[0] must be a map with a name"),
                             (lambda r: r.update(storageNamespace="team-a"), "flux.releases[0].storageNamespace: not allowed")):
            with self.subTest(want=want), edited("keelson-profiles.yaml", lambda m, change=change: change(m["flux"]["releases"][0])) as chart:
                self.fails("modules/keelson-profiles.yaml: " + want, PROFILE, chart=chart)

    def test_a_helm_module_is_not_available_yet(self):
        release = {"flux": {"releases": [{"name": "x", "kinds": "all", "keep": "all"}]}}
        load = lambda name: yaml.safe_load((CHART / "modules" / f"{name}.yaml").read_text())  # noqa: E731
        with tempfile.TemporaryDirectory() as tmp:
            chart = copy_chart(tmp, **{"keelson-mlflow": {**load("keelson-mlflow"), **release}, "mlflow": {**load("mlflow"), **release}})
            self.fails("module mlflow is not available yet with gitops.engine: flux: this build renders kustomize and keelson modules only",
                       "profiles: [{name: team-a, owner: a@example.com, mlflow: {enabled: true}}]", chart=chart)

    def test_a_chart_source_that_is_not_oci_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            values = pathlib.Path(tmp) / "values.yaml"
            values.write_text(PROFILE + "\nkeelson: {selfSource: {repoURL: 'https://charts.example.com', chart: keelson}}\n")
            self.fails('keelson.selfSource.repoURL: "https://charts.example.com" must be an OCI registry path',
                       flags=("-f", str(values), "--skip-schema-validation"))
            self.fails("/keelson/selfSource/repoURL", flags=("-f", str(values)))


if __name__ == "__main__":
    unittest.main()
