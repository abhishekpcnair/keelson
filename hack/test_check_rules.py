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

from check_rules import (  # noqa: E402
    check_app, check_resource, check_symlinks, check_templates, check_workflows, patch_sets_image,
)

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


if __name__ == "__main__":
    unittest.main()
