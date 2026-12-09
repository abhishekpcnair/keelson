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
            with self.subTest(scenario=scenario):
                apps = golden(scenario)
                self.assertGreater(len(apps["items"]), 0)
                self.assertEqual(app_info.problems(apps), [])
                self.assertEqual(run(apps).returncode, 0)

    def test_entry_removed_fails(self):
        apps = copy.deepcopy(golden("kind-core"))
        app = apps["items"][0]
        app["spec"]["info"] = [i for i in app["spec"]["info"] if i["name"] != "Stability"]
        out = run(apps)
        self.assertEqual(out.returncode, 1)
        self.assertIn(app["metadata"]["name"], out.stdout)
        self.assertIn("Stability", out.stdout)

    def test_wrong_link_or_stability_fails(self):
        apps = copy.deepcopy(golden("kind-core"))
        for i in apps["items"][0]["spec"]["info"]:
            i["value"] = {"Docs": "https://example.com/docs", "Stability": "beta",
                          "Troubleshooting": "https://github.com/abhishekpcnair/keelson/blob/main/x.md"}[i["name"]]
        self.assertEqual(len(app_info.problems(apps)), 3)

    def test_extra_entry_passes_and_duplicate_fails(self):
        apps = copy.deepcopy(golden("kind-core"))
        apps["items"][0]["spec"]["info"].append({"name": "Owner", "value": "platform-team"})  # from an override
        apps["items"].append({"metadata": {"name": "other", "labels": {}}, "spec": {}})  # not Keelson's
        self.assertEqual(app_info.problems(apps), [])
        apps["items"][0]["spec"]["info"].append({"name": "Docs", "value": "https://example.com"})
        self.assertEqual(len(app_info.problems(apps)), 1)

    def test_no_keelson_applications_fails(self):
        self.assertEqual(len(app_info.problems({"items": []})), 1)
        self.assertEqual(run({"items": []}).returncode, 1)


if __name__ == "__main__":
    unittest.main()
