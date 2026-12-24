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


def rs(name, revision, created="2026-12-24T10:00:00Z"):
    return {"metadata": {"name": name, "creationTimestamp": created,
                         "annotations": {"deployment.kubernetes.io/revision": str(revision)}}}


def pod(name, owner, ready=True, deleting=False, uid=None):
    md = {"name": name, "uid": uid or f"uid-{name}", "ownerReferences": [{"kind": "ReplicaSet", "name": owner}]}
    if deleting:
        md["deletionTimestamp"] = "2026-12-24T10:05:00Z"
    return {"metadata": md, "status": {"conditions": [{"type": "Ready", "status": "True" if ready else "False"}]}}


class FakeMlflow:
    """Answers mlflow_upgrade's kubectl calls like one MLflow server per namespace."""

    def __init__(self, version="3.18.1"):
        self.version, self.runs, self.artifacts, self.exps = version, {}, {}, {}
        self.calls, self.down = [], 0   # down: answer the next N HTTP calls with a failed exec
        self.revision = None            # .status.sync.revision of mlflow-<ns>; None: same as version
        self.generation = 1             # the ReplicaSet revision; a bump starts a new pod name
        self.artifact_status = None     # forced status for one artifact GET

    def pod_name(self):
        return f"mlflow-rs{self.generation}-abc"

    def __call__(self, *args, timeout=120):
        self.calls.append(args)
        ns = args[1]
        if args[2] == "rollout":
            return 0, "deployment \"mlflow\" successfully rolled out\n", ""
        if args[2] == "get":
            what = args[3]
            if what == "replicasets":
                items = [rs(f"mlflow-rs{g}", g) for g in range(1, self.generation + 1)]
            elif what == "pods":
                items = [pod(self.pod_name(), f"mlflow-rs{self.generation}")]
            elif what.startswith("applications"):
                return 0, (self.revision or self.version), ""
            else:
                return 1, "", f"unknown get {what}"
            return 0, json.dumps({"items": items}), ""
        target = args[3]
        if target != f"pod/{self.pod_name()}":
            return 1, "", f"Error from server (NotFound): {target}"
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
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if path.startswith("api/2.0/mlflow-artifacts/artifacts/"):
            key = (ns, path)
            if method == "PUT":
                self.artifacts[key] = body
                return 200, b"{}"
            if self.artifact_status:
                status, self.artifact_status = self.artifact_status, None
                return status, b"upstream connect error"
            return (200, self.artifacts[key]) if key in self.artifacts else (404, b"{}")
        endpoint, req = path[len("api/2.0/mlflow/"):], json.loads(body or b"{}")
        if endpoint == "experiments/create":
            exp = str(len(self.exps) + 1)
            self.exps[exp] = {"experiment_id": exp, "name": req["name"], "lifecycle_stage": "active"}
            return 200, json.dumps({"experiment_id": exp}).encode()
        if endpoint == "experiments/get":
            e = self.exps.get(q["experiment_id"])
            return (200, json.dumps({"experiment": e}).encode()) if e else (404, b"{}")
        if endpoint == "runs/create":
            rid = f"run{len(self.runs) + 1}"
            self.runs[(ns, rid)] = {"info": {"run_id": rid, "experiment_id": req["experiment_id"], "status": "RUNNING",
                                             "lifecycle_stage": "active"},
                                    "data": {"params": [], "metrics": []}}
            return 200, json.dumps({"run": self.runs[(ns, rid)]}).encode()
        if endpoint == "runs/get":
            run = self.runs.get((ns, q["run_id"]))
            return (200, json.dumps({"run": run}).encode()) if run else (404, b'{"error_code":"RESOURCE_DOES_NOT_EXIST"}')
        if endpoint == "artifacts/list":
            run = self.runs[(ns, q["run_id"])]["info"]
            prefix = f"api/2.0/mlflow-artifacts/artifacts/{run['experiment_id']}/{run['run_id']}/artifacts/"
            files = [{"path": p[len(prefix):], "is_dir": False, "file_size": len(b)}
                     for (n, p), b in self.artifacts.items() if n == ns and p.startswith(prefix)]
            return 200, json.dumps({"files": files} if files else {}).encode()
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
        self.clock = [0.0]
        saved = (mu.kubectl, mu._sleep, mu._now)

        def restore():
            mu.kubectl, mu._sleep, mu._now = saved
        self.addCleanup(restore)
        mu.kubectl = self.fake
        mu._sleep = lambda s: self.clock.__setitem__(0, self.clock[0] + s)
        mu._now = lambda: self.clock[0]
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name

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

    def upgrade(self, version="3.19.0"):
        """The new chart: a new ReplicaSet and pod, and the new server version."""
        self.fake.version = version
        self.fake.generation += 1


