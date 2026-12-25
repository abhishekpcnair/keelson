"""Unit tests for the tool-pin and chart checks in hack/upstream_watch.py. Run: python3 -m unittest hack/test_upstream_watch.py"""
import contextlib
import io
import json
import os
import pathlib
import re
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import upstream_watch  # noqa: E402

TAGS = {
    "https://github.com/argoproj/argo-cd": {"v3.6.2", "v3.7.0", "v3.8.0-rc1", "stable"},
    "https://github.com/fluxcd/flux2": {"v2.10.2", "v2.10.3", "v2.11.0-rc.1"},
    "https://github.com/kubernetes-sigs/metrics-server": {"v0.9.1", "metrics-server-helm-chart-3.14.0"},
}


class CheckPins(unittest.TestCase):
    def run_check(self, text):
        with tempfile.TemporaryDirectory() as d:
            f = pathlib.Path(d) / "kind-up.sh"
            f.write_text(text)
            out = io.StringIO()
            with mock.patch.object(upstream_watch, "remote_tags", side_effect=lambda r: TAGS[r]), \
                    contextlib.redirect_stdout(out):
                rows, newer = upstream_watch.check_pins(f)
        return {r[0]: r for r in rows}, newer, out.getvalue()

    def test_newer_release_ignores_rc(self):
        rows, newer, _ = self.run_check('ARGOCD_VERSION="v3.6.2"\nMETRICS_SERVER_VERSION="v0.9.1"\n')
        self.assertEqual(rows["ARGOCD_VERSION"][2], "v3.7.0")
        self.assertTrue(rows["ARGOCD_VERSION"][3])
        self.assertTrue(newer)

    def test_flux_pin(self):
        # #384: kind-up.sh pins Flux, and the watch reads that pin from the real file.
        rows, newer, _ = self.run_check('FLUX_VERSION="v2.10.2"\n')
        self.assertEqual(rows["FLUX_VERSION"][1:], ("v2.10.2", "v2.10.3", True))
        self.assertTrue(newer)
        text = (pathlib.Path(__file__).resolve().parent / "kind-up.sh").read_text()
        self.assertIn("FLUX_VERSION", self.run_check(text)[0])

    def test_pin_is_latest(self):
        rows, newer, _ = self.run_check('METRICS_SERVER_VERSION="v0.9.1"\nARGOCD_VERSION="v3.7.0"\n')
        self.assertEqual(rows["METRICS_SERVER_VERSION"][2], "v0.9.1")
        self.assertFalse(newer)

    def test_pin_not_in_file(self):
        rows, newer, out = self.run_check('ARGOCD_VERSION="v3.7.0"\n')
        self.assertNotIn("METRICS_SERVER_VERSION", rows)
        self.assertIn("NOTE pin METRICS_SERVER_VERSION not found", out)
        self.assertFalse(newer)


    def test_short_pin_fails_clearly(self):
        with self.assertRaises(SystemExit) as cm:
            self.run_check('ARGOCD_VERSION="v3.6"\n')
        self.assertIn("expected vX.Y.Z", str(cm.exception.code))


