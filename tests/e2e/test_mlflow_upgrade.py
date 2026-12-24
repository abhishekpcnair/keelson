"""Offline tests for tests/e2e/lib/mlflow_upgrade.py (#373). Run: python3 -m unittest tests/e2e/test_mlflow_upgrade.py"""
import base64
import contextlib
import importlib.util
import io
import json
import os
import pathlib
import tempfile
import unittest
from urllib.parse import parse_qs, urlparse

_spec = importlib.util.spec_from_file_location(
    "mlflow_upgrade", pathlib.Path(__file__).parent / "lib" / "mlflow_upgrade.py")
mu = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mu)


class FakeMlflow:
    """Answers mlflow_upgrade's kubectl calls like one MLflow server per namespace."""

    def __init__(self, version="3.18.1"):
        self.version, self.runs, self.artifacts, self.exps = version, {}, {}, {}
        self.calls, self.down = [], 0   # down: answer the next N reads with a failed exec

    def __call__(self, *args, timeout=120):
        self.calls.append(args)
        ns = args[1]
        if args[2] == "rollout":
            return 0, "deployment \"mlflow\" successfully rolled out\n", ""
        code = args[args.index("-c", 6) + 1]
        if "__version__" in code:
            return 0, self.version + "\n", ""
        method, url, body, _ = args[-4:]
        if self.down:
            self.down -= 1
            return 1, "", "error: unable to upgrade connection: container not found"
        status, out = self.http(ns, method, url, base64.b64decode(body) if body else b"")
        return 0, f"{status}\n{base64.b64encode(out).decode()}\n", ""

    def http(self, ns, method, url, body):
        u = urlparse(url)
        path = u.path[len(f"/mlflow/{ns}/"):]
        if path.startswith("api/2.0/mlflow-artifacts/artifacts/"):
            key = (ns, path)
            if method == "PUT":
                self.artifacts[key] = body
                return 200, b"{}"
            return (200, self.artifacts[key]) if key in self.artifacts else (404, b"{}")
        endpoint, req = path[len("api/2.0/mlflow/"):], json.loads(body or b"{}")
        if endpoint == "experiments/create":
            exp = str(len(self.exps) + 1)
            self.exps[exp] = req["name"]
            return 200, json.dumps({"experiment_id": exp}).encode()
        if endpoint == "runs/create":
            rid = f"run{len(self.runs) + 1}"
            self.runs[(ns, rid)] = {"info": {"run_id": rid, "experiment_id": req["experiment_id"], "status": "RUNNING"},
                                    "data": {"params": [], "metrics": []}}
            return 200, json.dumps({"run": self.runs[(ns, rid)]}).encode()
        if endpoint.startswith("runs/get"):
            rid = parse_qs(u.query)["run_id"][0]
            run = self.runs.get((ns, rid))
            return (200, json.dumps({"run": run}).encode()) if run else (404, b'{"error_code":"RESOURCE_DOES_NOT_EXIST"}')
        run = self.runs[(ns, req["run_id"])]
        if endpoint == "runs/log-parameter":
            run["data"]["params"].append({"key": req["key"], "value": req["value"]})
        elif endpoint == "runs/log-metric":
            run["data"]["metrics"].append({"key": req["key"], "value": req["value"], "step": 0})
        elif endpoint == "runs/update":
            run["info"]["status"] = req["status"]
        else:
            return 404, b"{}"
        return 200, b"{}"


