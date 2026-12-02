"""Unit tests for hack/check_rules.py (no new dependencies: unittest plus the PyYAML that check_rules.py uses). Run: python3 -m unittest hack/test_check_rules.py"""
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import contextlib  # noqa: E402
import io  # noqa: E402
import os  # noqa: E402
import tempfile  # noqa: E402
from unittest import mock  # noqa: E402

import yaml  # noqa: E402

from check_rules import CHART_REPOS, DEFAULT_ALLOWED, THIRD_PARTY_FORBIDDEN, check_app, check_modules, check_resource, check_symlinks, check_templates, patch_sets_image, pinned_config_exempt  # noqa: E402

REPO = pathlib.Path(__file__).resolve().parent.parent

FAILS = {
    "json6902 replace image (issue #24)":
        '[{"op":"replace","path":"/spec/template/spec/containers/0/image","value":"evil.io/dex:latest"}]',
    "json strategic-merge (issue #24)":
        '{"spec":{"template":{"spec":{"containers":[{"name":"dex","image":"evil.io/dex:1"}]}}}}',
    "yaml strategic-merge on initContainers": """\
# purpose: test
spec:
  template:
    spec:
      initContainers:
        - name: init
          image: evil.io/init:1
""",
    "json6902 add container object with image":
        '[{"op":"add","path":"/spec/template/spec/containers/-","value":{"name":"x","image":"evil.io/x:1"}}]',
    "yaml json6902 op list with header": """\
# purpose: test
# upstream: none
# remove-when: never
- op: replace
  path: /spec/template/spec/containers/0/image
  value: evil.io/dex:1
""",
    "string value with image: (chart rejects it too)": 'cfg: "image: x"\n',
    "unparseable text with image:": "spec: [unclosed\n  image: evil.io/x:1\n",
}

PASSES = {
    "replicas patch": '[{"op":"replace","path":"/spec/replicas","value":2}]',
    "imagePullPolicy only": """\
spec:
  template:
    spec:
      containers:
        - name: dex
          imagePullPolicy: Always
""",
    "json6902 path on imagePullPolicy":
        '[{"op":"replace","path":"/spec/template/spec/containers/0/imagePullPolicy","value":"Always"}]',
}


class PatchSetsImage(unittest.TestCase):
    def test_fails(self):
        for name, text in FAILS.items():
            with self.subTest(name):
                self.assertTrue(patch_sets_image(text))

    def test_passes(self):
        for name, text in PASSES.items():
            with self.subTest(name):
                self.assertFalse(patch_sets_image(text))


class CheckSymlinks(unittest.TestCase):
    def test_not_a_git_repo_fails(self):
        errors = []
        with tempfile.TemporaryDirectory() as d:
            # No GIT_* variables, and git must not look above the temp dir for a repo.
            env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
            env["GIT_CEILING_DIRECTORIES"] = str(pathlib.Path(d).parent)
            with mock.patch.dict(os.environ, env, clear=True):
                check_symlinks(pathlib.Path(d), errors)
        self.assertEqual(len(errors), 1)
        # Keelson's own prefix: it doesn't depend on git's locale.
        self.assertTrue(errors[0].startswith("R6 "))
        self.assertIn("git ls-files failed", errors[0])

    def test_git_cannot_run_fails(self):
        errors, out = [], io.StringIO()
        with mock.patch("check_rules.subprocess.run", side_effect=PermissionError("git")), \
                contextlib.redirect_stdout(out):
            check_symlinks(pathlib.Path("."), errors)
        self.assertEqual(len(errors), 1)
        self.assertTrue(errors[0].startswith("R6 "))
        self.assertIn("git cannot run", errors[0])
        self.assertNotIn("NOTE", out.getvalue())

    def test_git_missing_skips_with_note(self):
        errors, out = [], io.StringIO()
        with mock.patch("check_rules.subprocess.run", side_effect=FileNotFoundError("git")), \
                contextlib.redirect_stdout(out):
            check_symlinks(pathlib.Path("."), errors)
        self.assertEqual(errors, [])
        self.assertIn("NOTE R6 skipped", out.getvalue())


