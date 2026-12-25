"""Unit tests for hack/argo_freeze.py. Run: python3 -m unittest hack/test_argo_freeze.py (needs helm and git)"""
import contextlib
import io
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import argo_freeze as af  # noqa: E402

GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
           "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "PATH": os.environ.get("PATH", "")}
CHART = 'apiVersion: v2\nname: keelson\nversion: 0.0.1\nappVersion: "1"\n'
CM = ("apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: {{ .Values.name }}\n"
      "data:\n  v: {{ .Chart.Version }}-{{ .Chart.AppVersion }}\n")
SCHEMA = {"type": "object", "additionalProperties": False, "properties": {"name": {"type": "string"}}}


def git(root, *args):
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, env=GIT_ENV)


class ArgoFreeze(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)
        self.write("charts/keelson/Chart.yaml", CHART)
        self.write("charts/keelson/values.yaml", "name: x\n")
        self.write("charts/keelson/values.schema.json", json.dumps(SCHEMA))
        self.write("charts/keelson/templates/cm.yaml", CM)
        self.write("charts/keelson/templates/NOTES.txt", "Keelson {{ .Chart.Version }} for {{ .Values.name }}.\n")
        self.write("tests/golden/README.md", "not a scenario\n")
        self.write("tests/golden/a/values.yaml", "name: a\n")
        self.write("tests/golden/b/values.yaml", "name: b\n")
        self.write("tests/argo-freeze/BASELINE", "v0.0.1\n")
        git(self.root, "init", "-q", "-b", "main")
        self.tag("v0.0.1")

    def write(self, path, text):
        f = self.root / path
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)

    def tag(self, name):
        git(self.root, "add", ".")
        git(self.root, "commit", "-qm", name)
        git(self.root, "tag", name)

    def add_engine(self, template=CM):
        gitops = {"type": "object", "properties": {"engine": {"enum": ["argocd", "flux"]}}}
        schema = {**SCHEMA, "properties": {**SCHEMA["properties"], "gitops": gitops}}
        self.write("charts/keelson/values.schema.json", json.dumps(schema))
        self.write("charts/keelson/templates/cm.yaml", template)

    def check(self, code, *texts, args=()):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            got = af.main(["--root", str(self.root), *args])
        self.assertEqual(got, code, out.getvalue())
        for text in texts:
            self.assertIn(text, out.getvalue())
        return out.getvalue()

    def test_unchanged_chart_passes(self):
        self.check(0, "compared 2 scenarios (baseline has 2)", "head modes: default engine\n")

    def test_version_only_change_passes(self):
        self.write("charts/keelson/Chart.yaml", CHART.replace("0.0.1", "0.0.2").replace('"1"', '"2"'))
        self.check(0)

    def test_one_byte_in_a_template_fails_for_every_scenario(self):
        self.write("charts/keelson/templates/cm.yaml", CM.replace("  v:", "  w:"))
        self.check(1, "FAIL a (default engine): manifests differ", "FAIL b (default engine)", "+  w: 0.0.1-1")

    def test_changed_notes_line_fails(self):
        self.write("charts/keelson/templates/NOTES.txt", "Keelson {{ .Chart.Version }} for {{ .Values.name }}!\n")
        out = self.check(1, "FAIL a (default engine): NOTES differ", "+Keelson 0.0.1 for a!")
        self.assertNotIn("manifests differ", out)

    def test_no_notes_on_either_side_fails(self):
        (self.root / "charts/keelson/templates/NOTES.txt").unlink()
        self.tag("v0.0.2")
        self.check(1, "no NOTES", args=("--baseline", "v0.0.2"))

    def test_missing_baseline_tag_fails(self):
        git(self.root, "tag", "-d", "v0.0.1")
        self.check(1, "cannot read baseline tag 'v0.0.1'")

    def test_a_branch_is_not_a_baseline_tag(self):
        self.check(1, "cannot read baseline tag 'main'", args=("--baseline", "main"))

    def test_empty_or_missing_baseline_file_fails(self):
        self.write("tests/argo-freeze/BASELINE", "\n")
        self.check(1, "is empty")
        (self.root / "tests/argo-freeze/BASELINE").unlink()
        self.check(1, "FAIL")

    def test_baseline_flag_overrides_the_file(self):
        self.write("charts/keelson/templates/cm.yaml", CM.replace("  v:", "  w:"))
        self.tag("v0.0.2")
        self.check(1)
        self.check(0, "baseline v0.0.2", args=("--baseline", "v0.0.2"))

    def test_scenario_missing_at_head_fails(self):
        shutil.rmtree(self.root / "tests/golden/b")
        self.check(1, "FAIL b: no values.yaml in head", "compared 1 scenarios (baseline has 2)")

    def test_scenario_without_values_at_the_baseline_fails(self):
        self.write("tests/golden/c/expected.yaml", "")
        self.tag("v0.0.2")
        self.check(1, "FAIL c: no values.yaml in baseline and head", args=("--baseline", "v0.0.2"))

    def test_baseline_values_are_used_and_new_scenarios_ignored(self):
        self.write("tests/golden/a/values.yaml", "bad: key\n")
        self.write("tests/golden/new/values.yaml", "bad: key\n")
        self.check(0, "compared 2 scenarios")

    def test_head_that_does_not_render_fails(self):
        self.write("charts/keelson/templates/cm.yaml", '{{ fail "boom" }}')
        self.check(1, "FAIL a (default engine): head chart:", "boom")

    def test_engine_mode_runs_when_the_schema_has_it(self):
        self.add_engine()
        self.check(0, "head modes: default engine, gitops.engine=argocd")

    def test_engine_mode_difference_fails(self):
        self.add_engine(CM + "{{ if .Values.gitops }}  x: y{{ end }}\n")
        out = self.check(1, "FAIL a (gitops.engine=argocd): manifests differ")
        self.assertNotIn("(default engine): manifests", out)

    def test_baseline_that_knows_the_engine_gets_it_too(self):
        engine = CM + "  engine: {{ (.Values.gitops | default dict).engine | default \"argocd\" }}\n"
        self.add_engine(engine)
        self.write("tests/golden/b/values.yaml", "name: b\ngitops: {engine: flux}\n")
        self.tag("v0.0.2")
        args = ("--baseline", "v0.0.2")
        self.check(0, "head modes: default engine, gitops.engine=argocd", args=args)
        # A change of the ArgoCD output only, in a scenario whose values say flux, still fails.
        self.add_engine(engine.replace(
            "engine: {{", "engine: {{ if eq ((.Values.gitops | default dict).engine | default \"argocd\") \"argocd\" }}x{{ end }}{{"))
        out = self.check(1, "FAIL b (gitops.engine=argocd): manifests differ", "+  engine: xargocd", args=args)
        self.assertNotIn("FAIL b (default engine)", out)

    def test_gitops_without_a_readable_engine_fails(self):
        schema = {**SCHEMA, "properties": {**SCHEMA["properties"], "gitops": {"$ref": "#/$defs/gitops"}}}
        self.write("charts/keelson/values.schema.json", json.dumps(schema))
        self.check(1, "no `gitops.properties.engine`")

    def test_baseline_with_no_scenario_fails(self):
        for name in "ab":
            shutil.rmtree(self.root / "tests/golden" / name)
        self.tag("v0.0.2")
        self.check(1, "v0.0.2 has no scenario under tests/golden", args=("--baseline", "v0.0.2"))

    def test_helm_never_reads_the_callers_kubeconfig(self):
        real, seen = subprocess.run, []

        def spy(cmd, **kw):
            if cmd[0] == "helm":
                seen.append((kw.get("env") or os.environ).get("KUBECONFIG"))
            return real(cmd, **kw)
        with mock.patch.dict(os.environ, {"KUBECONFIG": "/caller/config"}), mock.patch.object(af.subprocess, "run", spy):
            self.check(0)
        self.assertEqual(set(seen), {os.devnull})

    def test_chart_without_exactly_one_version_line_fails(self):
        for key, chart in (("version", CHART + "version: 0.0.1\n"), ("appVersion", CHART.replace("appVersion", "x"))):
            with self.subTest(key=key):
                self.write("charts/keelson/Chart.yaml", chart)
                self.check(1, f"exactly one `{key}:` line")  # wrong at head only
                self.tag(f"v0.1.{len(key)}")
                self.write("charts/keelson/Chart.yaml", CHART)
                self.check(1, f"exactly one `{key}:` line", args=("--baseline", f"v0.1.{len(key)}"))

    def test_empty_notes_on_both_sides_fails(self):
        self.write("charts/keelson/templates/NOTES.txt", "\n  {{ .Values.none }}\n")
        self.tag("v0.0.2")
        self.check(1, "no NOTES", args=("--baseline", "v0.0.2"))

    def test_missing_helm_fails(self):
        real = subprocess.run

        def no_helm(cmd, **kw):
            if cmd[0] == "helm":
                raise FileNotFoundError("helm")
            return real(cmd, **kw)
        with mock.patch.object(af.subprocess, "run", no_helm):
            self.check(1, "could not run helm")


if __name__ == "__main__":
    unittest.main()
