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
OWNER = "user@example.com"  # every fixture runs with --owner OWNER

_loader = importlib.machinery.SourceFileLoader("deploykf_convert", str(SCRIPT))
_spec = importlib.util.spec_from_loader("deploykf_convert", _loader)
dc = importlib.util.module_from_spec(_spec)
_loader.exec_module(dc)


def run(args, validator=None):
    """Run main() in process. Return (exit code, stdout, report lines)."""
    if any(a.startswith(str(CASES)) for a in args):
        args = args + ["--owner", OWNER]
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
        self.assertGreaterEqual(len(cases), 7)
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

    def test_profiles_block_matches_e2e_scenario(self):
        _, out, _ = run(["-f", str(CASES / "kind-profiles" / "input.yaml")], validator=ok)
        want = yaml.safe_load((ROOT / "tests" / "golden" / "profiles" / "values.yaml").read_text())
        self.assertEqual(yaml.safe_load(out)["profiles"], want["profiles"])

    def test_full_reads_every_deploykf_core_key(self):
        _, _, rep = run(["-f", str(CASES / "full" / "input.yaml")], validator=ok)
        self.assertFalse([l for l in rep if "not read: deploykf_core" in l or "yet (#171)" in l])

    def test_upstream_secret_names_get_dex_connector_prefix(self):
        _, out, rep = run(["-f", str(CASES / "connectors" / "input.yaml")], validator=ok)
        refs = {c["id"]: c["secretRef"]["name"] for c in yaml.safe_load(out)["auth"]["dex"]["connectors"]}
        self.assertEqual(refs["oidc-client"], "dex-connector-oidc-client")
        self.assertEqual(refs["passwords"], "dex-connector-passwords")
        self.assertEqual(refs["entra"], "dex-entra")
        self.assertTrue(any("dex-oidc-client is upstream's own Secret" in l for l in rep))


def leaves(node):
    if isinstance(node, dict):
        for v in node.values():
            yield from leaves(v)
    elif isinstance(node, list):
        for v in node:
            yield from leaves(v)
    elif node is not None:
        yield str(node)


# Connector config keys whose values the converter may write, per type. Each value is checked
# against the output; every other value under config must reach neither output nor report.
WRITTEN = {"oidc": ("issuer", "scopes", "claimMapping"), "github": ("orgs",), "microsoft": ("tenant",)}