class CheckTemplates(unittest.TestCase):
    def run_t1(self, text):
        errors = []
        with tempfile.TemporaryDirectory() as d:
            (pathlib.Path(d) / "_x.tpl").write_text(text)
            check_templates(pathlib.Path(d), errors)
        return errors

    def test_comment_above_own_define(self):
        text = '{{/*\nkeelson.a: first helper.\n*/}}\n{{- define "keelson.a" -}}\n{{- end -}}\n'
        self.assertEqual(self.run_t1(text), [])

    def test_other_define_between_fails(self):
        # The #77/#78 mistake: a new helper between a doc comment and its define.
        text = ('{{/*\nkeelson.a: first helper.\n*/}}\n'
                '{{- define "keelson.b" -}}\n{{- end -}}\n\n'
                '{{- define "keelson.a" -}}\n{{- end -}}\n')
        errors = self.run_t1(text)
        self.assertEqual(len(errors), 1)
        self.assertIn("T1", errors[0])
        self.assertIn("keelson.a", errors[0])

    def test_both_comment_forms_checked(self):
        one_line = '{{/* keelson.a: one line. */}}\n{{- define "keelson.wrong" -}}\n{{- end -}}\n'
        next_line = '{{- /*\nkeelson.a: next line.\n*/}}\n{{- define "keelson.wrong" -}}\n{{- end -}}\n'
        self.assertEqual(len(self.run_t1(one_line)), 1)
        self.assertEqual(len(self.run_t1(next_line)), 1)
        self.assertEqual(self.run_t1(one_line.replace("keelson.wrong", "keelson.a")), [])

    def test_indented_comment_above_other_define_fails(self):
        text = ('  {{/*\n  keelson.a: indented doc.\n  */}}\n'
                '  {{- define "keelson.b" -}}\n  {{- end -}}\n')
        errors = self.run_t1(text)
        self.assertEqual(len(errors), 1)
        self.assertIn("keelson.a", errors[0])

    def test_indented_comment_above_own_indented_define(self):
        text = '  {{/* keelson.a: indented. */}}\n  {{- define "keelson.a" -}}\n  {{- end -}}\n'
        self.assertEqual(self.run_t1(text), [])

    def test_missing_folder_fails(self):
        errors = []
        with tempfile.TemporaryDirectory() as d:
            check_templates(pathlib.Path(d) / "no-such-dir", errors)
        self.assertEqual(len(errors), 1)
        self.assertTrue(errors[0].startswith("T1 "))
        self.assertIn("not a directory", errors[0])

    def test_folder_without_tpl_files_fails(self):
        errors = []
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(check_templates(pathlib.Path(d), errors), (0, 0))
        self.assertEqual(len(errors), 1)
        self.assertTrue(errors[0].startswith("T1 "))
        self.assertIn("no *.tpl files", errors[0])

    def test_returns_count(self):
        errors = []
        with tempfile.TemporaryDirectory() as d:
            (pathlib.Path(d) / "_x.tpl").write_text(
                '{{/* keelson.a: one. */}}\n{{- define "keelson.a" -}}\n{{- end -}}\n'
                '{{/* keelson.b: two. */}}\n{{- define "keelson.b" -}}\n{{- end -}}\n')
            self.assertEqual(check_templates(pathlib.Path(d), errors), (2, 1))
        self.assertEqual(errors, [])


class CheckAppTest(unittest.TestCase):
    """R1, R2 and R5 for Applications that use a Helm chart source (#9, plan tests T1)."""

    ALLOWED = ["ghcr.io/x/charts", "oci://ghcr.io/x/charts"]

    def run_app(self, **source):
        src = {"chart": "keelson", "repoURL": "ghcr.io/x/charts", "targetRevision": "0.1.0-alpha.1"}
        src.update(source)
        app = {"metadata": {"name": "a", "annotations": {"argocd.argoproj.io/sync-wave": "1"}}, "spec": {"source": src}}
        errors = []
        check_app("f", app, self.ALLOWED, errors)
        return errors

    def test_exact_version_passes(self):
        self.assertEqual(self.run_app(), [])

    def test_range_fails_r2(self):
        errors = self.run_app(targetRevision="1.*")
        self.assertTrue(any("R2" in e and "is not an exact SemVer version" in e for e in errors), errors)

    def test_digest_fails_r2(self):
        errors = self.run_app(targetRevision="sha256:" + "a" * 64)
        self.assertTrue(any("R2" in e and "is not an exact SemVer version" in e for e in errors), errors)

    def test_oci_scheme_fails_r1(self):
        errors = self.run_app(repoURL="oci://ghcr.io/x/charts")
        self.assertTrue(any("R1" in e and "must be Helm OCI form" in e for e in errors), errors)

    def test_chart_with_path_fails_r1(self):
        errors = self.run_app(path=".")
        self.assertTrue(any("R1" in e and "must be Helm OCI form" in e for e in errors), errors)

    def test_image_in_values_object_fails_r5(self):
        errors = self.run_app(helm={"valuesObject": {"a": {"image": "x"}}})
        self.assertTrue(any("R5" in e and "helm.valuesObject sets an image" in e for e in errors), errors)


