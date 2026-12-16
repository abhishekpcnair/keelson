"""Offline tests for tests/e2e/lib/app_info.py (#214): the spec.info check that run.sh runs after the wait."""
import copy
import importlib.util
import json
import pathlib
import subprocess
import sys
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = pathlib.Path(__file__).parent / "lib" / "app_info.py"
_spec = importlib.util.spec_from_file_location("app_info", SCRIPT)
app_info = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(app_info)


def golden(scenario):
    """The Applications of a golden snapshot, as `kubectl get applications -o json` returns them."""
    docs = yaml.safe_load_all((ROOT / "tests/golden" / scenario / "expected.yaml").read_text())
    return {"items": [d for d in docs if isinstance(d, dict) and d.get("kind") == "Application"]}


def run(apps):
    return subprocess.run([sys.executable, str(SCRIPT)], input=json.dumps(apps), capture_output=True, text=True)


class AppInfo(unittest.TestCase):
    def test_goldens_pass(self):
        for scenario in ("kind-core", "kserve"):
            self.assertEqual(run(golden(scenario)).returncode, 0, scenario)

    def test_bad_rows_fail(self):
        apps = copy.deepcopy(golden("kind-core"))
        info = apps["items"][0]["spec"]["info"]
        info.append({"name": "Owner", "value": "platform-team"})  # an override row is allowed
        self.assertEqual(app_info.problems(apps), [])
        info[0]["value"], info[2]["value"] = "https://example.com/docs", "beta"  # Docs, Stability
        info.append({"name": "Troubleshooting", "value": "x"})  # a second row
        self.assertEqual([p.split(":")[0] for _, p in app_info.problems(apps)], ["Docs", "Troubleshooting", "Stability"])
        out = run(apps)
        self.assertEqual(out.returncode, 1)
        self.assertIn(apps["items"][0]["metadata"]["name"], out.stdout)

    def test_missing_row_fails(self):
        apps = copy.deepcopy(golden("kind-core"))
        info = apps["items"][0]["spec"]["info"]
        name = info.pop(1)["name"]  # Troubleshooting
        self.assertEqual([p.split(":")[0] for _, p in app_info.problems(apps)], [name])
        self.assertEqual(run(apps).returncode, 1)

    def test_no_keelson_applications_fails(self):
        self.assertEqual(run({"items": [{"metadata": {"name": "other"}, "spec": {}}]}).returncode, 1)


if __name__ == "__main__":
    unittest.main()