class Base(unittest.TestCase):
    def setUp(self):
        self.fake = FakeMlflow()
        self._kubectl, mu.kubectl = mu.kubectl, self.fake
        self._sleep, mu.time.sleep = mu.time.sleep, lambda s: None
        self.addCleanup(self.restore)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name

    def restore(self):
        mu.kubectl, mu.time.sleep = self._kubectl, self._sleep

    def main(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            rc = mu.main(list(args))
        return rc, out.getvalue()

    def seed(self, *namespaces):
        part = os.path.join(self.dir, "mlflow.json")
        rc, out = self.main("seed", part, *namespaces)
        self.assertEqual(rc, 0, out)
        seed_file = os.path.join(self.dir, "seed.json")
        with open(part) as f, open(seed_file, "w") as g:
            json.dump({"require": [], "mlflow": json.load(f)}, g)
        return seed_file


class Seed(Base):
    def test_seed_entries(self):
        seed_file = self.seed("team-a", "team-b")
        with open(seed_file) as f:
            entries = json.load(f)["mlflow"]
        self.assertEqual([e["namespace"] for e in entries], ["team-a", "team-b"])
        e = entries[0]
        self.assertEqual((e["status"], e["params"], e["metrics"], e["artifact"], e["version_before"]),
                         ("FINISHED", {"keelson.seed": "373"}, {"keelson_seed_metric": 0.373},
                          "keelson-seed.txt", "3.18.1"))
        # Every call goes into the server's own pod.
        execs = [c for c in self.fake.calls if c[2] == "exec"]
        self.assertTrue(all(c[3:7] == ("deploy/mlflow", "-c", "mlflow", "--") for c in execs))
        self.assertIn("http://localhost:5000/mlflow/team-a/api/2.0/mlflow/runs/create", [c[-3] for c in execs])

    def test_seed_fails_on_an_api_error(self):
        self.fake.http = lambda ns, method, url, body: (403, b"RBAC: access denied")
        rc, out = self.main("seed", os.path.join(self.dir, "m.json"), "team-a")
        self.assertEqual(rc, 1)
        self.assertIn("FAIL team-a: POST experiments/create: 403", out)


class Read(Base):
    def test_read_back_after_an_upgrade(self):
        seed_file = self.seed("team-a")
        self.fake.version = "3.19.0"
        rc, out = self.main("read", seed_file)
        self.assertEqual(rc, 0, out)
        self.assertIn("mlflow version: team-a: 3.18.1 before, 3.19.0 after (upgraded)", out)
        self.assertIn("ok   mlflow read-back: team-a: run run1", out)

    def test_same_version_passes(self):
        # #373 step 4: most releases do not move MLflow.
        rc, out = self.main("read", self.seed("team-a"))
        self.assertEqual(rc, 0, out)
        self.assertIn("3.18.1 before, 3.18.1 after (unchanged)", out)

    def test_retries_while_the_server_starts(self):
        seed_file = self.seed("team-a")
        self.fake.down = 3
        rc, out = self.main("read", seed_file)
        self.assertEqual(rc, 0, out)

    def test_lost_run_fails(self):
        seed_file = self.seed("team-a", "team-b")
        self.fake.runs.pop(("team-b", "run2"))
        mu.READ_TIMEOUT_SECONDS, saved = 0, mu.READ_TIMEOUT_SECONDS
        self.addCleanup(setattr, mu, "READ_TIMEOUT_SECONDS", saved)
        rc, out = self.main("read", seed_file)
        self.assertEqual(rc, 1)
        self.assertIn("ok   mlflow read-back: team-a", out)
        self.assertIn("FAIL mlflow read-back: team-b: run run2 not readable after 0s: team-b: GET runs/get", out)

    def test_changed_data_fails(self):
        seed_file = self.seed("team-a")
        run = self.fake.runs[("team-a", "run1")]
        run["data"]["metrics"][0]["value"] = 0.5
        self.fake.artifacts.clear()
        rc, out = self.main("read", seed_file)
        self.assertEqual(rc, 1)
        self.assertIn("metric keelson_seed_metric is 0.5, seeded 0.373", out)
        self.assertIn("artifact keelson-seed.txt is missing", out)

    def test_no_runs_in_seed(self):
        path = os.path.join(self.dir, "seed.json")
        with open(path, "w") as f:
            json.dump({"require": []}, f)
        rc, out = self.main("read", path)
        self.assertEqual(rc, 1)
        self.assertIn("has no MLflow runs", out)


class Pure(unittest.TestCase):
    entry = {"run_id": "r", "experiment_id": "1", "status": "FINISHED", "params": {"p": "v"}, "metrics": {"m": 1.0},
             "artifact": "a.txt", "artifact_sha256": mu.hashlib.sha256(b"x").hexdigest()}

    def test_run_problems(self):
        run = {"info": {"run_id": "r", "experiment_id": "1", "status": "FINISHED"},
               "data": {"params": [{"key": "p", "value": "v"}], "metrics": [{"key": "m", "value": 1.0}]}}
        self.assertEqual(mu.run_problems(self.entry, run, b"x"), [])
        run["info"]["status"] = "RUNNING"
        run["data"]["params"] = []
        self.assertEqual(mu.run_problems(self.entry, run, b"y"),
                         ["status is 'RUNNING', seeded 'FINISHED'", "param p is None, seeded 'v'",
                          "artifact a.txt has other bytes (1 bytes)"])

    def test_parse_http(self):
        self.assertEqual(mu.parse_http("200\n" + base64.b64encode(b"hi").decode() + "\n"), (200, b"hi"))
        self.assertEqual(mu.parse_http("404\n\n"), (404, b""))
        with self.assertRaises(mu.Problem):
            mu.parse_http("Traceback (most recent call last):\n")

    def test_usage(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(mu.main(["read"]), 2)
            self.assertEqual(mu.main(["seed", "out"]), 2)


if __name__ == "__main__":
    unittest.main()