class ThirdPartyChartTest(unittest.TestCase):
    """R1, R2 and R5 for a third-party chart source (ADR 0005, #161)."""

    ALLOWED = ["ghcr.io/abhishekpcnair/charts", *sorted(CHART_REPOS)]

    def run_app(self, **source):
        src = {"chart": "mlflow", "repoURL": "ghcr.io/mlflow/charts", "targetRevision": "3.18.0",
               "helm": {"valuesObject": {"fullnameOverride": "mlflow", "server": {"staticPrefix": "/mlflow/a"}}}}
        src.update(source)
        app = {"metadata": {"name": "mlflow-a", "annotations": {"argocd.argoproj.io/sync-wave": "50"}},
               "spec": {"source": src}}
        errors = []
        check_app("f", app, self.ALLOWED, errors)
        return errors

    def assertRule(self, errors, rule, text):
        self.assertTrue(any(e.startswith(rule) and text in e for e in errors), errors)

    def test_allowlisted_chart_passes(self):
        self.assertEqual(self.run_app(), [])

    def test_repo_not_allowlisted_fails_r1(self):
        errors = self.run_app(repoURL="ghcr.io/evil/charts")
        self.assertRule(errors, "R1", "repo not allowed")
        self.assertRule(errors, "R1", "is not in CHART_REPOS")

    def test_repo_allowed_by_flag_still_needs_chart_repos(self):
        errors = []
        app = {"metadata": {"name": "x", "annotations": {"argocd.argoproj.io/sync-wave": "1"}},
               "spec": {"source": {"chart": "other", "repoURL": "ghcr.io/extra/charts", "targetRevision": "1.0.0"}}}
        check_app("f", app, ["ghcr.io/extra/charts"], errors)
        self.assertRule(errors, "R1", "ghcr.io/extra/charts/other is not in CHART_REPOS")

    def test_chart_name_not_allowed_fails_r1(self):
        self.assertRule(self.run_app(chart="keelson-evil"), "R1", "ghcr.io/mlflow/charts/keelson-evil is not in CHART_REPOS")

    def test_keelson_chart_name_in_a_third_party_repo_is_checked(self):
        self.assertRule(self.run_app(chart="keelson"), "R1", "is not in CHART_REPOS")

    def test_oci_scheme_fails_r1(self):
        self.assertRule(self.run_app(repoURL="oci://ghcr.io/mlflow/charts"), "R1", "must be Helm OCI form")

    def test_prerelease_fails_r2(self):
        self.assertRule(self.run_app(targetRevision="3.18.0-rc.1"), "R2", "not a stable X.Y.Z version")

    def test_build_metadata_fails_r2(self):
        self.assertRule(self.run_app(targetRevision="3.18.0+1"), "R2", "not a stable X.Y.Z version")

    def test_range_fails_r2(self):
        self.assertRule(self.run_app(targetRevision="~3.18"), "R2", "is not an exact SemVer version")

    def test_image_tag_fails_r5(self):
        errors = self.run_app(helm={"valuesObject": {"image": {"tag": "v9"}}})
        self.assertRule(errors, "R5", "helm.valuesObject sets an image")

    def test_forbidden_keys_fail_r5(self):
        for key in sorted(THIRD_PARTY_FORBIDDEN):
            with self.subTest(key):
                errors = self.run_app(helm={"valuesObject": {"server": {key: []}}})
                self.assertRule(errors, "R5", f"sets '{key}'")

    def test_self_source_prerelease_still_passes(self):
        errors = self.run_app(chart="keelson", repoURL="ghcr.io/abhishekpcnair/charts",
                              targetRevision="0.1.0-alpha.1", helm={"valuesObject": {"component": "profiles"}})
        self.assertEqual(errors, [])

    def test_self_source_may_use_forbidden_names(self):
        # Component values are Keelson's own (profiles[].groups, ...); only third-party charts are limited.
        errors = self.run_app(chart="keelson", repoURL="ghcr.io/abhishekpcnair/charts",
                              helm={"valuesObject": {"podLabels": {}}})
        self.assertEqual(errors, [])