class NoLeak(unittest.TestCase):
    def test_no_secret_reaches_output_or_report(self):
        data = yaml.safe_load((CASES / "secrets-inline" / "input.yaml").read_text())
        dex = data["deploykf_core"]["deploykf_auth"]["dex"]
        _, out, rep = run(["-f", str(CASES / "secrets-inline" / "input.yaml")], validator=ok)
        written = yaml.safe_load(out)["auth"]["dex"]["connectors"]
        secrets, client = [], []
        for c in dex["connectors"]:
            cfg = c.get("config", {})
            client += [str(cfg[k]) for k in ("clientID", "clientSecret") if k in cfg]
            secrets += leaves({k: v for k, v in cfg.items() if k not in WRITTEN.get(c["type"], ())})
            secrets += leaves({k: v for k, v in c.items() if k.startswith("configExisting")})
            mine = [w for w in written if w["id"] == c["id"]]
            for k in WRITTEN.get(c["type"], ()):
                if k in cfg and mine:
                    for v in leaves(cfg[k]):
                        if not v.startswith("leak"):
                            self.assertIn(v, out, f"{c['id']}.{k}")
                        else:
                            secrets.append(v)
        self.assertEqual(len(client), 6)
        self.assertTrue(set(client) <= set(secrets))
        for u in dex["staticPasswords"]:
            secrets += leaves(u["password"])
        kt = data["kubeflow_tools"]
        secrets += leaves(kt["pipelines"]["mysql"]["auth"])
        secrets += leaves(kt["pipelines"]["objectStore"]["auth"])
        secrets += leaves(kt["katib"]["mysql"]["auth"])
        self.assertGreaterEqual(len(secrets), 25)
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

    def test_owner_required_only_when_a_profile_converts(self):
        p = self.write("in.yaml", "deploykf_core:\n  deploykf_profiles_generator:\n    profiles:\n      - name: team-a\n")
        code, out, rep = run(["-f", p], validator=ok)
        self.assertEqual((code, out), (1, ""))
        self.assertTrue(rep[-1].startswith("deploykf-convert: --owner is required"))
        bad = self.write("bad.yaml", "deploykf_core:\n  deploykf_profiles_generator:\n    profiles:\n      - name: Team_A\n")
        self.assertEqual(run(["-f", bad], validator=ok)[0], 0)
        self.assertEqual(run(["-f", p, "--owner", "not-an-email"], validator=ok)[0], 1)

    def test_flux_namespace_is_a_system_namespace(self):  # #385: the chart rejects it under engine flux
        p = self.write("in.yaml", "deploykf_core:\n  deploykf_profiles_generator:\n    profiles:\n      - name: flux-system\n      - name: t\n")
        _, out, rep = run(["-f", p, "--owner", OWNER], validator=ok)
        self.assertEqual([x["name"] for x in yaml.safe_load(out)["profiles"]], ["t"])
        self.assertTrue(any("profiles[0].name: flux-system is a system namespace" in l for l in rep), rep)

    def test_members_merge_case_insensitive(self):
        p = self.write("in.yaml", "deploykf_core:\n  deploykf_profiles_generator:\n"
                       "    users: [{id: a, email: A@example.com}, {id: b, email: a@EXAMPLE.com}, {id: o, email: Boss@example.com}]\n"
                       "    profiles:\n      - name: t\n        members:\n"
                       "          - {user: a, access: {role: view}}\n          - {user: b, access: {role: edit}}\n"
                       "          - {user: o, access: {role: edit}}\n")
        _, out, rep = run(["-f", p, "--owner", "boss@example.com"], validator=ok)
        self.assertEqual(yaml.safe_load(out)["profiles"], [{"name": "t", "owner": "boss@example.com", "contributors": ["A@example.com"]}])
        self.assertEqual(len([l for l in rep if "is listed more than once" in l]), 2)

    def test_non_scalar_connector_type(self):
        p = self.write("in.yaml", "deploykf_core:\n  deploykf_auth:\n    dex:\n      connectors:\n"
                       "        - {type: {a: 1}, id: x, config: {}}\n        - {type: [oidc], id: y, config: {}}\n")
        code, out, rep = run(["-f", p], validator=ok)
        self.assertEqual(code, 0)
        self.assertNotIn("auth", yaml.safe_load(out) or {})
        self.assertEqual(len([l for l in rep if l.endswith("].type: Keelson has oidc, microsoft and github connectors only; "
                                                         "write this one by hand")]), 2)

    def test_dex_defaults_are_written(self):
        p = self.write("in.yaml", "deploykf_core:\n  deploykf_auth:\n    dex:\n      connectors:\n"
                       "        - {type: oidc, id: o, config: {issuer: 'https://idp.example.com', insecureEnableGroups: true}}\n"
                       "        - {type: microsoft, id: m, config: {tenant: corp.example}}\n"
                       "        - {type: github, id: g, config: {orgs: [{name: ml}]}}\n")
        _, out, rep = run(["-f", p], validator=ok)
        c = {x["id"]: x for x in yaml.safe_load(out)["auth"]["dex"]["connectors"]}
        self.assertEqual(c["o"]["scopes"], ["openid", "profile", "email"])
        self.assertIs(c["m"]["emailToLowercase"], False)
        self.assertEqual(c["g"]["teamNameField"], "name")
        self.assertFalse(any("insecureEnableGroups" in l for l in rep))

    def test_lowercase_todo_for_capital_profile_emails(self):
        base = ("deploykf_core:\n  deploykf_auth:\n    dex:\n      connectors:\n"
                "        - {type: microsoft, id: m, config: {tenant: corp.example, emailToLowercase: %s}}\n"
                "  deploykf_profiles_generator:\n    users: [{id: a, email: Ann@example.com}]\n"
                "    profiles: [{name: t, members: [{user: a, access: {role: edit}}]}]\n")
        todo = "a microsoft connector sets emailToLowercase: true"
        for flag, want in (("true", True), ("false", False)):
            _, _, rep = run(["-f", self.write("in.yaml", base % flag), "--owner", OWNER], validator=ok)
            self.assertEqual(any(todo in l for l in rep), want, flag)

    def test_binding_key_matches_chart(self):
        self.assertEqual(dc.binding_key("A.b@Example.com"), dc.binding_key("a-b@example.com"))
        self.assertEqual(dc.binding_key("-a@x.com"), dc.binding_key("a@x.com"))
        self.assertNotEqual(dc.binding_key("ab@x.com"), dc.binding_key("a.b@x.com"))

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
                code, _, rep = run(["-f", str(d / "input.yaml"), "-o", str(o)], validator=ok)
                self.assertEqual(code, 0)
                extra = []
                if "todo: set domain: the output does not render until it is set, because connectors need it" in rep:
                    extra = ["--set", "domain=kubeflow.example.com"]  # the connectors case has no hostname
                r = subprocess.run(["helm", "template", "keelson", str(CHART), "-f", str(o)] + extra,
                                   capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