class PinsOutput(unittest.TestCase):
    def test_github_output_and_table(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            pins = root / "kind-up.sh"
            pins.write_text('ARGOCD_VERSION="v3.6.2"\nMETRICS_SERVER_VERSION="v0.9.1"\n')
            gh_out = root / "gh_output"
            args = mock.Mock(tool_pins=str(pins), github_output=True)
            with mock.patch.object(upstream_watch, "remote_tags", side_effect=lambda r: TAGS[r]), \
                    mock.patch.dict("os.environ", {"GITHUB_OUTPUT": str(gh_out)}), \
                    contextlib.redirect_stdout(io.StringIO()):
                cwd = pathlib.Path.cwd()
                import os
                os.chdir(root)
                try:
                    upstream_watch.pins_main(args)
                finally:
                    os.chdir(cwd)
            self.assertEqual(gh_out.read_text().strip(), "pins_newer=true")
            table = (root / "pins.md").read_text()
            self.assertIn("| `ARGOCD_VERSION` | `v3.6.2` | `v3.7.0` (newer) |", table)
            self.assertIn("| `METRICS_SERVER_VERSION` | `v0.9.1` | `v0.9.1` |", table)


DIGEST = "sha256:" + "1" * 64
OCI_TAGS = ["0.1.0", "3.17.2", "3.18.0", "3.19.0-rc.1", "3.19.0+1", "artifacthub.io"]


def fake_http(tags, index=None, pages=None):
    """Mock registry: anonymous token, tags/list, manifest HEAD, and an https index.yaml."""
    calls = []

    def get(url, headers=None, method="GET"):
        calls.append((method, url, dict(headers or {})))
        if url.endswith("/index.yaml"):
            return index.encode(), {}
        if "/token?scope=" in url:
            return b'{"token": "anon"}', {}
        if url.endswith("/tags/list?n=1000"):
            if pages:  # first page here, the rest behind a Link header (registry pagination)
                return (json.dumps({"tags": tags}).encode(),
                        {"Link": '</v2/mlflow/charts/mlflow/tags/list?last=x&n=1000>; rel="next"'})
            return json.dumps({"name": "mlflow/charts/mlflow", "tags": tags}).encode(), {}
        if url.endswith("/tags/list?last=x&n=1000"):
            return json.dumps({"tags": pages}).encode(), {}
        if "/manifests/" in url:
            return b"", {"Docker-Content-Digest": DIGEST}
        raise AssertionError(url)
    return get, calls


class CheckCharts(unittest.TestCase):
    def run_check(self, version, tags=OCI_TAGS, repo="ghcr.io/mlflow/charts", index=None, extra="", pages=None):
        get, calls = fake_http(tags, index, pages)
        with tempfile.TemporaryDirectory() as d:
            mods = pathlib.Path(d)
            (mods / "mlflow.yaml").write_text(
                f"name: mlflow\nsource: {{type: helm, helm: {{repo: {repo}, chart: mlflow, version: {version}}}}}\n")
            (mods / "dashboard.yaml").write_text("name: dashboard\nsource: {type: kustomize, path: x}\n" + extra)
            with mock.patch.object(upstream_watch, "http_get", side_effect=get), \
                    contextlib.redirect_stdout(io.StringIO()):
                rows, newer = upstream_watch.check_charts(mods)
        return rows, newer, calls

    def test_newer_ignores_rc_build_and_other_tags(self):
        rows, newer, calls = self.run_check("3.17.2")
        self.assertEqual(rows, [("mlflow", "ghcr.io/mlflow/charts/mlflow", "3.17.2", "3.18.0", True, DIGEST)])
        self.assertTrue(newer)
        urls = [c[1] for c in calls]
        self.assertIn("https://ghcr.io/token?scope=repository:mlflow/charts/mlflow:pull", urls)
        self.assertIn("https://ghcr.io/v2/mlflow/charts/mlflow/tags/list?n=1000", urls)
        self.assertIn(("HEAD", "https://ghcr.io/v2/mlflow/charts/mlflow/manifests/3.18.0"), [c[:2] for c in calls])

    def test_follows_tag_pagination(self):
        rows, _, calls = self.run_check("3.17.2", tags=["3.17.2"], pages=["3.18.0"])
        self.assertEqual(rows[0][3], "3.18.0")
        self.assertIn("https://ghcr.io/v2/mlflow/charts/mlflow/tags/list?last=x&n=1000", [c[1] for c in calls])

    def test_same_version_is_not_newer(self):
        rows, newer, calls = self.run_check("3.18.0")
        self.assertEqual(rows[0][3:], ("3.18.0", False, None))
        self.assertFalse(newer)
        self.assertFalse(any("/manifests/" in c[1] for c in calls))

    def test_numeric_not_string_order(self):
        rows, _, _ = self.run_check("0.1.0", tags=["0.1.0", "3.18.0", "10.0.0-rc.1"])
        self.assertEqual(rows[0][3], "3.18.0")

    def test_https_repo_reads_index(self):
        index = "entries:\n  mlflow:\n    - {version: 3.18.0}\n    - {version: 3.17.0}\n    - {version: 4.0.0-rc.1}\n"
        rows, newer, calls = self.run_check("3.17.0", repo="https://charts.example.com", index=index)
        self.assertEqual(rows[0][3:], ("3.18.0", True, None))
        self.assertEqual(calls[0][1], "https://charts.example.com/index.yaml")

    def test_non_exact_current_fails_clearly(self):
        with self.assertRaises(SystemExit) as cm:
            self.run_check("3.18")
        self.assertIn("expected X.Y.Z", str(cm.exception.code))


class ChartsOutput(unittest.TestCase):
    def test_github_output_and_table(self):
        get, _ = fake_http(OCI_TAGS)
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            (root / "m").mkdir()
            (root / "m" / "mlflow.yaml").write_text(
                "name: mlflow\nsource: {type: helm, helm: {repo: ghcr.io/mlflow/charts, chart: mlflow, version: 3.17.2}}\n")
            gh_out = root / "gh_output"
            args = mock.Mock(charts=str(root / "m"), github_output=True)
            out = io.StringIO()
            cwd = pathlib.Path.cwd()
            os.chdir(root)
            try:
                with mock.patch.object(upstream_watch, "http_get", side_effect=get), \
                        mock.patch.dict("os.environ", {"GITHUB_OUTPUT": str(gh_out)}), \
                        contextlib.redirect_stdout(out):
                    upstream_watch.charts_main(args)
            finally:
                os.chdir(cwd)
            self.assertIn(f"chart mlflow current=3.17.2 latest=3.18.0 newer=true digest={DIGEST}", out.getvalue())
            self.assertEqual(gh_out.read_text().strip(), "charts_newer=true")
            self.assertIn(f"| `mlflow` | `ghcr.io/mlflow/charts/mlflow` | `3.17.2` | `3.18.0` (newer) | `{DIGEST}` |",
                          (root / "charts.md").read_text())


class BumpText(unittest.TestCase):
    def test_pins_issue_names_every_sha256_pin(self):
        """#409: the issue tells the reader which checksums to bump with a version."""
        root = pathlib.Path(__file__).resolve().parent.parent
        pins = re.findall(r"^([A-Z_]+_SHA256)=", (root / "hack/kind-up.sh").read_text(), re.M)
        self.assertIn("FLUX_INSTALL_SHA256", pins)
        text = (root / ".github/workflows/upstream-watch.yaml").read_text()
        self.assertEqual([p for p in pins if p not in text], [])


class CheckRepo(unittest.TestCase):
    """upstream.manifestsRepo must be one of check_rules.UPSTREAM_REPOS (#201)."""

    def test_both_upstream_names_pass(self):
        for repo in ("https://github.com/kubeflow/manifests", "https://github.com/kubeflow/community-distribution",
                     "https://github.com/kubeflow/community-distribution/"):
            with self.subTest(repo):
                upstream_watch.check_repo(repo)

    def test_other_repo_exits_before_ls_remote(self):
        with tempfile.TemporaryDirectory() as d:
            values = pathlib.Path(d) / "values.yaml"
            values.write_text("upstream:\n  manifestsRepo: https://github.com/example/manifests\n"
                              "  manifestsRef: '26.10.0'\n")
            with mock.patch.object(sys, "argv", ["upstream_watch.py", "--values", str(values)]), \
                    mock.patch.object(upstream_watch, "latest_tag") as latest, \
                    self.assertRaises(SystemExit) as cm:
                upstream_watch.main()
        latest.assert_not_called()
        self.assertIn("https://github.com/example/manifests", str(cm.exception.code))
        self.assertIn("not an upstream repo", str(cm.exception.code))


if __name__ == "__main__":
    unittest.main()