class CheckResourceTest(unittest.TestCase):
    """R5 for the output of a Keelson component (no workloads)."""

    def test_image_in_component_output_fails_r5(self):
        errors = []
        check_resource("f", {"kind": "Profile", "metadata": {"name": "p"}, "spec": {"image": "x"}}, errors)
        self.assertTrue(any("R5" in e and "Keelson-owned resource sets an image" in e for e in errors), errors)

    def test_clean_profile_passes(self):
        errors = []
        check_resource("f", {"kind": "Profile", "metadata": {"name": "p"}, "spec": {"owner": {"kind": "User", "name": "a@x.com"}}}, errors)
        self.assertEqual(errors, [])


class CheckModules(unittest.TestCase):
    """M1: every module file has `stability: experimental` or `stability: ga` (#190)."""

    def run_m1(self, files):
        errors = []
        with tempfile.TemporaryDirectory() as d:
            for name, text in files.items():
                (pathlib.Path(d) / name).write_text(text)
            mods = check_modules(pathlib.Path(d), errors, root=pathlib.Path(d))
        return mods, errors

    def one(self, line):
        return self.run_m1({"m.yaml": f"name: m\ndefaultEnabled: true\n{line}\n"})[1]

    def test_experimental_passes(self):
        mods, errors = self.run_m1({"m.yaml": "name: m\nstability: experimental\n"})
        self.assertEqual(errors, [])
        self.assertEqual([doc["name"] for _, doc in mods], ["m"])

    def test_ga_passes(self):
        self.assertEqual(self.one("stability: ga"), [])

    def test_quoted_string_passes(self):
        self.assertEqual(self.one('stability: "experimental"'), [])

    def test_missing_fails(self):
        self.assertEqual(self.one(""), ["M1 m.yaml: missing stability"])

    def test_upper_case_ga_fails(self):
        self.assertEqual(self.one("stability: GA"), ["M1 m.yaml: stability must be one of experimental, ga, got 'GA'"])

    def test_capitalised_experimental_fails(self):
        self.assertEqual(len(self.one("stability: Experimental")), 1)

    def test_beta_fails(self):
        self.assertEqual(len(self.one("stability: beta")), 1)

    def test_bool_true_fails(self):
        self.assertEqual(self.one("stability: true"), ["M1 m.yaml: stability must be one of experimental, ga, got True"])

    def test_empty_fails(self):
        self.assertEqual(self.one("stability:"), ["M1 m.yaml: stability must be one of experimental, ga, got None"])

    def test_empty_string_fails(self):
        self.assertEqual(len(self.one('stability: ""')), 1)

    def test_list_fails(self):
        self.assertEqual(len(self.one("stability: [ga]")), 1)

    def test_every_yaml_file_checked(self):
        _, errors = self.run_m1({"a.yaml": "name: a\nstability: ga\n", "b.yaml": "name: b\n"})
        self.assertEqual(errors, ["M1 b.yaml: missing stability"])

    def test_readme_and_other_files_skipped(self):
        mods, errors = self.run_m1({"README.md": "stability: nonsense\n", "x.yml": "name: x\n", "m.yaml": "name: m\nstability: ga\n"})
        self.assertEqual(errors, [])
        self.assertEqual(len(mods), 1)

    def test_not_a_mapping_fails(self):
        self.assertEqual(self.run_m1({"m.yaml": "- a\n"})[1], ["M1 m.yaml: not a YAML mapping"])

    def test_invalid_yaml_fails(self):
        errors = self.run_m1({"m.yaml": "name: [unclosed\n"})[1]
        self.assertEqual(len(errors), 1)
        self.assertTrue(errors[0].startswith("M1 m.yaml: not valid YAML"))

    def test_empty_folder_fails(self):
        mods, errors = self.run_m1({"README.md": "x\n"})
        self.assertEqual(mods, [])
        self.assertEqual(len(errors), 1)
        self.assertIn("no module files", errors[0])

    def test_missing_folder_fails(self):
        errors = []
        self.assertEqual(check_modules(REPO / "no-such-dir", errors), [])
        self.assertIn("not a directory", errors[0])

    def test_real_registry_passes(self):
        errors = []
        mods = check_modules(REPO / "charts/keelson/modules", errors)
        self.assertEqual(errors, [])
        self.assertGreater(len(mods), 0)

    def test_no_real_module_is_ga_before_v1(self):
        # Roadmap policy "Graduation to GA": graduation is a v1.0 task, in a minor release, with an Advisor
        # approval. The v1.0 "Graduate modules to GA" issue edits or removes this test. Until then no module is ga.
        ga = [f.name for f, doc in check_modules(REPO / "charts/keelson/modules", []) if doc.get("stability") == "ga"]
        self.assertEqual(ga, [], "a module is ga before v1.0: only the v1.0 'Graduate modules to GA' issue "
                                 "(roadmap v1.0 scope) may set ga, and it edits or removes this test")


