"""Unit tests for hack/deploykf-convert. Run: python3 -m unittest hack/test_deploykf_convert.py"""
import builtins
import importlib.machinery
import importlib.util
import io
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import yaml

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
SCRIPT = HERE / "deploykf-convert"
CASES = ROOT / "tests" / "deploykf"
CHART = ROOT / "charts" / "keelson"

_loader = importlib.machinery.SourceFileLoader("deploykf_convert", str(SCRIPT))
_spec = importlib.util.spec_from_loader("deploykf_convert", _loader)
dc = importlib.util.module_from_spec(_spec)
_loader.exec_module(dc)


def run(args, validator=None):
    """Run main() in process. Return (exit code, stdout, report lines)."""
    err, out = io.StringIO(), io.StringIO()
    with mock.patch.object(sys, "stdout", out):
        code = dc.main(args, validator=validator, stderr=err)
    return code, out.getvalue(), err.getvalue().splitlines()


def ok(values):
    return []


def report_items(lines):
    return [l for l in lines if not l.startswith(("validated:", "not validated:", "invalid:"))]


class Fixtures(unittest.TestCase):
    def test_cases(self):
        cases = sorted(d for d in CASES.iterdir() if d.is_dir())
        self.assertGreaterEqual(len(cases), 4)
        for d in cases:
            with self.subTest(case=d.name):
                code, out, rep = run(["-f", str(d / "input.yaml")], validator=ok)
                self.assertEqual(code, 0)
                self.assertEqual(out, (d / "expected.yaml").read_text())
                self.assertEqual(report_items(rep), (d / "expected-report.txt").read_text().splitlines())

    def test_golden_scenario_is_converter_output(self):
        code, out, _ = run(["-f", str(CASES / "full" / "input.yaml")], validator=ok)
        self.assertEqual(code, 0)
        self.assertEqual(out, (ROOT / "tests" / "golden" / "from-deploykf" / "values.yaml").read_text())

    def test_database_block_matches_e2e_scenario(self):
        _, out, _ = run(["-f", str(CASES / "kind-external-mysql" / "input.yaml")], validator=ok)
        want = yaml.safe_load((ROOT / "tests" / "golden" / "pipelines-external-mysql" / "values.yaml").read_text())
        self.assertEqual(yaml.safe_load(out)["database"], want["database"])

    def test_connectors_and_profiles_are_not_yet(self):
        _, _, rep = run(["-f", str(CASES / "full" / "input.yaml")], validator=ok)
        self.assertIn("not converted yet (#171): deploykf_core.deploykf_auth.dex.connectors", rep)
        self.assertIn("not converted yet (#171): deploykf_core.deploykf_profiles_generator", rep)
        self.assertFalse([l for l in rep if "not read: deploykf_core" in l])


def leaves(node):
    if isinstance(node, dict):
        for v in node.values():
            yield from leaves(v)
    elif isinstance(node, list):
        for v in node:
            yield from leaves(v)
    elif node is not None:
        yield str(node)


class NoLeak(unittest.TestCase):
    def test_no_secret_reaches_output_or_report(self):
        data = yaml.safe_load((CASES / "secrets-inline" / "input.yaml").read_text())
        dex = data["deploykf_core"]["deploykf_auth"]["dex"]
        secrets = []
        for c in dex["connectors"]:
            # Every config value for now. #171 writes allowlisted keys (e.g. the oidc issuer): narrow
            # this to config keys off the allowlist then, and keep the "leak" check below.
            secrets += leaves(c["config"])
        for u in dex["staticPasswords"]:
            secrets += leaves(u["password"])
        kt = data["kubeflow_tools"]
        secrets += leaves(kt["pipelines"]["mysql"]["auth"])
        secrets += leaves(kt["pipelines"]["objectStore"]["auth"])
        secrets += leaves(kt["katib"]["mysql"]["auth"])
        self.assertGreaterEqual(len(secrets), 15)
        _, out, rep = run(["-f", str(CASES / "secrets-inline" / "input.yaml")], validator=ok)
        text = out + "\n".join(rep)
        for s in secrets:
            self.assertNotIn(s, text)
        self.assertNotIn("leak", text)

    def test_invalid_values_are_not_printed(self):
        _, out, rep = run(["-f", str(CASES / "unsupported" / "input.yaml")], validator=ok)
        text = out + "\n".join(rep)
        for s in ("bad_host", "70000", "kfp-pipelines", "bad key", "launcher"):
            self.assertNotIn(s, text)


