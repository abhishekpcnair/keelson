"""Unit tests for hack/check_rules.py (no new dependencies: unittest plus the PyYAML that check_rules.py uses). Run: python3 -m unittest hack/test_check_rules.py"""
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import contextlib  # noqa: E402
import copy  # noqa: E402
import io  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402
from unittest import mock  # noqa: E402

import yaml  # noqa: E402

from check_rules import (  # noqa: E402
    CHART_REPOS, DEFAULT_ALLOWED, THIRD_PARTY_FORBIDDEN, UPSTREAM_REPOS, check_app, check_kind_cache_rendered,
    check_kind_cache_repo, check_ledger, check_upstream_facts, unmarked_facts, check_module_docs, check_modules, check_resource, check_symlinks, check_templates,
    check_workflows, patch_sets_image, pin_slug, pinned_config_exempt, tracked_markdown,
)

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


SHA = "3d3c42e5aac5ba805825da76410c181273ba90b1"


class CheckWorkflows(unittest.TestCase):
    def run_w1(self, text, name="ci.yaml"):
        errors = []
        with tempfile.TemporaryDirectory() as d:
            (pathlib.Path(d) / name).write_text(text)
            n = check_workflows(pathlib.Path(d), errors)
        return errors, n

    def test_sha_with_comment_passes(self):
        errors, n = self.run_w1(f"steps:\n  - uses: actions/checkout@{SHA} # v7.0.1\n")
        self.assertEqual(errors, [])
        self.assertEqual(n, 1)

    def test_major_tag_fails(self):
        errors, _ = self.run_w1("steps:\n  - uses: actions/checkout@v7\n")
        self.assertEqual(len(errors), 1)
        self.assertIn("W1", errors[0])
        self.assertIn("ci.yaml:2", errors[0])

    def test_branch_and_short_sha_fail(self):
        text = ("steps:\n  - uses: helm/kind-action@main\n"
                "  - uses: actions/checkout@3d3c42e\n"
                "  - uses: actions/checkout\n")
        self.assertEqual(len(self.run_w1(text)[0]), 3)

    def test_quoted_and_subpath_sha_pass(self):
        text = (f'steps:\n  - uses: "github/codeql-action/upload-sarif@{SHA}" # v4.39.5\n'
                f"  - name: x\n    uses: 'actions/setup-python@{SHA}'  # v7.1.0\n")
        self.assertEqual(self.run_w1(text), ([], 2))

    def test_sha_without_tag_comment_fails(self):
        errors, n = self.run_w1(f"steps:\n  - uses: actions/checkout@{SHA}\n  - uses: a/b@{SHA} # pinned\n")
        self.assertEqual(n, 2)
        self.assertEqual(len(errors), 2)
        self.assertIn("tag comment", errors[0])

    def test_flow_mapping_checked(self):
        text = (f"steps:\n  - {{ uses: actions/checkout@v7 }}\n"
                f"  - {{ name: x, uses: 'a/b@{SHA}' }} # v1.0.0\n"
                f"  # - {{ uses: c/d@main }}\n")
        errors, n = self.run_w1(text)
        self.assertEqual(n, 2)
        self.assertEqual(len(errors), 1)
        self.assertIn("ci.yaml:2", errors[0])

    def test_remote_reusable_workflow_needs_sha(self):
        text = "jobs:\n  a:\n    uses: o/r/.github/workflows/x.yml@v1\n"
        self.assertEqual(len(self.run_w1(text)[0]), 1)

    # The SLSA generator is the one exemption: its README says it MUST be called by tag (#243).
    GEN = "slsa-framework/slsa-github-generator/.github/workflows/generator_{}_slsa3.yml"

    def run_rel(self, text):
        # The exemption holds only in release.yaml, the file whose tag check reads it.
        return self.run_w1(text, "release.yaml")

    def test_slsa_generators_pass_at_exact_tag(self):
        text = (f"jobs:\n  a:\n    uses: {self.GEN.format('generic')}@v2.1.0 # v2.1.0\n"
                f"  b:\n    uses: {self.GEN.format('container')}@v2.1.0\n")
        self.assertEqual(self.run_rel(text), ([], 2))

    def test_slsa_generator_in_other_workflow_fails(self):
        # The tag check in release.yaml reads only that file, so other files get no exemption.
        for name in ("ci.yaml", "other.yml"):
            with self.subTest(name=name):
                errors, _ = self.run_w1(f"jobs:\n  a:\n    uses: {self.GEN.format('generic')}@v2.1.0 # v2.1.0\n", name)
                self.assertEqual(len(errors), 1)
                self.assertIn("not pinned", errors[0])

    def test_slsa_generator_short_branch_or_prerelease_tag_fails(self):
        for ref in ("v2", "v2.1", "main", "v2.1.0-rc.3", "v2.1.0.1", "2.1.0"):
            with self.subTest(ref=ref):
                errors, _ = self.run_rel(f"jobs:\n  a:\n    uses: {self.GEN.format('generic')}@{ref}\n")
                self.assertEqual(len(errors), 1)
                self.assertIn("not pinned", errors[0])

    def test_slsa_generator_repo_other_files_by_tag_fail(self):
        for path in ("slsa-framework/slsa-github-generator/.github/workflows/builder_go_slsa3.yml",
                     "slsa-framework/slsa-github-generator/actions/generator/generic/create-base64-subjects-from-file",
                     "slsa-framework/slsa-github-generator/.github/workflows/generator_generic_slsa3.yaml"):
            with self.subTest(path=path):
                self.assertEqual(len(self.run_rel(f"jobs:\n  a:\n    uses: {path}@v2.1.0 # v2.1.0\n")[0]), 1)

    def test_other_repo_with_generator_path_by_tag_fails(self):
        for owner in ("evil", "xslsa-framework", "slsa-framework/x"):
            with self.subTest(owner=owner):
                ref = f"{owner}/slsa-github-generator/.github/workflows/generator_generic_slsa3.yml@v2.1.0"
                self.assertEqual(len(self.run_rel(f"jobs:\n  a:\n    uses: {ref} # v2.1.0\n")[0]), 1)

    def test_slsa_generator_by_sha_keeps_normal_w1(self):
        ref = f"{self.GEN.format('generic')}@{SHA}"
        self.assertEqual(self.run_rel(f"jobs:\n  a:\n    uses: {ref} # v2.1.0\n"), ([], 1))
        errors, _ = self.run_rel(f"jobs:\n  a:\n    uses: {ref}\n")
        self.assertEqual(len(errors), 1)
        self.assertIn("tag comment", errors[0])

    def test_local_action_and_reusable_workflow_pass(self):
        text = "jobs:\n  a:\n    uses: ./.github/workflows/x.yaml\n  b:\n    steps:\n      - uses: ./.github/actions/y\n"
        self.assertEqual(self.run_w1(text), ([], 2))

    def test_docker_needs_digest(self):
        text = "steps:\n  - uses: docker://alpine:3.20\n  - uses: docker://alpine@sha256:" + "a" * 64 + "\n"
        errors, n = self.run_w1(text)
        self.assertEqual(n, 2)
        self.assertEqual(len(errors), 1)
        self.assertIn("alpine:3.20", errors[0])

    def test_yml_extension_checked(self):
        self.assertEqual(len(self.run_w1("steps:\n  - uses: a/b@v1\n", name="x.yml")[0]), 1)

    def test_missing_folder_fails(self):
        errors = []
        with tempfile.TemporaryDirectory() as d:
            check_workflows(pathlib.Path(d) / "nope", errors)
        self.assertEqual(len(errors), 1)
        self.assertIn("not a directory", errors[0])

    def test_repo_workflows_are_pinned(self):
        errors = []
        root = pathlib.Path(__file__).resolve().parent.parent
        self.assertGreater(check_workflows(root / ".github" / "workflows", errors), 0)
        self.assertEqual(errors, [])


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