class Seed(Base):
    def test_seed_entries(self):
        seed_file = self.seed("team-a", "team-b")
        with open(seed_file) as f:
            entries = json.load(f)["mlflow"]
        self.assertEqual([e["namespace"] for e in entries], ["team-a", "team-b"])
        e = entries[0]
        self.assertEqual((e["status"], e["params"], e["metrics"], e["artifact"], e["artifact_size"], e["version_before"]),
                         ("FINISHED", {"keelson.seed": "373"}, {"keelson_seed_metric": 0.373},
                          "keelson-seed.txt", len("seeded on the old release, run run1\n"), "3.18.1"))
        self.assertEqual((e["pod_before"], e["pod_uid_before"]), ("mlflow-rs1-abc", "uid-mlflow-rs1-abc"))
        # Every call goes into the picked pod of the server.
        execs = [c for c in self.fake.calls if c[2] == "exec"]
        self.assertTrue(all(c[3:7] == ("pod/mlflow-rs1-abc", "-c", "mlflow", "--") for c in execs))
        self.assertIn("http://localhost:5000/mlflow/team-a/api/2.0/mlflow/runs/create", [c[-3] for c in execs])

    def test_seed_fails_on_an_api_error(self):
        self.fake.http = lambda ns, method, url, body: (403, b"RBAC: access denied")
        rc, out = self.main("seed", os.path.join(self.dir, "m.json"), "team-a")
        self.assertEqual(rc, 1)
        self.assertIn("FAIL team-a: POST experiments/create: 403", out)


class Read(Base):
    def test_read_back_after_an_upgrade(self):
        seed_file = self.seed("team-a")
        self.upgrade()
        rc, out = self.main("read", seed_file, "--expect", "3.19.0")
        self.assertEqual(rc, 0, out)
        self.assertIn("mlflow version: team-a: 3.18.1 before, 3.19.0 after, expected 3.19.0 (upgraded)", out)
        self.assertIn("mlflow pod: team-a: mlflow-rs1-abc (uid-mlflow-rs1-abc) before, "
                      "mlflow-rs2-abc (uid-mlflow-rs2-abc) after", out)
        self.assertIn("ok   mlflow read-back: team-a: run run1", out)
        reads = [c for c in self.fake.calls if c[2] == "exec" and "runs/get" in c[-3]]
        self.assertEqual(reads[-1][3], "pod/mlflow-rs2-abc")

    def test_same_version_passes_when_the_pin_did_not_move(self):
        # #373 step 4: most releases do not move MLflow.
        seed_file = self.seed("team-a")
        rc, out = self.main("read", seed_file, "--expect", "3.18.1")
        self.assertEqual(rc, 0, out)
        self.assertIn("3.18.1 before, 3.18.1 after, expected 3.18.1 (pin unchanged)", out)

    def test_stale_server_fails(self):
        # B1: after #372 the pin is 3.19.0; a pod still on 3.18.1 must not pass.
        rc, out = self.main("read", self.seed("team-a"), "--expect", "3.19.0")
        self.assertEqual(rc, 1)
        self.assertIn("FAIL mlflow read-back: team-a: the server runs MLflow 3.18.1, expected 3.19.0", out)

    def test_unknown_version_fails(self):
        seed_file = self.seed("team-a")
        self.upgrade()
        self.fake.version = ""   # `import mlflow` printed nothing
        rc, out = self.main("read", seed_file, "--expect", "3.19.0")
        self.assertEqual(rc, 1)
        self.assertIn("the server runs MLflow unknown", out)

    def test_unknown_version_before_fails(self):
        self.fake.version = ""
        seed_file = self.seed("team-a")
        self.upgrade()
        rc, out = self.main("read", seed_file, "--expect", "3.19.0")
        self.assertEqual(rc, 1)
        self.assertIn("the MLflow version before the upgrade is unknown", out)

    def test_application_on_another_revision_fails(self):
        seed_file = self.seed("team-a")
        self.upgrade()
        self.fake.revision = "3.18.1"
        rc, out = self.main("read", seed_file, "--expect", "3.19.0")
        self.assertEqual(rc, 1)
        self.assertIn("Application mlflow-team-a is synced to 3.18.1, expected 3.19.0", out)

    def test_retries_while_the_server_starts(self):
        seed_file = self.seed("team-a")
        self.upgrade()
        self.fake.down = 3
        self.fake.artifact_status = 503   # S3: neither 200 nor 404 is retried, not "missing"
        rc, out = self.main("read", seed_file, "--expect", "3.19.0")
        self.assertEqual(rc, 0, out)

    def test_lost_run_fails(self):
        seed_file = self.seed("team-a", "team-b")
        self.upgrade()
        self.fake.runs.pop(("team-b", "run2"))
        rc, out = self.main("read", seed_file, "--expect", "3.19.0")
        self.assertEqual(rc, 1)
        self.assertIn("ok   mlflow read-back: team-a", out)
        self.assertIn("FAIL mlflow read-back: team-b: run run2 not readable after 300s: team-b: GET runs/get", out)

    def test_changed_data_fails(self):
        seed_file = self.seed("team-a")
        self.upgrade()
        run = self.fake.runs[("team-a", "run1")]
        run["data"]["metrics"][0]["value"] = 0.5
        run["info"]["lifecycle_stage"] = "deleted"
        self.fake.artifacts.clear()
        rc, out = self.main("read", seed_file, "--expect", "3.19.0")
        self.assertEqual(rc, 1)
        self.assertIn("lifecycle_stage is 'deleted', seeded 'active'", out)
        self.assertIn("metric keelson_seed_metric is 0.5, seeded 0.373", out)
        self.assertIn("artifact keelson-seed.txt is not in the run's artifact list", out)
        self.assertIn("artifact keelson-seed.txt is missing", out)

    def test_no_runs_in_seed(self):
        # S1: compare runs `read` for MODULES=mlflow whatever seed.json holds; read fails without runs.
        path = os.path.join(self.dir, "seed.json")
        with open(path, "w") as f:
            json.dump({"require": []}, f)
        rc, out = self.main("read", path, "--expect", "3.19.0")
        self.assertEqual(rc, 1)
        self.assertIn("has no MLflow runs", out)


