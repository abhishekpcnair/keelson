"""Unit tests for hack/golden_compat.py. Run: python3 -m unittest hack/test_golden_compat.py"""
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
import golden_compat as gc  # noqa: E402
import schema_compat as sc  # noqa: E402

GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
           "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "PATH": os.environ.get("PATH", "")}
SCHEMA = {"type": "object", "additionalProperties": False,
          "properties": {"name": {"type": "string"}, "old": {"type": "string"}}}
HEADER = "| Key | Changed in | What changed | What to do |\n|---|---|---|---|\n"


def git(root, *args):
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, env=GIT_ENV)


def ok(root, values_file):
    return None


class Rows(unittest.TestCase):
    def test_golden_rows_parsed_and_ignored_by_schema_compat(self):
        text = HEADER + "| `golden/kind-core` | v0.5.0 | x | y |\n| `policy` | v0.1.0 | x | y |\n"
        self.assertEqual(gc.parse_golden_rows(text), {"golden/kind-core": "v0.5.0"})
        self.assertEqual(sc.parse_deprecations(text), {"policy": "v0.1.0"})

    def test_only_first_column_counts(self):
        self.assertEqual(gc.parse_golden_rows("| `x` | v0.5.0 | see `golden/a` | y |\n"), {})


class EndToEnd(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        chart = self.root / "charts/keelson"
        (chart / "templates").mkdir(parents=True)
        (chart / "Chart.yaml").write_text("apiVersion: v2\nname: keelson\nversion: 0.0.2\n")
        (chart / "values.yaml").write_text("name: x\n")
        (chart / "templates/cm.yaml").write_text(
            "apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: {{ .Values.name }}\n")
        self.schema = chart / "values.schema.json"
        self.schema.write_text(json.dumps(SCHEMA))
        self.scenario("old", "name: a\nold: b\n")
        self.scenario("plain", "name: c\n")
        (self.root / "tests/golden/empty").mkdir(parents=True)
        (self.root / "tests/golden/empty/expected.yaml").write_text("")
        (self.root / "docs").mkdir()
        self.rows("")
        git(self.root, "init", "-q", "-b", "main")
        git(self.root, "add", ".")
        git(self.root, "commit", "-qm", "base")
        git(self.root, "tag", "v0.0.1")

    def tearDown(self):
        self.tmp.cleanup()

    def scenario(self, name, text):
        d = self.root / "tests/golden" / name
        d.mkdir(parents=True, exist_ok=True)
        (d / "values.yaml").write_text(text)

    def rows(self, body):
        (self.root / "docs/deprecations.md").write_text(HEADER + body)

    def drop_old_key(self):
        s = json.loads(json.dumps(SCHEMA))
        del s["properties"]["old"]
        self.schema.write_text(json.dumps(s))

    def run_main(self, *extra, ci=False, render=ok):
        env = {k: v for k, v in os.environ.items() if k != "CI"}
        if ci:
            env["CI"] = "true"
        out = io.StringIO()
        with mock.patch.dict(os.environ, env, clear=True), contextlib.redirect_stdout(out):
            code = gc.main(["--root", str(self.root), *extra], render=render)
        return code, out.getvalue()

    def need_helm(self):
        if shutil.which("helm") is None:
            if os.environ.get("CI"):
                self.fail("helm is not on PATH in CI")
            self.skipTest("helm is not on PATH")

    # Real helm: cases 1 to 4.
    def test_unchanged_chart_passes(self):
        self.need_helm()
        code, out = self.run_main(render=gc.helm_render)
        self.assertEqual(code, 0, out)
        self.assertIn("OK, 2 scenario(s) from v0.0.1 render, 0 skipped", out)

    def test_dropped_key_fails_and_names_scenario_and_base(self):
        self.need_helm()
        self.drop_old_key()
        code, out = self.run_main(render=gc.helm_render)
        self.assertEqual(code, 1, out)
        self.assertIn("golden-compat: old (from v0.0.1) no longer renders: ", out)
        self.assertIn("'old' not allowed", out)
        self.assertNotIn("plain (from", out)

    def test_active_row_skips(self):
        self.need_helm()
        self.drop_old_key()
        self.rows("| `golden/old` | v0.0.2 | x | y |\n")
        code, out = self.run_main(render=gc.helm_render)
        self.assertEqual(code, 0, out)
        self.assertIn("SKIP old (docs/deprecations.md row `golden/old`)", out)
        self.assertIn("OK, 1 scenario(s) from v0.0.1 render, 1 skipped", out)

    def test_expired_row_fails(self):
        self.need_helm()
        self.drop_old_key()
        self.rows("| `golden/old` | v0.0.1 | x | y |\n")
        code, out = self.run_main(render=gc.helm_render)
        self.assertEqual(code, 1, out)
        self.assertIn("old (from v0.0.1) no longer renders", out)

    # Stubbed renderer: cases 5 to 8.
    def test_no_tag_skips_locally_fails_in_ci_and_base_overrides(self):
        git(self.root, "tag", "-d", "v0.0.1")
        self.assertEqual(self.run_main(), (0, "golden-compat: SKIP, no v* tag found (a shallow clone has no tags)\n"))
        code, out = self.run_main(ci=True)
        self.assertEqual(code, 1)
        self.assertIn("FAIL, no v* tag found in CI", out)
        code, out = self.run_main("--base", "main", ci=True)
        self.assertEqual(code, 0, out)
        self.assertIn("OK, 2 scenario(s) from main render", out)

    def test_folder_without_values_ignored_and_removed_scenario_still_checked(self):
        shutil.rmtree(self.root / "tests/golden/plain")
        seen = []
        code, out = self.run_main(render=lambda root, f: seen.append(f.name))
        self.assertEqual(code, 0, out)
        self.assertEqual(seen, ["old.yaml", "plain.yaml"])

    def test_values_rendered_from_base_not_working_tree(self):
        self.scenario("plain", "name: edited\n")
        texts = {}
        self.run_main(render=lambda root, f: texts.setdefault(f.name, f.read_text()))
        self.assertEqual(texts["plain.yaml"], "name: c\n")

    def test_stale_and_unknown_rows_warn(self):
        self.rows("| `golden/plain` | v0.0.2 | x | y |\n| `golden/nope` | v0.0.2 | x | y |\n")
        code, out = self.run_main()
        self.assertEqual(code, 0, out)
        self.assertIn("WARN, plain renders fine; the docs/deprecations.md row `golden/plain` is not needed", out)
        self.assertIn("OK, 2 scenario(s) from v0.0.1 render, 0 skipped", out)
        self.assertIn("WARN, docs/deprecations.md row `golden/nope` names no scenario at v0.0.1", out)

    def test_row_without_version_warns_and_skips_nothing(self):
        self.rows("| `golden/old` | v0.5.0 (planned) | x | y |\n")
        code, out = self.run_main(render=lambda root, f: "Error: bad" if f.name == "old.yaml" else None)
        self.assertEqual(code, 1, out)
        self.assertIn("golden-compat: WARN, row `golden/old` has no version in 'Changed in' ('v0.5.0 (planned)')", out)
        self.assertNotIn("schema-compat:", out)
        self.assertIn("old (from v0.0.1) no longer renders", out)

    def test_every_failure_listed(self):
        code, out = self.run_main(render=lambda root, f: "Error: bad\nline 2")
        self.assertEqual(code, 1)
        self.assertIn("old (from v0.0.1) no longer renders: Error: bad\n    line 2", out)
        self.assertIn("plain (from v0.0.1) no longer renders", out)
        self.assertIn("2 scenario(s) from v0.0.1 no longer render", out)

    def test_missing_helm_fails(self):
        def missing(root, f):
            raise FileNotFoundError("helm")
        code, out = self.run_main(render=missing)
        self.assertEqual(code, 1)
        self.assertIn("helm is not on PATH", out)

        def denied(root, f):
            raise PermissionError("helm: permission denied")
        code, out = self.run_main(render=denied)
        self.assertEqual(code, 1)
        self.assertIn("FAIL, could not run helm: helm: permission denied", out)

    def test_base_without_scenarios(self):
        git(self.root, "rm", "-q", "tests/golden/old/values.yaml", "tests/golden/plain/values.yaml")
        git(self.root, "commit", "-qm", "none")
        self.assertEqual(self.run_main("--base", "main")[0], 0)
        code, out = self.run_main("--base", "main", ci=True)
        self.assertEqual(code, 1)
        self.assertIn("no scenario with a values.yaml", out)
        git(self.root, "rm", "-rq", "tests/golden")
        git(self.root, "commit", "-qm", "gone")
        self.assertIn("SKIP, main has no tests/golden", self.run_main("--base", "main", ci=True)[1])


if __name__ == "__main__":
    unittest.main()