class CheckModuleDocs(unittest.TestCase):
    """M2: every module file has `docs`, a repo-relative path under docs/ ending .md that exists (#214)."""

    def run_m2(self, line, pages=("docs/modules/core.md",), repo=True):
        errors = []
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            (root / "modules").mkdir()
            for page in pages:
                (root / page).parent.mkdir(parents=True, exist_ok=True)
                (root / page).write_text("# page\n")
            (root / "modules/m.yaml").write_text(f"name: m\nstability: experimental\n{line}\n")
            mods = check_modules(root / "modules", errors, root=root)
            check_module_docs(mods, errors, repo=root if repo else None, root=root)
        return errors

    def test_valid_passes(self):
        self.assertEqual(self.run_m2("docs: docs/modules/core.md"), [])

    def test_missing_fails(self):
        self.assertEqual(self.run_m2(""), ["M2 modules/m.yaml: missing docs"])

    def test_bad_paths_fail(self):
        for page in ("/docs/modules/core.md", "docs/../README.md", "docs/modules/core.html", "README.md"):
            with self.subTest(page=page):
                want = f"M2 modules/m.yaml: docs must be a repo-relative path under docs/ ending in .md, got {page!r}"
                self.assertEqual(self.run_m2(f"docs: {page}", pages=("README.md",)), [want])

    def test_file_not_found_fails(self):
        self.assertEqual(self.run_m2("docs: docs/modules/nope.md"), ["M2 modules/m.yaml: docs file not found: docs/modules/nope.md"])

    def test_real_registry_passes(self):
        errors = []
        check_module_docs(check_modules(REPO / "charts/keelson/modules", errors), errors, repo=REPO)
        self.assertEqual(errors, [])


class KindCacheScope(unittest.TestCase):
    """K1 (#251): the dev-only Kind image cache stays in its own hack/ files, the Makefile and its dev docs."""

    def repo(self, d, files):
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env["GIT_CEILING_DIRECTORIES"] = str(pathlib.Path(d).parent)
        root = pathlib.Path(d)
        for path, text in files.items():
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            (root / path).write_text(text)
        with mock.patch.dict(os.environ, env, clear=True):
            import subprocess
            subprocess.run(["git", "init", "-q", d], check=True)
            subprocess.run(["git", "-C", d, "add", "-A"], check=True)
            errors, out = [], io.StringIO()
            with contextlib.redirect_stdout(out):
                n = check_kind_cache_repo(root, errors)
        return errors, n

    def test_allowed_places_pass(self):
        with tempfile.TemporaryDirectory() as d:
            errors, n = self.repo(d, {
                "hack/kind-up.sh": "KIND_CACHE=1\n", "hack/lib/kind_cache.sh": "keelson-cache-quay-io\n",
                "Makefile": "KIND_CACHE=$(KIND_CACHE)\n", "tests/e2e/README.md": "make kind-up KIND_CACHE=1\n",
                "changes/251.md": "feature: KIND_CACHE=1 (#251)\n", "CHANGELOG.md": "KIND_CACHE=1\n",
                "README.md": "nothing here\n"})
        self.assertEqual(errors, [])
        self.assertEqual(n, 1)  # only README.md is read

    def test_chart_changelog_copy_is_not_read(self):
        # #204: the generated artifacthub.io/changes copy of CHANGELOG.md may name it; the rest of Chart.yaml may not.
        copy = "annotations:\n  artifacthub.io/changes: |\n    - kind: added\n      description: KIND_CACHE=1\n"
        with tempfile.TemporaryDirectory() as d:
            errors, _ = self.repo(d, {"charts/keelson/Chart.yaml": "name: keelson\n" + copy})
        self.assertEqual(errors, [])
        with tempfile.TemporaryDirectory() as d:
            errors, _ = self.repo(d, {"charts/keelson/Chart.yaml": "name: keelson\nicon: KIND_CACHE\n" + copy})
        self.assertEqual(len(errors), 1)
        with tempfile.TemporaryDirectory() as d:  # a comment is still checked
            errors, _ = self.repo(d, {"charts/keelson/Chart.yaml": "name: keelson\n# KIND_CACHE=1\n" + copy})
        self.assertEqual(len(errors), 1)
        with tempfile.TemporaryDirectory() as d:  # so is a key after the annotation
            errors, _ = self.repo(d, {"charts/keelson/Chart.yaml": "name: keelson\n" + copy + "  x: KIND_CACHE\n"})
        self.assertEqual(len(errors), 1)

    def test_forbidden_places_fail(self):
        bad = {
            ".github/workflows/e2e.yaml": "env:\n  KIND_CACHE: '1'\n",
            "charts/keelson/values.yaml": "x: keelson-cache-docker-io\n",
            "charts/keelson/modules/core.yaml": "# KIND_CACHE\n",
            "tests/golden/kind-core/values.yaml": "# io.keelson.kind-cache=251\n",
            "tests/e2e/run.sh": "export KIND_CACHE=1\n",
            "docs/quickstart-kind.md": "make kind-up KIND_CACHE=1\n",
            "hackx/a.sh": "KIND_CACHE=1\n",
            "hack/ci_e2e.sh": "export KIND_CACHE=1\n",
            "hack/lib/image_cache.sh": "# keelson-cache-quay-io\n",
        }
        with tempfile.TemporaryDirectory() as d:
            errors, _ = self.repo(d, bad)
        self.assertEqual(sorted(e.split()[1] for e in errors), sorted(bad))
        self.assertTrue(all(e.startswith("K1 ") for e in errors))

    def test_rendered_output_fails(self):
        with tempfile.TemporaryDirectory() as d:
            (pathlib.Path(d) / "ok.yaml").write_text("kind: ConfigMap\n")
            (pathlib.Path(d) / "bad.yaml").write_text("data:\n  m: '# keelson-kind-cache'\n")
            errors = []
            check_kind_cache_rendered(pathlib.Path(d), errors)
        self.assertEqual(len(errors), 1)
        self.assertIn("bad.yaml", errors[0])

    def test_real_repo_passes(self):
        errors = []
        with contextlib.redirect_stdout(io.StringIO()):
            check_kind_cache_repo(REPO, errors)
        self.assertEqual(errors, [])