ART_HEADER = """\
# purpose: pin the ART explainer's default image tag; upstream's default is `latest` (hard rule 3)
# upstream: none
# remove-when: applications/kserve/kserve sets explainers.art.defaultImageVersion to a release tag
"""


def art_patch(op="replace", image="kserve/art-explainer", version="v0.21.0", extra="", header=ART_HEADER):
    return header + (f"- op: {op}\n  path: /data/explainers\n  value: |-\n"
                     f'    {{"art": {{"image" : "{image}", "defaultImageVersion": "{version}"{extra}}}}}\n')


class PinnedConfigTest(unittest.TestCase):
    """R5 exception for the pinned KServe ART explainer tag (#223): exactly one shape passes."""

    TARGET = {"version": "v1", "kind": "ConfigMap", "name": "inferenceservice-config"}
    STRATEGIC = ART_HEADER + ("apiVersion: v1\nkind: ConfigMap\nmetadata: {name: inferenceservice-config}\ndata:\n"
                              "  explainers: '{\"art\": {\"image\" : \"kserve/art-explainer\", \"defaultImageVersion\": \"v0.21.0\"}}'\n")
    # name -> run_app kwargs; each must still fail R5.
    FAILS = {
        "latest": {"patch": art_patch(version="latest")},
        "rc tag": {"patch": art_patch(version="v0.21.0-rc1")},
        "digest": {"patch": art_patch(version="v0.21.0@sha256:" + "a" * 64)},
        "trailing newline": {"patch": art_patch(version="v0.21.0\\n")},
        "other repository": {"patch": art_patch(image="ghcr.io/x/art-explainer")},
        "second image key": {"patch": art_patch(extra=', "sidecar": {"image": "kserve/art-explainer"}')},
        "capitalised Image key (Go's decoder matches it)": {"patch": art_patch(extra=', "Image": "evil.io/x"')},
        "duplicate image key": {"patch": art_patch(extra=', "image" : "kserve/art-explainer"')},
        "other target name": {"target": {**TARGET, "name": "other-config"}},
        "target with labelSelector": {"target": {**TARGET, "labelSelector": "a=b"}},
        "other module path": {"path": "applications/kserve/kserve-ui"},
        "wrong repoURL": {"repo": "https://example.com/fork"},
        "strategic-merge patch": {"patch": STRATEGIC},
        "two ops": {"patch": art_patch() + "- op: remove\n  path: /data/_example\n"},
        "test op": {"patch": art_patch(op="test")},
        "non-JSON value": {"patch": art_patch(extra=",,")},
    }

    def run_app(self, patch=None, target=None, path="applications/kserve/kserve",
                repo="https://github.com/kubeflow/manifests", entry=None):
        entry = entry or {"patch": patch or art_patch(), "target": target or self.TARGET}
        src = {"repoURL": repo, "targetRevision": "26.10.0", "path": path, "kustomize": {"patches": [entry]}}
        app = {"metadata": {"name": "kserve", "annotations": {"argocd.argoproj.io/sync-wave": "40"}},
               "spec": {"source": src}}
        errors = []
        check_app("f", app, DEFAULT_ALLOWED + ["https://example.com/fork"], errors)
        return errors

    def test_exact_patch_is_exempt(self):
        self.assertEqual(self.run_app(), [])

    def test_rendered_golden_patch_is_exempt(self):
        docs = yaml.safe_load_all((REPO / "tests/golden/kserve/expected.yaml").read_text())
        src = next(d for d in docs if d and d["kind"] == "Application" and d["metadata"]["name"] == "kserve")["spec"]["source"]
        self.assertTrue(pinned_config_exempt(src, src["kustomize"]["patches"][0]))

    def test_other_shapes_still_fail_r5(self):
        for name, kwargs in self.FAILS.items():
            with self.subTest(name):
                errors = self.run_app(**kwargs)
                self.assertTrue(any(e.startswith("R5 ") and "inline patch sets an image" in e for e in errors), errors)

    def test_header_still_checked(self):
        errors = self.run_app(art_patch(header=""))
        self.assertTrue(any(e.startswith("R4 ") for e in errors), errors)
        self.assertFalse(any(e.startswith("R5 ") for e in errors), errors)


if __name__ == "__main__":
    unittest.main()