class Cli(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)

    def write(self, name, text):
        p = self.tmp / name
        p.write_text(text)
        return str(p)

    def test_merge_in_order(self):
        a = self.write("a.yaml", "deploykf_core:\n  deploykf_istio_gateway:\n    gateway:\n      hostname: a.example.com\n"
                       "kubeflow_tools:\n  pipelines:\n    mysql: {useExternal: true, host: db-a.example.com}\n")
        b = self.write("b.yaml", "deploykf_core:\n  deploykf_istio_gateway:\n    gateway:\n      hostname: b.example.com\n"
                       "kubeflow_tools:\n  pipelines:\n    mysql: {port: 3307}\n")
        code, out, _ = run(["-f", a, "-f", b], validator=ok)
        self.assertEqual(code, 0)
        v = yaml.safe_load(out)
        self.assertEqual(v["domain"], "b.example.com")
        self.assertEqual(v["database"]["external"]["host"], "db-a.example.com")
        self.assertEqual(v["database"]["external"]["port"], 3307)
        self.assertIn("from: a.yaml, b.yaml", out.splitlines()[0])

    def test_header_is_deterministic(self):
        a = self.write("in.yaml", "deploykf_core:\n  deploykf_istio_gateway:\n    gateway:\n      hostname: x.example.com\n")
        _, out1, _ = run(["-f", a], validator=ok)
        _, out2, _ = run(["-f", a], validator=ok)
        self.assertEqual(out1, out2)
        self.assertNotIn(str(self.tmp), out1)

    def test_output_file(self):
        a = self.write("in.yaml", "deploykf_core:\n  deploykf_istio_gateway:\n    gateway:\n      hostname: x.example.com\n")
        o = self.tmp / "out.yaml"
        code, out, _ = run(["-f", a, "-o", str(o)], validator=ok)
        self.assertEqual((code, out), (0, ""))
        self.assertEqual(yaml.safe_load(o.read_text()), {"domain": "x.example.com"})

    def test_bad_input_exit_1(self):
        for text in ("- a\n- b\n", "a: [\n"):
            with self.subTest(text=text):
                code, out, rep = run(["-f", self.write("bad.yaml", text)], validator=ok)
                self.assertEqual((code, out), (1, ""))
        self.assertEqual(run(["-f", str(self.tmp / "missing.yaml")], validator=ok)[0], 1)

    def test_usage_error_exit_1(self):
        r = subprocess.run([sys.executable, str(SCRIPT)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn("-f", r.stderr)

    def test_safe_load_only(self):
        p = self.write("tag.yaml", "a: !!python/object/apply:os.system ['true']\n")
        self.assertEqual(run(["-f", p], validator=ok)[0], 1)

    def test_newlines_cannot_inject_yaml(self):
        p = self.write("in.yaml", yaml.safe_dump({
            "x\ninjected: true": 1,
            "deploykf_core": {"deploykf_istio_gateway": {"gateway": {"hostname": "x.example.com\n"}}},
            "kubeflow_tools": {"pipelines": {
                "mysql": {"useExternal": True, "host": "db.example.com\n"},
                "objectStore": {"useExternal": True, "host": "s3.example.com"}, "bucket": {"name": "bkt\n"}}},
        }))
        code, out, rep = run(["-f", p], validator=ok)
        self.assertEqual(code, 0)
        self.assertEqual(yaml.safe_load(out), {})
        self.assertTrue(all(l.startswith("# ") for l in out.splitlines()[:-1]))
        self.assertIn("not read: <key with control characters>", rep)
        self.assertFalse([l for l in rep if "bkt" in l or "injected" in l])

    def test_embedded_store_todos_and_empty_lists(self):
        p = self.write("in.yaml", "deploykf_core:\n  deploykf_auth:\n    dex: {connectors: [], staticPasswords: []}\n")
        _, _, rep = run(["-f", p], validator=ok)
        self.assertTrue(any("embedded MySQL" in l for l in rep))
        self.assertTrue(any("embedded MinIO" in l for l in rep))
        self.assertFalse([l for l in rep if "dex" in l])

    def test_int_database_name_and_long_secret(self):
        p = self.write("in.yaml", "kubeflow_tools:\n  pipelines:\n    mysqlDatabases: {cacheDatabase: 5}\n"
                       "    mysql:\n      useExternal: true\n      host: db.example.com\n"
                       f"      auth: {{existingSecret: {'a' * 254}, existingSecretUsernameKey: user}}\n")
        _, out, _ = run(["-f", p], validator=ok)
        ext = yaml.safe_load(out)["database"]["external"]
        self.assertEqual(ext["databases"], {"cache": "5"})
        self.assertEqual(ext["secretRef"], {"name": "kfp-db"})

    def test_unwritable_output_exit_1(self):
        a = self.write("in.yaml", "a: 1\n")
        code, _, rep = run(["-f", a, "-o", str(self.tmp / "no" / "out.yaml")], validator=ok)
        self.assertEqual(code, 1)
        self.assertTrue(rep[-1].startswith("deploykf-convert: cannot write"))

    def test_host_missing_keeps_bundled(self):
        p = self.write("in.yaml", "kubeflow_tools:\n  pipelines:\n    mysql: {useExternal: true}\n")
        _, out, rep = run(["-f", p], validator=ok)
        self.assertNotIn("database", yaml.safe_load(out) or {})
        self.assertTrue(any("mysql.host: missing" in l for l in rep))


class Validation(unittest.TestCase):
    full = str(CASES / "full" / "input.yaml")

    def test_failing_validator_exit_2(self):
        code, out, rep = run(["-f", self.full], validator=lambda v: ["domain: broken"])
        self.assertEqual(code, 2)
        self.assertTrue(out.splitlines()[0].startswith("# INVALID:"))
        self.assertIn("invalid: domain: broken", rep)

    def test_passing_validator(self):
        code, out, rep = run(["-f", self.full], validator=ok)
        self.assertEqual(code, 0)
        self.assertFalse(out.startswith("# INVALID"))
        self.assertIn("validated: values.schema.json", rep)

    def test_no_jsonschema(self):
        real = builtins.__import__

        def fake(name, *a, **k):
            if name == "jsonschema":
                raise ImportError(name)
            return real(name, *a, **k)

        with mock.patch.object(builtins, "__import__", fake):
            self.assertIsNone(dc.jsonschema_validator())
            code, _, rep = run(["-f", self.full], validator="auto")
        self.assertEqual(code, 0)
        self.assertTrue(any(l.startswith("not validated: jsonschema is not installed") for l in rep))

    def test_real_jsonschema(self):
        try:
            import jsonschema  # noqa: F401
        except ImportError:
            self.skipTest("jsonschema is not installed (optional); the helm template test covers the schema")
        check = dc.jsonschema_validator()
        _, out, _ = run(["-f", self.full], validator=ok)
        self.assertEqual(check(yaml.safe_load(out)), [])
        self.assertTrue(check({"database": {"mode": "external", "external": {"secretRef": {"name": "mysql-secret"}}}}))


@unittest.skipIf(shutil.which("helm") is None, "helm is not on PATH")
class HelmRender(unittest.TestCase):
    def test_outputs_render(self):
        for d in sorted(x for x in CASES.iterdir() if x.is_dir()):
            with self.subTest(case=d.name), tempfile.TemporaryDirectory() as t:
                o = pathlib.Path(t) / "out.yaml"
                code, _, _ = run(["-f", str(d / "input.yaml"), "-o", str(o)], validator=ok)
                self.assertEqual(code, 0)
                r = subprocess.run(["helm", "template", "keelson", str(CHART), "-f", str(o)],
                                   capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