LEDGER_HEAD = ("| Feature | Docs | Check | Install mode | Kubernetes | Last green run | Date | Status |\n"
               "|---|---|---|---|---|---|---|---|\n")


class CheckLedger(unittest.TestCase):
    """V1 and V2: the verification ledger, docs/verification.md (#194)."""

    def run_v(self, pages, rows, ledger="docs/verification.md"):
        """pages: {path: text}. rows: ledger table rows. Returns the errors."""
        errors = []
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            files = dict(pages)
            if rows is not None:
                files[ledger] = "# Verification ledger\n\nNot yet verified notes need a row.\n\n" + LEDGER_HEAD + "".join(rows)
            for rel, text in files.items():
                (root / rel).parent.mkdir(parents=True, exist_ok=True)
                (root / rel).write_text(text)
            check_ledger(root, ledger, sorted(files), errors)
        return errors

    @staticmethod
    def row(docs="", status="`pending-owner-run`", run=""):
        return f"| Thing (#1) | {docs} | `make e2e` | helm | | {run} | | {status} |\n"

    def test_note_without_row_fails(self):
        errors = self.run_v({"docs/a.md": "This is not yet verified end to end.\n"}, [self.row()])
        self.assertEqual(len(errors), 1, errors)
        self.assertTrue(errors[0].startswith("V1 docs/a.md"), errors)

    def test_note_with_row_passes(self):
        pages = {"docs/a.md": "Not yet verified end to end.\n", "tests/e2e/README.md": "Not yet\nverified.\n"}
        rows = [self.row("`docs/a.md`"), self.row("`docs/b.md`, `tests/e2e/README.md` *(integration)*")]
        self.assertEqual(self.run_v(pages, rows), [])

    def test_note_wrapped_over_two_lines_fails(self):
        errors = self.run_v({"docs/a.md": "This is not yet\n  verified end to end.\n"}, [self.row()])
        self.assertEqual(len(errors), 1, errors)

    def test_path_outside_docs_column_does_not_count(self):
        pages = {"docs/a.md": "Not yet verified.\n"}
        rows = ["| Thing | | Read `docs/a.md` | helm | | | | `pending-owner-run` |\n"]
        self.assertEqual(len(self.run_v(pages, rows)), 1)

    def test_skipped_paths_pass(self):
        pages = {"docs/decisions/x.md": "Its docs say not yet verified.\n", "CHANGELOG.md": "not yet verified\n",
                 "changes/1.md": "docs: not yet verified (#1)\n"}
        self.assertEqual(self.run_v(pages, [self.row()]), [])

    def test_missing_ledger_fails(self):
        errors = self.run_v({"docs/a.md": "fine\n"}, None)
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("ledger not found", errors[0])

    def test_ledger_without_table_fails(self):
        errors = []
        with tempfile.TemporaryDirectory() as d:
            (pathlib.Path(d) / "l.md").write_text("# Ledger\n\nNo table.\n")
            check_ledger(pathlib.Path(d), "l.md", ["l.md"], errors)
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("no ledger rows", errors[0])

    def test_unknown_status_fails_v2(self):
        errors = self.run_v({}, [self.row(status="`done`")])
        self.assertEqual(len(errors), 1, errors)
        self.assertTrue(errors[0].startswith("V2 "), errors)

    def test_verified_needs_a_run_v2(self):
        self.assertEqual(len(self.run_v({}, [self.row(status="`verified`")])), 1)
        self.assertEqual(self.run_v({}, [self.row(status="`verified`", run="[1](https://x/runs/1) on `abc`")]), [])

    def test_failing_needs_an_issue_v2(self):
        self.assertEqual(len(self.run_v({}, [self.row(status="`failing`")])), 1)
        self.assertEqual(self.run_v({}, [self.row(status="`failing`", run="#226")]), [])

    def test_escaped_pipe_stays_in_its_cell(self):
        rows = ["| Thing | `docs/a.md` | `kubectl get pods \\| grep x` | helm | | | | `pending-owner-run` |\n"]
        self.assertEqual(self.run_v({"docs/a.md": "Not yet verified.\n"}, rows), [])

    def test_unescaped_pipe_shifts_cells_v2(self):
        rows = ["| Thing | | `kubectl get pods | grep x` | helm | | | | `pending-owner-run` |\n"]
        errors = self.run_v({}, rows)
        self.assertTrue(any("9 cells, header has 8" in e for e in errors), errors)

    def test_tracked_markdown_includes_new_files_not_ignored(self):
        with tempfile.TemporaryDirectory() as d:
            env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
            with mock.patch.dict(os.environ, env, clear=True):
                subprocess.run(["git", "init", "-q", d], check=True)
                root = pathlib.Path(d)
                (root / ".gitignore").write_text(".cache/\n")
                for rel in ("docs/new.md", ".cache/upstream/x.md", "a.txt"):
                    (root / rel).parent.mkdir(parents=True, exist_ok=True)
                    (root / rel).write_text("not yet verified\n")
                errors = []
                self.assertEqual(tracked_markdown(root, errors), ["docs/new.md"])
                self.assertEqual(errors, [])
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

    def test_new_upstream_url_is_exempt(self):
        """#201: the renamed upstream repo keeps the exemption."""
        self.assertEqual(self.run_app(repo="https://github.com/kubeflow/community-distribution"), [])
        self.assertEqual(self.run_app(repo="https://github.com/kubeflow/community-distribution/"), [])

    def test_kserve_render_with_new_url_passes(self):
        """#201: the kserve golden values rendered with the new URL pass every rule check."""
        if not shutil.which("helm"):
            self.skipTest("helm not installed")
        with tempfile.TemporaryDirectory() as d:
            out = pathlib.Path(d) / "kserve.yaml"
            r = subprocess.run(["helm", "template", "keelson", str(REPO / "charts/keelson"),
                                "-f", str(REPO / "tests/golden/kserve/values.yaml"),
                                "--set", "upstream.manifestsRepo=https://github.com/kubeflow/community-distribution"],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("repoURL: https://github.com/kubeflow/community-distribution", r.stdout)
            self.assertNotIn("https://github.com/kubeflow/manifests", r.stdout)
            out.write_text(r.stdout)
            r = subprocess.run([sys.executable, str(REPO / "hack/check_rules.py"), "--rendered", str(out)],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


def rules(out: str) -> set:
    """The rule ids of the FAIL lines that check_rules.py printed."""
    return {line.split()[1] for line in out.splitlines() if line.startswith("FAIL ")}


def fails(out: str) -> list:
    """(rule, object, message) of each FAIL line; the object is empty for a line about the whole file."""
    return [re.fullmatch(r"FAIL (\S+) \S+\.yaml:(\S*?):? (.*)", line).groups() for line in out.splitlines() if line.startswith("FAIL ")]


class FluxRules(unittest.TestCase):
    """#386: F1 to F4, and R1 to R5 on Flux records. The fixtures are hand-written (ADR 0012 point 9.6)."""

    FIXTURES = REPO / "tests/fixtures/flux/rules"
    DOCS = {d["metadata"]["name"]: d for d in yaml.safe_load_all((FIXTURES / "pass.yaml").read_text())}

    def run_main(self, *docs, values=None, name="flux"):
        """Run check_rules.py on one rendered file made of docs (mappings or YAML text)."""
        with tempfile.TemporaryDirectory() as d:
            d = pathlib.Path(d)
            (d / f"{name}.yaml").write_text("---\n".join(x if isinstance(x, str) else yaml.safe_dump(x) for x in docs))
            if values is not None:
                (d / "golden" / name).mkdir(parents=True)
                (d / "golden" / name / "values.yaml").write_text(values)
            r = subprocess.run([sys.executable, str(REPO / "hack/check_rules.py"), "--rendered", str(d / f"{name}.yaml"),
                                "--scenarios", str(d / "golden")], capture_output=True, text=True)
            return r.returncode, r.stdout + r.stderr

    def fixture(self, name):
        r = subprocess.run([sys.executable, str(REPO / "hack/check_rules.py"), "--rendered", str(self.FIXTURES / name)],
                           capture_output=True, text=True)
        return r.returncode, r.stdout + r.stderr

    def changed(self, name, **spec):
        """A copy of one object of pass.yaml with spec keys set, or removed with None."""
        doc = copy.deepcopy(self.DOCS[name])
        for k, v in spec.items():
            doc["spec"].pop(k, None) if v is None else doc["spec"].__setitem__(k, v)
        return doc

    def with_sources(self, *docs, **kw):
        return self.run_main(self.DOCS["keelson-upstream-26-10-0"], self.DOCS["keelson-chart-0-6-0"], self.DOCS["istio"], *docs, **kw)

    def test_passing_set_passes_and_every_rule_prints_its_count(self):
        rc, out = self.fixture("pass.yaml")
        self.assertEqual(rc, 0, out)
        for line in ("R0 read 7 module(s) from 1 rendered file(s)", "R1 to R5 checked 7 Flux module(s) in 1 Flux scenario(s)",
                     "F1 checked 4 Kustomization(s) in 1 Flux scenario(s)", "F2 checked 3 HelmRelease(s) in 1 Flux scenario(s)",
                     "F3 checked 2 source(s) in 1 Flux scenario(s)", "F4 checked 7 Flux module(s) in 1 Flux scenario(s)",
                     "0 Applications and 7 Flux modules checked, 0 problem(s)"):
            self.assertIn(f"check_rules: {line}\n", out)

    def test_each_failing_fixture_fails_with_its_rule_and_no_other(self):
        want = {
            "f1": [("no-orphan", "deletionPolicy must be Orphan, got None"), ("delete", "deletionPolicy must be Orphan, got 'Delete'"),
                   ("no-prune", "prune must be true, got False"), ("no-wait", "wait must be true, got None"),
                   ("wait-string", "wait must be true, got 'true'"), ("post-build", "postBuild is not allowed"),
                   ("force", "force is not allowed"), ("no-timeouts", "retryInterval is not set"), ("no-timeouts", "timeout is not set")],
            "f2": [("no-strategy", "install.strategy.name must be RetryOnFailure, got None"),
                   ("no-strategy", "upgrade.strategy.name must be RetryOnFailure, got None"),
                   ("remediate", "upgrade.strategy.name must be RetryOnFailure, got 'RemediateOnFailure'"),
                   ("retries", "install.remediation.retries is not allowed"), ("storage", "storageNamespace is not allowed"),
                   ("no-release-name", "releaseName is not set"), ("long-name", "releaseName has 54 characters; the limit is 53")],
            "f3": [("GitRepository/keelson-upstream-main", "ref.branch is not a pin; use ref.tag"),
                   ("GitRepository/keelson-upstream-main", "no ref.tag"),
                   ("OCIRepository/keelson-chart-0-x", "ref.semver is not a pin; use ref.tag or ref.digest"),
                   ("OCIRepository/keelson-chart-0-x", "no ref.tag or ref.digest"),
                   ("OCIRepository/keelson-chart-latest", "floating ref.tag 'latest'"),
                   ("GitRepository/keelson-upstream", "the name must end in -26-10-0, the slug of its pin '26.10.0'"),
                   ("OCIRepository/keelson-chart-0-5-2", "the name must end in -0-6-0, the slug of its pin '0.6.0'"),
                   ("OCIRepository/mlflow-chart-3-18-0", "ref.digest 'sha256:abc123' is not sha256:<64 hex digits>"),
                   ("OCIRepository/keelson-chart-0-6-1", "url must start with oci://"),
                   ("GitRepository/keelson-upstream-26-10-1", "secretRef must be a map with only a non-empty name"),
                   ("GitRepository/keelson-upstream-26-10-2", "secretRef must be a map with only a non-empty name"),
                   ("GitRepository/keelson-upstream-26-10-3", "certSecretRef is not allowed"),
                   ("GitRepository/keelson-upstream-26-10-3", "provider is not allowed"),
                   ("GitRepository/keelson-upstream-26-10-4", "proxySecretRef is not allowed"),
                   ("GitRepository/keelson-upstream-26-10-4", "secretRef must be a map with only a non-empty name"),
                   ("OCIRepository/keelson-chart-0-6-2", "certSecretRef must be a map with only a non-empty name"),
                   ("OCIRepository/keelson-chart-0-6-3", "serviceAccountName is not allowed"),
                   ("OCIRepository/keelson-chart-0-6-3", "verify is not allowed"),
                   ("old-source", "sourceRef GitRepository/keelson-upstream-26-03-0 is not a source rendered in this file"),
                   ("no-source", "no spec.sourceRef"), ("wrong-kind", "chartRef must name an OCIRepository, got GitRepository"),
                   ("other-namespace", "chartRef OCIRepository/keelson-chart-0-6-0 is not a source rendered in this file (namespace tenant)")],
            "f4": [("dangling", "dependsOn cert-manager is not a rendered Kustomization in namespace flux-system"),
                   ("cross-kind", "dependsOn keelson-tls is not a rendered Kustomization in namespace flux-system (it is a HelmRelease"),
                   ("keelson-profiles", "dependsOn istio is not a rendered HelmRelease in namespace flux-system (it is a Kustomization"),
                   ("other-namespace", "dependsOn istio is not a rendered Kustomization in namespace tenant"),
                   ("", "Kustomization dependsOn cycle: a -> c -> b -> a"), ("", "Kustomization dependsOn cycle: self -> self")],
        }
        for rule, expected in want.items():
            with self.subTest(rule):
                rc, out = self.fixture(f"fail-{rule}.yaml")
                got = fails(out)
                self.assertEqual((rc, rules(out)), (1, {rule.upper()}), out)
                self.assertEqual([g[1] for g in got], [e[0] for e in expected], out)
                for g, e in zip(got, expected):
                    self.assertTrue(g[2].startswith(e[1]), (g, e))

    def test_fixture_folder_holds_the_passing_set_and_one_failing_file_per_rule(self):
        self.assertEqual(sorted(f.name for f in self.FIXTURES.iterdir()), ["fail-f1.yaml", "fail-f2.yaml", "fail-f3.yaml", "fail-f4.yaml", "pass.yaml"])

    def test_f1_allows_force_false_only(self):
        self.assertEqual(self.with_sources(self.changed("dex", force=False))[0], 0)
        for bad in (True, "false"):
            rc, out = self.with_sources(self.changed("dex", force=bad))
            self.assertEqual((rc, rules(out)), (1, {"F1"}), out)

    def test_f2_upgrade_remediation_retries_fails_too(self):
        tls = self.changed("keelson-tls", upgrade={"strategy": {"name": "RetryOnFailure"}, "remediation": {"retries": 0}})
        rc, out = self.with_sources(tls)
        self.assertEqual((rc, rules(out)), (1, {"F2"}), out)
        self.assertIn("upgrade.remediation.retries is not allowed", out)

    def test_f3_digest_pins(self):
        digest = "sha256:" + "ab" * 32
        chart = copy.deepcopy(self.DOCS["keelson-chart-0-6-0"])
        for ref, name, ok in (({"tag": "0.6.0", "digest": digest}, "keelson-chart-0-6-0", True),
                              ({"digest": digest}, "keelson-chart-sha256-" + "ab" * 32, False),  # R2: a chart needs a version
                              ({"digest": digest}, "keelson-chart-0-6-0", False)):
            chart["spec"]["ref"], chart["metadata"]["name"] = ref, name
            tls = self.changed("keelson-tls", chartRef={"kind": "OCIRepository", "name": name})
            rc, out = self.run_main(self.DOCS["keelson-upstream-26-10-0"], chart, self.DOCS["istio"], tls)
            self.assertEqual(rc == 0, ok, out)
        self.assertEqual(rules(out), {"F3", "R2"})
        self.assertIn(f"the name must end in -sha256-{'ab' * 32}", out)

    def test_f3_allows_a_secret_by_name(self):  # #445
        rc, out = self.run_main(self.changed("keelson-upstream-26-10-0", secretRef={"name": "git-login"}),
                                self.changed("keelson-chart-0-6-0", secretRef={"name": "registry-login"}, certSecretRef={"name": "ca"}),
                                self.DOCS["istio"])
        self.assertEqual(rc, 0, out)
        self.assertIn("check_rules: F3 checked 2 source(s) in 1 Flux scenario(s)\n", out)

    def test_f3_never_prints_what_a_bad_secret_ref_holds(self):  # #445
        rc, out = self.with_sources(self.changed("keelson-upstream-26-10-0", secretRef={"name": "x", "password": "hunter2"}))
        self.assertEqual((rc, rules(out)), (1, {"F3"}), out)
        self.assertNotIn("hunter2", out)

    def test_r7_a_rendered_secret_fails_under_either_engine(self):  # #445, hard rule 6
        secret = {"apiVersion": "v1", "kind": "Secret", "metadata": {"name": "git-login"}, "stringData": {"password": "hunter2"}}
        for rc, out in (self.with_sources(secret), self.run_main(TestRenderedReader.APP, secret)):
            self.assertEqual((rc, rules(out)), (1, {"R7"}), out)
            self.assertIn("flux.yaml:Secret/git-login: Keelson never renders a Secret", out)
            self.assertNotIn("hunter2", out)
        for items in ([secret], {"a": secret}):  # a list is read item by item; anything else fails as a whole
            rc, out = self.with_sources({"apiVersion": "v1", "kind": "SecretList", "items": items})
            self.assertEqual((rc, rules(out)), (1, {"R7"}), out)

    def test_f3_reads_a_source_that_nothing_uses(self):
        rc, out = self.with_sources("apiVersion: source.toolkit.fluxcd.io/v1\nkind: GitRepository\nmetadata: {name: spare}\n"
                                    "spec: {url: 'https://github.com/kubeflow/manifests', ref: {commit: abc}}\n")
        self.assertEqual((rc, rules(out)), (1, {"F3"}), out)

    def test_r1_reads_the_url_of_a_source_that_nothing_uses(self):  # #400
        doc = "apiVersion: source.toolkit.fluxcd.io/v1\nkind: %s\nmetadata: {name: spare-1-0-0}\nspec: {url: '%s', ref: {tag: 1.0.0}}\n"
        for kind, url, ok in (("GitRepository", "https://github.com/kubeflow/manifests/", True),
                              ("GitRepository", "https://example.com/x", False), ("GitRepository", "", False),
                              ("GitRepository", "ghcr.io/abhishekpcnair/charts/keelson", False),
                              ("OCIRepository", "oci://ghcr.io/abhishekpcnair/charts/keelson", True),
                              ("OCIRepository", "oci://ghcr.io/mlflow/charts/mlflow", True),
                              ("OCIRepository", "oci://ghcr.io/abhishekpcnair/charts/other", False),
                              ("OCIRepository", "oci://ghcr.io/mlflow/charts/keelson", False),
                              ("OCIRepository", "oci://ghcr.io/evil/charts/keelson", False)):
            with self.subTest(kind=kind, url=url):
                rc, out = self.with_sources(doc % (kind, url))
                self.assertEqual((rc, rules(out)), (0, set()) if ok else (1, {"R1"}), out)
                if not ok:
                    self.assertIn(f"flux.yaml:{kind}/spare-1-0-0: url not allowed: {url or '<empty>'}\n", out)

    def test_f4_reads_dependson_that_is_not_a_list(self):
        rc, out = self.with_sources(self.changed("dex", dependsOn="istio"))
        self.assertEqual((rc, rules(out)), (1, {"F4"}), out)
        self.assertIn("dex: dependsOn is not a list", out)

    def test_r3_is_not_asked_of_flux(self):
        rc, out = self.fixture("pass.yaml")
        self.assertNotIn("sync-wave", out)

    def test_r1_and_r2_read_the_source_object(self):
        git = copy.deepcopy(self.DOCS["keelson-upstream-26-10-0"])
        git["spec"]["url"] = "https://github.com/evil/manifests"
        rc, out = self.run_main(git, self.DOCS["istio"])
        self.assertEqual((rc, rules(out)), (1, {"R1"}), out)
        self.assertIn("flux.yaml:istio: repo not allowed: https://github.com/evil/manifests", out)
        chart = copy.deepcopy(self.DOCS["keelson-chart-0-6-0"])
        chart["spec"]["ref"], chart["metadata"]["name"] = {"tag": "0.6"}, "keelson-chart-0-6"
        rc, out = self.run_main(self.DOCS["keelson-upstream-26-10-0"], self.DOCS["istio"], chart,
                                self.changed("keelson-tls", chartRef={"kind": "OCIRepository", "name": "keelson-chart-0-6"}))
        self.assertEqual((rc, rules(out)), (1, {"R2"}), out)
        self.assertIn("flux.yaml:keelson-tls: chart ref '0.6' is not an exact SemVer version", out)

    def test_third_party_chart_rules_run_on_flux(self):
        chart = copy.deepcopy(self.DOCS["keelson-chart-0-6-0"])
        chart["spec"].update(url="oci://ghcr.io/mlflow/charts/other", ref={"tag": "3.18.0-rc1"})
        chart["metadata"]["name"] = "other-chart-3-18-0-rc1"
        hr = self.changed("keelson-tls", chartRef={"kind": "OCIRepository", "name": "other-chart-3-18-0-rc1"}, values={"ingress": {}})
        rc, out = self.run_main(self.DOCS["keelson-upstream-26-10-0"], self.DOCS["istio"], chart, hr)
        self.assertEqual(rc, 1, out)
        for text in ("R1 ", "chart ghcr.io/mlflow/charts/other is not in CHART_REPOS", "third-party chart ref '3.18.0-rc1' is not a stable",
                     "spec.values sets 'ingress'"):
            self.assertIn(text, out)

    def test_r4_reads_patches_and_post_renderers(self):
        bare = [{"target": {"kind": "Deployment"}, "patch": "spec: {replicas: 2}"}]
        for doc in (self.changed("dex", patches=bare), self.changed("keelson-tls", postRenderers=[{"kustomize": {"patches": bare}}])):
            rc, out = self.with_sources(doc)
            self.assertEqual((rc, rules(out)), (1, {"R4"}), out)
            self.assertEqual(out.count("FAIL R4 "), 3, out)
            self.assertIn(":patches[0]: missing header line '# purpose:'", out)

    def test_r5_reads_patches_post_renderers_values_and_images(self):
        head = "# purpose: x\n# upstream: none\n# remove-when: never\n"
        evil = [{"target": {"kind": "Deployment"}, "patch": head + "- op: replace\n  path: /spec/template/spec/containers/0/image\n  value: evil.io/x:1\n"}]
        for doc, message in (
                (self.changed("dex", patches=evil), "inline patch sets an image"),
                (self.changed("keelson-tls", postRenderers=[{"kustomize": {"patches": []}}, {"kustomize": {"patches": evil}}]), "inline patch sets an image"),
                (self.changed("dex", images=[{"name": "dex", "newTag": "v9"}]), "kustomize.images override is not allowed"),
                (self.changed("keelson-tls", postRenderers=[{"kustomize": {"images": [{"name": "x", "newName": "evil.io/x"}]}}]),
                 "kustomize.images override is not allowed"),
                (self.changed("keelson-tls", values={"a": {"image": "evil.io/x"}}), "spec.values sets an image"),
                (self.changed("keelson-tls", valuesFrom=[{"kind": "ConfigMap", "name": "v"}]), "valuesFrom is not allowed")):
            with self.subTest(message=message, kind=doc["kind"]):
                rc, out = self.with_sources(doc)
                self.assertEqual((rc, rules(out)), (1, {"R5"}), out)
                self.assertEqual(out.count("FAIL "), 1, out)
                self.assertIn(f"flux.yaml:{doc['metadata']['name']}: {message}", out)

    def test_patches_are_checked_when_the_source_is_not_rendered(self):
        doc = self.changed("dex", patches=[{"target": {"kind": "Deployment"}, "patch": "spec: {image: evil.io/x}"}])
        rc, out = self.run_main(self.DOCS["keelson-chart-0-6-0"], doc)
        self.assertEqual((rc, rules(out)), (1, {"F3", "F4", "R4", "R5"}), out)  # F4: istio is not rendered here

    def test_pinned_config_exemption_holds_on_flux(self):
        entry = {"patch": art_patch(), "target": PinnedConfigTest.TARGET}
        kserve = self.changed("dex", path="./applications/kserve/kserve", patches=[entry])
        self.assertEqual(self.with_sources(kserve)[0], 0)
        rc, out = self.with_sources(self.changed("dex", path="./applications/kserve/kserve-ui", patches=[entry]))
        self.assertEqual((rc, rules(out)), (1, {"R5"}), out)

    def test_guard_did_not_run(self):
        # A scenario that asks for Flux and renders none of it: every count is zero.
        rc, out = self.run_main(TestRenderedReader.APP, values="gitops: {engine: flux}\n")
        self.assertEqual(rc, 1, out)
        for rule, what in (("R1 to R5", "Flux module(s)"), ("F1", "Kustomization(s)"), ("F3", "source(s)"), ("F4", "Flux module(s)")):
            self.assertIn(f"FAIL {rule} guard did not run: 1 Flux scenario(s), but 0 {what} checked\n", out)
        self.assertNotIn("FAIL F2", out)  # no HelmRelease is rendered
        self.assertIn("1 Applications checked, 4 problem(s)", out)

    def test_f2_may_be_zero_only_when_no_helmrelease_is_rendered(self):
        rc, out = self.run_main(self.DOCS["keelson-upstream-26-10-0"], self.DOCS["istio"])
        self.assertEqual(rc, 0, out)
        self.assertIn("check_rules: F2 checked 0 HelmRelease(s) in 1 Flux scenario(s)\n", out)
        # A HelmRelease that the reader did not take for a Flux one (another API group).
        rc, out = self.run_main(self.DOCS["keelson-upstream-26-10-0"], self.DOCS["istio"], "apiVersion: example.com/v1\nkind: HelmRelease\n")
        self.assertEqual((rc, rules(out)), (1, {"F2"}), out)
        self.assertIn("FAIL F2 guard did not run: 1 Flux scenario(s), but 0 HelmRelease(s) checked", out)

    def test_argocd_render_prints_no_flux_line(self):
        rc, out = self.run_main(TestRenderedReader.APP, values="{}\n")
        self.assertEqual(rc, 0, out)
        self.assertEqual(out, "check_rules: R0 read 1 module(s) from 1 rendered file(s)\ncheck_rules: 1 Applications checked, 0 problem(s)\n")

    def test_pin_slug(self):
        for pin, slug in (("26.10.0", "26-10-0"), ("0.6.0-e2e.1", "0-6-0-e2e-1"), ("V1.2.3_RC", "v1-2-3-rc"), ("a..b", "a-b")):
            self.assertEqual(pin_slug(pin), slug)


class TestRenderedReader(unittest.TestCase):
    """R0 (#380): main reads --rendered with hack/rendered_modules.py and fails closed."""

    APP = ("apiVersion: argoproj.io/v1alpha1\nkind: Application\nmetadata:\n  name: dex\n"
           "  labels: {app.kubernetes.io/part-of: keelson, keelson.io/module: dex}\n"
           "  annotations: {argocd.argoproj.io/sync-wave: '10'}\n"
           "spec: {source: {repoURL: https://github.com/kubeflow/manifests, targetRevision: 26.10.0, path: common/dex/base}}\n")
    PROFILE = "apiVersion: kubeflow.org/v1\nkind: Profile\nmetadata: {name: a, labels: {keelson.io/module: profiles}}\n"
    FLUX = "apiVersion: kustomize.toolkit.fluxcd.io/v1\nkind: Kustomization\nmetadata: {name: dex}\n"
    ALERT = "apiVersion: notification.toolkit.fluxcd.io/v1beta3\nkind: Alert\nmetadata: {name: dex}\n"

    def run_main(self, renders, values=None, scenarios=True):
        with tempfile.TemporaryDirectory() as d:
            d = pathlib.Path(d)
            (d / "render").mkdir()
            for name, text in renders.items():
                (d / "render" / f"{name}.yaml").write_text(text)
            for name, text in (values or {}).items():
                (d / "golden" / name).mkdir(parents=True)
                (d / "golden" / name / "values.yaml").write_text(text)
            cmd = [sys.executable, str(REPO / "hack/check_rules.py"), "--rendered", str(d / "render")]
            r = subprocess.run(cmd + (["--scenarios", str(d / "golden")] if scenarios else []), capture_output=True, text=True)
            return r.returncode, r.stdout

    def test_parent_and_component_pass_and_the_count_is_printed(self):
        rc, out = self.run_main({"core": self.APP, "comp": self.PROFILE}, {"comp": "component: profiles\n", "core": "{}\n"})
        self.assertEqual(rc, 0, out)
        self.assertIn("check_rules: R0 read 1 module(s) from 2 rendered file(s)\n", out)
        self.assertIn("check_rules: 1 Applications checked, 0 problem(s)\n", out)

    def test_unknown_flux_kind_fails_with_the_kind_named(self):
        rc, out = self.run_main({"core": self.APP + "---\n" + self.ALERT}, {"core": "{}\n"})
        self.assertEqual(rc, 1, out)
        self.assertRegex(out, r"FAIL R0 \S+/core\.yaml: no reader for kind Alert \(notification\.toolkit\.fluxcd\.io/v1beta3\)")

    def test_unread_flux_render_is_not_zero_problems(self):
        rc, out = self.run_main({"core": self.ALERT}, {"core": "{}\n"})
        self.assertEqual(rc, 1, out)
        self.assertIn("0 Applications checked, 2 problem(s)", out)

    def test_bare_flux_kustomization_fails_the_flux_rules(self):
        rc, out = self.run_main({"core": self.FLUX}, {"core": "{}\n"})
        self.assertEqual(rc, 1, out)
        self.assertEqual(rules(out), {"R0", "F1", "F3"})  # R0: it has no Keelson labels
        self.assertIn("0 Applications and 1 Flux modules checked, ", out)

    def test_no_rendered_file_fails(self):
        # Amendment after wave 1: `make rules` without a render used to print "0 Applications checked, 0 problem(s)".
        with tempfile.TemporaryDirectory() as d:
            (pathlib.Path(d) / "notes.txt").write_text("not a render")
            for path in (d, str(pathlib.Path(d) / "missing")):
                r = subprocess.run([sys.executable, str(REPO / "hack/check_rules.py"), "--rendered", path], capture_output=True, text=True)
                self.assertEqual(r.returncode, 1, r.stdout)
                self.assertIn(f"FAIL R0 {path}: no rendered file (*.yaml), so no rule ran on rendered output", r.stdout)
                self.assertIn("0 Applications checked, 1 problem(s)", r.stdout)

    def test_patches_that_are_not_a_list_fail(self):
        # Amendment after wave 1: this read as "no patches", so R4 and R5 passed.
        app = self.APP.replace("path: common/dex/base", "path: common/dex/base, kustomize: {patches: {patch: 'image: x'}}")
        rc, out = self.run_main({"core": app}, {"core": "{}\n"})
        self.assertEqual(rc, 1, out)
        self.assertRegex(out, r"FAIL R0 \S+/core\.yaml: Application dex: kustomize\.patches is not a list")
        errors = []
        check_app("f", yaml.safe_load(app), DEFAULT_ALLOWED, errors)
        self.assertEqual([e[:3] for e in errors], ["R0 ", "R5 "])  # R5 still reads the text it can find

    def test_engine_object_inside_a_list_is_checked(self):
        app = yaml.safe_load(self.APP.replace("26.10.0", "main"))
        rc, out = self.run_main({"core": yaml.safe_dump({"apiVersion": "v1", "kind": "List", "items": [app]})}, {"core": "{}\n"})
        self.assertEqual(rc, 1, out)
        self.assertIn("core.yaml:dex: floating targetRevision 'main'", out)
        self.assertIn("1 Applications checked, 1 problem(s)", out)

    def test_default_scenarios_folder_is_tests_golden_under_repo(self):
        # Without --scenarios, R0 finds values.yaml in <--repo>/tests/golden: the component render passes only then.
        with tempfile.TemporaryDirectory() as d:
            d = pathlib.Path(d)
            for path, text in (("render/comp.yaml", self.PROFILE), ("tests/golden/comp/values.yaml", "component: profiles\n"),
                               ("charts/keelson/values.yaml", "upstream: {manifestsRef: 26.10.0}\n")):
                (d / path).parent.mkdir(parents=True, exist_ok=True)
                (d / path).write_text(text)
            subprocess.run(["git", "init", "-q", str(d)], check=True)
            cmd = [sys.executable, str(REPO / "hack/check_rules.py"), "--rendered", str(d / "render")]
            with_repo = subprocess.run(cmd + ["--repo", str(d)], capture_output=True, text=True)
            self.assertEqual(with_repo.returncode, 0, with_repo.stdout + with_repo.stderr)
            without = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(without.returncode, 1, without.stdout)
            self.assertIn("comp.yaml: no delivery object", without.stdout)

    def test_parent_with_zero_applications_fails(self):
        for text in ("", self.PROFILE):
            rc, out = self.run_main({"core": text}, {"core": "domain: example.com\n"})
            self.assertEqual(rc, 1, out)
            self.assertRegex(out, r"FAIL R0 \S+/core\.yaml: no delivery object")

    def test_component_with_an_application_fails(self):
        rc, out = self.run_main({"comp": self.APP}, {"comp": "component: profiles\n"})
        self.assertEqual(rc, 1, out)
        self.assertIn("the scenario sets component: and must yield none", out)

    def test_file_without_a_scenario_is_a_parent(self):
        self.assertEqual(self.run_main({"comp": self.PROFILE}, scenarios=False)[0], 1)
        self.assertEqual(self.run_main({"core": self.APP}, scenarios=False)[0], 0)

    def test_component_resource_with_an_image_still_fails_r5(self):
        rc, out = self.run_main({"comp": self.PROFILE + "spec: {image: x}\n"}, {"comp": "component: profiles\n"})
        self.assertEqual(rc, 1, out)
        self.assertIn("Keelson-owned resource sets an image", out)


class TestUpstreamRepos(unittest.TestCase):
    """R1 accepts kubeflow/manifests and its new name, kubeflow/community-distribution, exactly (#201)."""

    OLD, NEW = "https://github.com/kubeflow/manifests", "https://github.com/kubeflow/community-distribution"

    def run_app(self, repo, rev="26.10.0"):
        src = {"repoURL": repo, "targetRevision": rev, "path": "common/dex/base"}
        app = {"metadata": {"name": "dex", "annotations": {"argocd.argoproj.io/sync-wave": "10"}},
               "spec": {"source": src}}
        errors = []
        check_app("f", app, DEFAULT_ALLOWED + sorted(CHART_REPOS), errors)
        return errors

    def test_both_names_are_allowed(self):
        self.assertEqual(UPSTREAM_REPOS, (self.OLD, self.NEW))
        for repo in (self.OLD, self.NEW, self.NEW + "/"):
            with self.subTest(repo):
                self.assertEqual(self.run_app(repo), [])

    def test_other_forms_fail_r1(self):
        for repo in (self.NEW + ".git", "http://github.com/kubeflow/community-distribution",
                     "https://github.com/Kubeflow/Community-Distribution", "https://github.com/evil/community-distribution",
                     self.NEW + "-fork", "https://gitlab.com/kubeflow/community-distribution"):
            with self.subTest(repo):
                errors = self.run_app(repo)
                self.assertTrue(any(e.startswith("R1 ") and "repo not allowed" in e for e in errors), errors)

    def test_floating_ref_on_new_url_fails_r2(self):
        errors = self.run_app(self.NEW, rev="master")
        self.assertTrue(any(e.startswith("R2 ") and "floating targetRevision" in e for e in errors), errors)


class UpstreamFacts(unittest.TestCase):
    """U1 (#285): a comment that names the pinned tag carries upstream-fact:."""
    T = "26.10.0"

    def test_marked_hash_comment_passes(self):
        self.assertEqual(unmarked_facts("x.sh", "# upstream-fact: upstream sets 9 webhooks at 26.10.0\n", self.T), [])

    def test_unmarked_hash_comment_fails_with_line(self):
        self.assertEqual(unmarked_facts("x.sh", "set -e\nN=9   # at 26.10.0\n", self.T), [2])

    def test_value_is_not_a_comment(self):
        self.assertEqual(unmarked_facts("x.yaml", 'targetRevision: "26.10.0"\n', self.T), [])

    def test_template_comment_block(self):
        text = "{{/*\nFacts at 26.10.0: x\n*/}}\nref: 26.10.0\n{{- /* one line at 26.10.0 */}}\n"
        self.assertEqual(unmarked_facts("a.tpl", text, self.T), [2, 5])

    def test_python_docstring(self):
        text = '"""Tool.\n\nUpstream opts out x at 26.10.0.\n"""\nTAG = "26.10.0"\n'
        self.assertEqual(unmarked_facts("t.py", text, self.T), [3])

    def test_python_by_shebang(self):
        text = '#!/usr/bin/env python3\n"""at 26.10.0"""\nx = "26.10.0"\n'
        self.assertEqual(unmarked_facts("hack/tool", text, self.T), [2])

    def test_hash_not_after_space_is_not_a_comment(self):
        self.assertEqual(unmarked_facts("x.sh", 'n=${#a[@]}; v=26.10.0\nu=https://x/#a 26.10.0\n', self.T), [])

    def test_hash_comment_with_quotes_opens_no_string(self):
        self.assertEqual(unmarked_facts("t.py", 'x = 1  # """\nTAG = "26.10.0"\n', self.T), [])

    def test_repo_scope(self):
        with tempfile.TemporaryDirectory() as d:
            repo = pathlib.Path(d)
            files = {
                "charts/keelson/values.yaml": 'upstream:\n  manifestsRef: "26.10.0"\n',
                "charts/keelson/templates/_a.tpl": "{{/* at 26.10.0 */}}\n",
                "charts/keelson/Chart.yaml": "# at 26.10.0\n",
                "hack/tool.sh": "set -e\n# at 26.10.0\n",
                "hack/ok.sh": "# upstream-fact: at 26.10.0\n",
                "hack/test_tool.py": "# at 26.10.0\n",
                "tests/e2e/README.md": "# at 26.10.0\n",
                "tests/e2e/x.sh": "# at 26.10.0\n",
                "docs/a.sh": "# at 26.10.0\n",
            }
            for f, text in files.items():
                (repo / f).parent.mkdir(parents=True, exist_ok=True)
                (repo / f).write_text(text)
            env = {"PATH": os.environ.get("PATH", ""), "HOME": d, "GIT_CEILING_DIRECTORIES": str(repo.parent)}
            subprocess.run(["git", "init", "-q", d], check=True, env=env)
            subprocess.run(["git", "-C", d, "add", "."], check=True, env=env)
            errors = []
            check_upstream_facts(repo, errors)
        self.assertEqual(sorted(e.split()[1] for e in errors),
                         ["charts/keelson/templates/_a.tpl:1:", "hack/tool.sh:2:", "tests/e2e/x.sh:1:"])

    def test_other_tag_is_not_checked(self):
        self.assertEqual(unmarked_facts("x.sh", "# at 26.03.1\n", self.T), [])


if __name__ == "__main__":
    unittest.main()
