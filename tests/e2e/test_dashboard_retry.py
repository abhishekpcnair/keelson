"""Unit tests of dashboard.get_env_info (#139), dashboard.route_to_port_forward (#230) and dashboard.expected_links (#216). Run: python3 -m unittest tests/e2e/test_dashboard_retry.py"""
import contextlib
import importlib.util
import io
import pathlib
import sys
import types
import unittest

import yaml

# dashboard.py imports requests at the top; the `verify` job has only pyyaml, and this test never calls it.
sys.modules.setdefault("requests", types.ModuleType("requests"))

spec = importlib.util.spec_from_file_location("dashboard", pathlib.Path(__file__).with_name("dashboard.py"))
dashboard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dashboard)

DENY = "RBAC: access denied"


class Resp:
    def __init__(self, status, text=""):
        self.status_code, self.text, self.headers = status, text, {}


def run(*responses):
    it = iter(responses)
    sleeps = []
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        r, n = dashboard.get_env_info(lambda: next(it), sleep=sleeps.append)
    run.output = out.getvalue()
    return r, n, sleeps


class GetEnvInfo(unittest.TestCase):
    def test_ok_first_try(self):
        r, n, sleeps = run(Resp(200))
        self.assertEqual((r.status_code, n, sleeps), (200, 1, []))

    def test_403_then_200_retries_and_warns(self):
        r, n, sleeps = run(Resp(403, DENY), Resp(200))
        self.assertEqual((r.status_code, n, sleeps), (200, 2, [5]))
        self.assertIn("WARN env-info needed 2 tries", run.output)
        self.assertIn("::warning title=dashboard env-info needed 2 tries::see #139", run.output)

    def test_first_try_is_silent(self):
        run(Resp(200))
        self.assertEqual(run.output, "")

    def test_403_five_times_fails(self):
        r, n, sleeps = run(*[Resp(403, DENY)] * 5)
        self.assertEqual((r.status_code, n, len(sleeps)), (403, 5, 4))
        self.assertIn("env-info statuses: [403, 403, 403, 403, 403]", run.output)

    def test_401_fails_at_once(self):
        r, n, sleeps = run(Resp(401))
        self.assertEqual((r.status_code, n, sleeps), (401, 1, []))

    def test_403_other_body_fails_at_once(self):
        r, n, sleeps = run(Resp(403, '{"error":"forbidden"}'))
        self.assertEqual((r.status_code, n, sleeps), (403, 1, []))


class RouteToPortForward(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.gai = dashboard.route_to_port_forward(
            "https://kubeflow.test:8080", getaddrinfo=lambda *a, **kw: self.calls.append((a, kw)) or "addr")

    def test_domain_any_port_goes_to_the_port_forward(self):
        self.gai("kubeflow.test", 443, 0, 1)
        self.gai("kubeflow.test", 8080)
        self.assertEqual([c[0] for c in self.calls], [("127.0.0.1", 8080, 0, 1), ("127.0.0.1", 8080)])

    def test_other_hosts_are_untouched(self):
        self.assertEqual(self.gai("pypi.org", 443), "addr")
        self.assertEqual(self.calls, [(("pypi.org", 443), {})])


class ExpectedLinks(unittest.TestCase):
    """#216: check 4 compares with the Application's /data/links patch, else upstream's menu."""
    ROOT = pathlib.Path(__file__).resolve().parents[2]

    def test_patch_or_restated(self):
        restated = (self.ROOT / "charts/keelson/restated/dashboard-links.yaml").read_text()
        apps = [d for d in yaml.safe_load_all((self.ROOT / "tests/golden/dashboard-links/expected.yaml").read_text())
                if d and d.get("kind") == "Application" and d["metadata"]["name"] == "dashboard"]
        links, source = dashboard.expected_links(apps[0]["spec"], restated)
        self.assertEqual((source, [e["text"] for e in links["externalLinks"]]),
                         ("the dashboard Application's patch", ["ArgoCD", "Platform status"]))
        links, source = dashboard.expected_links({"source": {}}, restated)
        self.assertEqual((source, links["externalLinks"]), ("restated/dashboard-links.yaml", []))


if __name__ == "__main__":
    unittest.main()