class Pure(unittest.TestCase):
    entry = {"run_id": "r", "experiment_id": "1", "experiment_name": "e", "status": "FINISHED",
             "params": {"p": "v"}, "metrics": {"m": 1.0}, "artifact": "a.txt", "artifact_size": 1,
             "artifact_sha256": mu.hashlib.sha256(b"x").hexdigest()}
    exp = {"experiment_id": "1", "name": "e", "lifecycle_stage": "active"}
    listing = {"files": [{"path": "a.txt", "is_dir": False, "file_size": 1}]}

    def run_json(self):
        return {"info": {"run_id": "r", "experiment_id": "1", "status": "FINISHED", "lifecycle_stage": "active"},
                "data": {"params": [{"key": "p", "value": "v"}], "metrics": [{"key": "m", "value": 1.0}]}}

    def test_run_problems(self):
        self.assertEqual(mu.run_problems(self.entry, self.run_json(), self.exp, self.listing, b"x"), [])
        run = self.run_json()
        run["info"]["status"] = "RUNNING"
        run["data"]["params"] = []
        self.assertEqual(mu.run_problems(self.entry, run, {**self.exp, "lifecycle_stage": "deleted"},
                                         {"files": [{"path": "a.txt", "file_size": 7}]}, b"y"),
                         ["status is 'RUNNING', seeded 'FINISHED'", "experiment 1 is 'deleted', not active",
                          "param p is None, seeded 'v'",
                          "artifact a.txt is in the run's artifact list with 7 bytes, seeded 1",
                          "artifact a.txt has other bytes (1 bytes)"])

    def test_pick_pod(self):
        rss = {"items": [rs("mlflow-old", 1), rs("mlflow-new", 2)]}
        pods = {"items": [pod("p-old", "mlflow-old"), pod("p-gone", "mlflow-new", deleting=True),
                          pod("p-starting", "mlflow-new", ready=False), pod("p-new", "mlflow-new")]}
        self.assertEqual(mu.pick_pod(pods, rss), ("p-new", "uid-p-new"))
        with self.assertRaisesRegex(mu.Problem, "no Ready pod of ReplicaSet mlflow-new"):
            mu.pick_pod({"items": [pod("p-old", "mlflow-old")]}, rss)
        with self.assertRaisesRegex(mu.Problem, "no ReplicaSet"):
            mu.pick_pod(pods, {"items": []})

    def test_parse_http(self):
        self.assertEqual(mu.parse_http("200\n" + base64.b64encode(b"hi").decode() + "\n"), (200, b"hi"))
        self.assertEqual(mu.parse_http("404\n\n"), (404, b""))
        with self.assertRaises(mu.Problem):
            mu.parse_http("Traceback (most recent call last):\n")

    def test_usage(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(mu.main(["read", "seed.json"]), 2)   # --expect is required
            self.assertEqual(mu.main(["seed", "out"]), 2)


if __name__ == "__main__":
    unittest.main()
