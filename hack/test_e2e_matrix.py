"""Unit tests for hack/e2e_matrix.py (#183). Run: python3 -m unittest hack/test_e2e_matrix.py"""
import contextlib
import io
import json
import os
import re
import sys
import tempfile
import unittest
import unittest.mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import e2e_matrix as m  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RUN_SH = """case "$MODULES" in
  core) SCENARIO=a ;;
  profiles) SCENARIO=b ;;
  lite) SCENARIO=g ;;
  # a comment line
  external-mysql) SCENARIO=c ;;
  tls) SCENARIO=d ;;
  kserve) SCENARIO=e ;;
  mlflow) SCENARIO=f ;;
  all)  fail "no" ;;
  *)    fail "unknown" ;;
esac
to_seconds() {
  case "$v" in
    *h) echo 1 ;;
  esac
}
"""


class RunShModules(unittest.TestCase):
    def test_case_labels(self):
        self.assertEqual(m.run_sh_modules(RUN_SH),
                         {"core", "profiles", "lite", "external-mysql", "tls", "kserve", "mlflow"})

    def test_this_repo_has_the_main_defaults(self):
        with open(os.path.join(ROOT, "tests/e2e/run.sh")) as f:
            mods = m.run_sh_modules(f.read())
        for s in m.DEFAULTS["main"] + m.DEFAULTS["integration/v0.6"]:
            self.assertIn(s.split(":")[0].replace("upgrade", "profiles"), mods)

    def test_this_repo_has_lite(self):
        # #205: MODULES=lite installs the kind-lite golden scenario.
        with open(os.path.join(ROOT, "tests/e2e/run.sh")) as f:
            text = f.read()
        self.assertIn("lite", m.run_sh_modules(text))
        lines = [l for l in text.splitlines() if l.strip().startswith("lite)")]
        self.assertEqual(len(lines), 1)
        self.assertIn("tests/golden/kind-lite/values.yaml", lines[0])


class Defaults(unittest.TestCase):
    def test_lists(self):
        self.assertEqual(m.DEFAULTS["main"], ["profiles:helm", "profiles:root-app", "external-mysql:helm",
                                              "tls:helm", "upgrade:root-app"])
        self.assertEqual(len(m.DEFAULTS["integration/v0.2"]), 4 + 8 + 1)
        self.assertIn("trainer:root-app", m.DEFAULTS["integration/v0.2"])
        self.assertEqual(m.DEFAULTS["integration/v0.3"][:12], m.DEFAULTS["integration/v0.2"][:12])
        self.assertEqual(m.DEFAULTS["integration/v0.3"][12:],
                         ["mlflow:helm", "mlflow:root-app", "hub:helm", "hub:root-app", "upgrade:root-app"])
        self.assertEqual(m.DEFAULTS["integration/v0.4"], m.DEFAULTS["integration/v0.3"])
        # integration/v0.5 keeps every v0.4 scope and adds katib-external-db (#167), the two lite scopes (#205) and hub-external-db (#169).
        v04, v05 = m.DEFAULTS["integration/v0.4"], m.DEFAULTS["integration/v0.5"]
        self.assertEqual(v05[:-1], v04[:-1] + ["katib-external-db:helm", "lite:helm", "lite:root-app", "hub-external-db:helm"])
        self.assertEqual(v05[-1], "upgrade:root-app")
        # integration/v0.5.1 keeps every v0.5 scope and adds the kserve-jwt scopes (#172).
        v051 = m.DEFAULTS["integration/v0.5.1"]
        self.assertEqual(v051[:-1], v05[:-1] + ["kserve-jwt:helm", "kserve-jwt:root-app"])
        self.assertEqual(v051[-1], "upgrade:root-app")
        # integration/v0.6 keeps every v0.5.1 scope and adds the spark scopes (#206) and the two Flux scopes (#395).
        v06 = m.DEFAULTS["integration/v0.6"]
        self.assertEqual(v06[:-1], v051[:-1] + ["spark:helm", "spark:root-app", "profiles:helm@flux", "tls:helm@flux"])
        self.assertEqual(v06[-1], "upgrade:root-app")
        # integration/v0.6.2 adds Knative under Flux (#434). It does not gate a tag or a pull request.
        # It also adds KServe under Flux, without and with the JWT check (#435). Neither gates a tag: they are slow and download models.
        v062_flux = ["knative:helm@flux", "kserve:helm@flux", "kserve-jwt:helm@flux"]
        self.assertEqual(m.DEFAULTS["integration/v0.6.2"], m.DEFAULTS["integration/v0.6.1"] + v062_flux)
        for scope in v062_flux:
            self.assertNotIn(scope, m.PUSH_FLUX + m.PR_FLUX)
        # pss.sh checks the kind-core label (keelson.io/e2e), which this scenario does not set (#169).
        self.assertNotIn("hub-external-db:helm", m.CHECKS)
        for scopes in m.DEFAULTS.values():
            self.assertEqual(scopes.count("upgrade:root-app"), 1)

    def test_by_base(self):
        self.assertEqual(m.default_scopes("integration/v0.2", "feat/x"), m.DEFAULTS["integration/v0.2"])
        self.assertEqual(m.default_scopes("main", "fix/y"), m.DEFAULTS["main"])

    def test_release_pr_uses_head(self):
        self.assertEqual(m.default_scopes("main", "integration/v0.3"), m.DEFAULTS["integration/v0.3"])

    def test_integration_to_integration_uses_base(self):
        # v0.2 fixes brought forward into v0.3 still run every v0.3 scope (mlflow and hub too).
        self.assertEqual(m.default_scopes("integration/v0.3", "integration/v0.2"),
                         m.DEFAULTS["integration/v0.3"])

    def test_head_main_does_not_override(self):
        self.assertEqual(m.default_scopes("integration/v0.2", "main"), m.DEFAULTS["integration/v0.2"])

    def test_unknown_base(self):
        with self.assertRaisesRegex(m.MatrixError, "no default"):
            m.default_scopes("integration/v0.9", "feat/z")


class PullRequestFlux(unittest.TestCase):
    """#394: core:helm@flux on a pull request that changes a Flux template, a module file, an engine
    file of the harness, kind-up or the Flux checks."""
    ASK = ["charts/keelson/templates/_flux.tpl", "charts/keelson/templates/_flux_check.tpl",
           "charts/keelson/templates/flux.yaml", "charts/keelson/templates/flux-sources.yaml",
           "charts/keelson/modules/istio.yaml", "charts/keelson/modules/sub/dir.yaml",
           "tests/e2e/lib/engine.sh", "tests/e2e/lib/engine_flux.sh", "tests/e2e/lib/engine_cli.sh",
           "tests/e2e/lib/flux_order.py", "tests/e2e/flux_checks.sh", "tests/e2e/flux/20-profile-added.sh",
           "hack/kind-up.sh"]
    DO_NOT = ["charts/keelson/templates/applications.yaml", "charts/keelson/templates/_engine.tpl",
              "charts/keelson/templates/sub/_flux.tpl", "charts/keelson/values.yaml", "tests/e2e/run.sh",
              "tests/e2e/lib/wave_order.py", "tests/e2e/lib/sub/engine.sh", "hack/kind-up.sh.bak", "hack/kind-down.sh",
              "docs/charts/keelson/modules/istio.yaml", "tests/golden/flux-core/expected.yaml", "README.md"]

    def test_paths_that_ask(self):
        for f in self.ASK:
            with self.subTest(file=f):
                self.assertEqual(m.pr_scopes("integration/v0.6", "fix/1", release=False, changed=["README.md", f]),
                                 ["core:helm@flux"])

    def test_paths_that_do_not(self):
        self.assertEqual(m.pr_scopes("integration/v0.6", "fix/1", release=False, changed=self.DO_NOT), [])
        self.assertEqual(m.pr_scopes("integration/v0.6", "fix/1", release=False, changed=[]), [])
        self.assertEqual(m.pr_scopes("integration/v0.6", "fix/1", release=False), [])

    def test_with_the_release_list(self):
        # The e2e-release label and a Flux file: the branch's list, then the Flux scope, once.
        got = m.pr_scopes("main", "fix/1", changed=["hack/kind-up.sh"])
        self.assertEqual(got, m.DEFAULTS["main"] + ["core:helm@flux"])
        self.assertEqual(m.DEFAULTS["main"][-1], "upgrade:root-app")   # the list itself is not changed
        self.assertEqual(m.pr_scopes("main", "fix/1", changed=["README.md"]), m.DEFAULTS["main"])
        self.assertEqual(m.pr_scopes("main", "fix/1"), m.default_scopes("main", "fix/1"))

    def test_no_release_list_needs_no_known_base(self):
        # A PR into a branch with no default list still gets the Flux scope.
        self.assertEqual(m.pr_scopes("feat/x", "fix/1", release=False, changed=["hack/kind-up.sh"]), ["core:helm@flux"])
        with self.assertRaises(m.MatrixError):
            m.pr_scopes("feat/x", "fix/1", changed=["hack/kind-up.sh"])

    def test_scopes_build_on_this_repo(self):
        with open(os.path.join(ROOT, "tests/e2e/run.sh")) as f:
            mods = m.run_sh_modules(f.read())
        self.assertEqual([e["engine"] for e in m.build(m.PR_FLUX, mods)["include"]], ["flux"])

    def test_flux_scope_already_in_the_default_list(self):
        # #395: a default list that has the pull-request Flux scope still gives it once, in its own place.
        with unittest.mock.patch.dict(m.DEFAULTS, {"integration/v9": ["core:helm@flux", "tls:helm", "upgrade:root-app"]}):
            got = m.pr_scopes("integration/v9", "fix/1", changed=["hack/kind-up.sh"])
            self.assertEqual(got, ["core:helm@flux", "tls:helm", "upgrade:root-app"])
            self.assertEqual(len(m.build(got, {"core", "tls", "profiles"})["include"]), 3)   # build fails on a scope listed twice
        # The real v0.6 list has the push Flux scopes, not the pull-request one: that one is added once.
        got = m.pr_scopes("integration/v0.6", "fix/1", changed=["hack/kind-up.sh"])
        self.assertEqual(got, m.DEFAULTS["integration/v0.6"] + ["core:helm@flux"])
        self.assertEqual([got.count(s) for s in m.PUSH_FLUX + m.PR_FLUX], [1, 1, 1])


class Build(unittest.TestCase):
    mods = m.run_sh_modules(RUN_SH)

    def test_entries(self):
        got = m.build(["profiles:helm", "profiles:root-app", "tls:helm", "mlflow:root-app",
                       "external-mysql:helm"], self.mods)["include"]
        self.assertEqual(got[0], {"scope": "profiles:helm", "module": "profiles", "install": "helm",
                                  "checks": "tests/e2e/pss.sh tests/e2e/auth_oidc.sh tests/e2e/groups.sh",
                                  "free_disk": False, "timeout": "30m", "upgrade": False,
                                  "fetch_depth": 1, "name": "profiles-helm", "engine": "argocd"})
        self.assertEqual(got[1]["checks"], "tests/e2e/pss.sh")
        self.assertEqual(got[2]["checks"], "tests/e2e/tls_selfsigned.sh")
        self.assertTrue(got[3]["free_disk"])
        self.assertEqual(got[3]["checks"], "")
        self.assertEqual(got[4]["checks"], "")

    def test_engine_suffix(self):
        # #384: "@flux" changes the engine and the names. No suffix is the same as "@argocd".
        # #394: a Flux scope also runs the Flux checks, after the scope's own follow-on checks.
        plain, flux = m.build(["profiles:helm", "profiles:helm@flux"], self.mods)["include"]
        self.assertEqual((flux["module"], flux["install"], flux["engine"]), ("profiles", "helm", "flux"))
        self.assertEqual((flux["scope"], flux["name"]), ("profiles:helm@flux", "profiles-helm-flux"))
        self.assertEqual(flux["checks"], plain["checks"] + " tests/e2e/flux_checks.sh")
        same = {k: v for k, v in flux.items() if k not in ("scope", "name", "engine", "checks")}
        self.assertEqual(same, {k: plain[k] for k in same})
        self.assertEqual(m.build(["profiles:helm@argocd"], self.mods)["include"], [plain])

    def test_every_flux_scope_runs_the_flux_checks(self):
        scopes = [f"{mod}:{i}@flux" for mod in sorted(self.mods) for i in m.INSTALLS]
        for e in m.build(scopes, self.mods)["include"]:
            with self.subTest(scope=e["scope"]):
                self.assertEqual(e["checks"].split()[-1], m.FLUX_CHECKS)
        core = m.build(["core:helm@flux"], self.mods)["include"][0]
        self.assertEqual((core["checks"], core["engine"], core["module"]), ("tests/e2e/flux_checks.sh", "flux", "core"))
        self.assertTrue(os.access(os.path.join(ROOT, m.FLUX_CHECKS), os.X_OK))

    def test_helmrelease_is_for_flux_only(self):
        # #441: the chart goes in through a HelmRelease. Only helm-controller can do that.
        e = m.build(["profiles:helmrelease@flux"], self.mods)["include"][0]
        self.assertEqual(e, {"scope": "profiles:helmrelease@flux", "module": "profiles", "install": "helmrelease",
                             "checks": "tests/e2e/flux_checks.sh", "free_disk": False, "timeout": "30m",
                             "upgrade": False, "fetch_depth": 1, "name": "profiles-helmrelease-flux", "engine": "flux"})
        for scope in ("profiles:helmrelease", "profiles:helmrelease@argocd", "upgrade:helmrelease@flux"):
            with self.subTest(scope=scope):
                with self.assertRaisesRegex(m.MatrixError, "the install helmrelease is for Flux only"):
                    m.build([scope], self.mods)
        # On the v0.6.1 release list, and on v0.6.2, which is built on it: no other default list, and not the push or pull request list.
        self.assertEqual({b for b, scopes in m.DEFAULTS.items() if any(":helmrelease" in s for s in scopes)}, {"integration/v0.6.1", "integration/v0.6.2"})
        self.assertEqual([s for s in m.PUSH_FLUX + m.PR_FLUX if ":helmrelease" in s], [])
        # A real check names the scope, or tests/e2e/flux_checks.sh fails the job.
        with open(os.path.join(ROOT, "tests/e2e/flux/60-helmrelease.sh")) as f:
            self.assertIn("# scopes: profiles:helmrelease@flux\n", f.read())

    def test_argocd_scopes_keep_their_checks(self):
        # No ArgoCD entry changed with #394: none runs the Flux checks.
        scopes = [f"{mod}:{i}" for mod in sorted(self.mods) for i in m.INSTALLS]
        for e in m.build(scopes, self.mods)["include"]:
            with self.subTest(scope=e["scope"]):
                self.assertEqual(e["checks"], " ".join(m.CHECKS.get(e["scope"], [])))
                self.assertEqual(e["engine"], "argocd")

    def test_flux_scopes_by_default(self):
        # #395: only the lists from v0.6 on have Flux scopes: the push scopes, from v0.6.1 the upgrade scopes (#448), and from v0.6.2 Knative (#434) and KServe (#435).
        want = {"integration/v0.6": m.PUSH_FLUX,
                "integration/v0.6.1": m.PUSH_FLUX + ["upgrade:helm@flux", "upgrade-pin:helm@flux", "profiles:helmrelease@flux"]}
        want["integration/v0.6.2"] = want["integration/v0.6.1"] + ["knative:helm@flux", "kserve:helm@flux", "kserve-jwt:helm@flux"]
        for branch, scopes in m.DEFAULTS.items():
            with self.subTest(branch=branch):
                self.assertEqual([s for s in scopes if "@" in s], want.get(branch, []))
        self.assertEqual(m.DEFAULTS["integration/v0.6.1"][:-3], m.DEFAULTS["integration/v0.6"])

    def test_push_scopes_keep_the_follow_on_checks(self):
        # #395: under Flux a scope runs every follow-on check it runs under ArgoCD, then the Flux checks.
        with open(os.path.join(ROOT, "tests/e2e/run.sh")) as f:
            mods = m.run_sh_modules(f.read())
        profiles, tls = m.build(m.PUSH_FLUX, mods)["include"]
        self.assertEqual(profiles["checks"], "tests/e2e/pss.sh tests/e2e/auth_oidc.sh tests/e2e/groups.sh tests/e2e/flux_checks.sh")
        self.assertEqual(tls["checks"], "tests/e2e/tls_selfsigned.sh tests/e2e/flux_checks.sh")

    def test_hub_helm_runs_the_profile_move(self):
        with open(os.path.join(ROOT, "tests/e2e/run.sh")) as f:
            mods = m.run_sh_modules(f.read())
        got = m.build(["hub:helm", "hub:root-app"], mods)["include"]
        self.assertEqual(got[0]["checks"], "tests/e2e/hub-profile-move.sh")
        self.assertTrue(got[0]["free_disk"])
        self.assertEqual(got[1]["checks"], "")   # it upgrades the Helm release

    def test_kserve_domain_check(self):
        got = m.build(["kserve:helm", "kserve:root-app"], self.mods)["include"]
        self.assertEqual(got[0]["checks"], "tests/e2e/kserve_domain.sh")
        self.assertEqual(got[1]["checks"], "")
        # #435: the Flux scope runs the domain check too, then the Flux checks. The JWT scope has no domain check.
        flux = m.build(["kserve:helm@flux", "kserve-jwt:helm@flux"], self.mods | {"kserve-jwt"})["include"]
        self.assertEqual(flux[0]["checks"], "tests/e2e/kserve_domain.sh tests/e2e/flux_checks.sh")
        self.assertEqual(flux[1]["checks"], "tests/e2e/flux_checks.sh")

    def test_lite(self):
        # Entry shape of the lite scopes from fixture modules; the real run.sh is in Main.test_v05_list_builds_with_lite.
        got = m.build(["lite:helm", "lite:root-app"], self.mods)["include"]
        self.assertEqual(got[0], {"scope": "lite:helm", "module": "lite", "install": "helm",
                                  "checks": "tests/e2e/pss.sh", "free_disk": False, "timeout": "30m",
                                  "upgrade": False, "fetch_depth": 1, "name": "lite-helm", "engine": "argocd"})
        self.assertEqual(got[1]["checks"], "tests/e2e/pss.sh")

    def test_upgrade(self):
        got = m.build(["upgrade:root-app", "profiles:root-app"], self.mods, "45m")["include"]
        self.assertEqual(got[0], {"scope": "upgrade:root-app", "module": "profiles", "install": "root-app",
                                  "checks": "", "free_disk": False, "timeout": "45m", "upgrade": True,
                                  "fetch_depth": 0, "name": "upgrade-root-app", "engine": "argocd"})
        self.assertEqual((got[1]["upgrade"], got[1]["fetch_depth"]), (False, 1))
        self.assertNotEqual(got[0]["name"], got[1]["name"])   # distinct diagnostics artifacts

    def test_upgrade_timeout(self):
        with self.assertRaisesRegex(m.MatrixError, "longer than 45m for 'upgrade:helm': it waits twice"):
            m.build(["upgrade:helm"], self.mods, "46m")
        m.build(["profiles:helm"], self.mods, "46m")   # other scopes keep the 100m limit

    def test_upgrade_flux(self):
        # #448: no Flux checks (the scope ends on the old release), 40m for each of three waits, and
        # only upgrade-pin:helm@flux has a from_ref.
        got = m.build(["upgrade:helm@flux", "upgrade-pin:helm@flux"], self.mods, "40m")["include"]
        self.assertEqual([(e["module"], e["upgrade"], e["checks"], e["engine"], e.get("from_ref")) for e in got],
                         [("profiles", True, "", "flux", None), ("profiles", True, "", "flux", "26.10.0-rc1")])
        with self.assertRaisesRegex(m.MatrixError, "longer than 40m for 'upgrade:helm@flux': it waits three times"):
            m.build(["upgrade:helm@flux"], self.mods, "41m")
        for scope in "upgrade-pin:helm", "upgrade-pin:root-app@flux":
            with self.assertRaisesRegex(m.MatrixError, "must be upgrade-pin:helm@flux"):
                m.build([scope], self.mods, "30m")

    def test_upgrade_mlflow(self):
        # #373: the upgrade test on the mlflow module, with the free-disk step of the mlflow rows.
        got = m.build(["upgrade-mlflow:helm", "upgrade-mlflow:root-app", "mlflow:helm"], self.mods, "45m")["include"]
        self.assertEqual(got[0], {"scope": "upgrade-mlflow:helm", "module": "mlflow", "install": "helm",
                                  "checks": "", "free_disk": True, "timeout": "45m", "upgrade": True,
                                  "fetch_depth": 0, "name": "upgrade-mlflow-helm", "engine": "argocd"})
        self.assertEqual((got[1]["module"], got[1]["install"], got[1]["upgrade"], got[1]["free_disk"]),
                         ("mlflow", "root-app", True, True))
        self.assertEqual((got[2]["upgrade"], got[2]["fetch_depth"]), (False, 1))
        self.assertEqual(len({e["name"] for e in got}), 3)   # distinct diagnostics artifacts

    def test_upgrade_mlflow_timeout(self):
        with self.assertRaisesRegex(m.MatrixError, "longer than 45m for 'upgrade-mlflow:root-app': it waits twice"):
            m.build(["upgrade-mlflow:root-app"], self.mods, "46m")

    def test_upgrade_mlflow_needs_the_module(self):
        mods = self.mods - {"mlflow"}
        with self.assertRaisesRegex(m.MatrixError, "module 'mlflow' is not a MODULES value"):
            m.build(["upgrade-mlflow:helm"], mods)

    def test_upgrade_mlflow_not_a_default(self):
        # #373 step 6: dispatch only until one green run shows how long it takes.
        for branch, scopes in m.DEFAULTS.items():
            with self.subTest(branch=branch):
                self.assertFalse([s for s in scopes if s.startswith("upgrade-mlflow:")])

    def test_upgrade_modules_in_upgrade_sh(self):
        # Every upgrade scope's module is a case of tests/e2e/upgrade.sh, which fails on any other.
        # The regex depends on that case's layout: two spaces, `<module>) scenario=`.
        with open(os.path.join(ROOT, "tests/e2e/upgrade.sh")) as f:
            text = f.read()
        for module in m.UPGRADE_SCOPES.values():
            with self.subTest(module=module):
                self.assertTrue(re.search(rf"(?m)^  {module}\) scenario=", text), f"no '{module})' case in upgrade.sh")

    def test_checks_exist(self):
        for scripts in m.CHECKS.values():
            for s in scripts:
                self.assertTrue(os.path.isfile(os.path.join(ROOT, s)), s)

    def test_rejects(self):
        for scopes, msg in [
            (["profiles"], "is not <module>"),
            (["profiles:kustomize"], "is not <module>"),
            (["profiles:helm; rm -rf /"], "is not <module>"),
            (["profiles:helm@argo"], "is not <module>"),
            (["profiles:helm@"], "is not <module>"),
            (["profiles@flux:helm"], "is not <module>"),
            (["profiles:helm@flux@flux"], "is not <module>"),
            (["profiles:helm@flux\n"], "is not <module>"),
            (["profiles:helm", "profiles:helm@argocd"], "listed twice"),
            (["profiles:helm", "profiles:helm"], "listed twice"),
            (["katib:helm"], "not a MODULES value"),
            (["all:helm"], "not a MODULES value"),
        ]:
            with self.subTest(scopes=scopes):
                with self.assertRaisesRegex(m.MatrixError, msg):
                    m.build(scopes, self.mods)

    def test_parse_scopes(self):
        self.assertEqual(m.parse_scopes('["tls:helm"]'), ["tls:helm"])
        for raw in ["", "tls:helm", "[]", '"tls:helm"', "[1]"]:
            with self.subTest(raw=raw):
                with self.assertRaises(m.MatrixError):
                    m.parse_scopes(raw)


class Main(unittest.TestCase):
    def run_main(self, *args):
        with tempfile.NamedTemporaryFile("w", suffix=".sh", delete=False) as f:
            f.write(RUN_SH)
        self.addCleanup(os.unlink, f.name)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = m.main(list(args) + ["--run-sh", f.name])
        return rc, out.getvalue(), err.getvalue()

    def test_dispatch(self):
        rc, out, _ = self.run_main("--event", "workflow_dispatch", "--scopes", '["profiles:root-app"]')
        self.assertEqual(rc, 0)
        self.assertEqual([e["scope"] for e in json.loads(out)["include"]], ["profiles:root-app"])

    def test_pr_main(self):
        rc, out, _ = self.run_main("--event", "pull_request", "--base", "main", "--head", "fix/1")
        self.assertEqual(rc, 0)
        self.assertEqual([e["scope"] for e in json.loads(out)["include"]], m.DEFAULTS["main"])

    def test_pr_branch_without_the_modules(self):
        # integration/v0.2's list on a run.sh that has no katib: fail before any runner starts.
        rc, out, err = self.run_main("--event", "pull_request", "--base", "integration/v0.2")
        self.assertEqual(rc, 1)
        self.assertEqual(out, "")
        self.assertIn("::error::module 'knative'", err)

    def test_v05_list_builds_with_lite(self):
        # The v0.5 list builds against the real run.sh and has both lite scopes (#205); entry shape is in Build.test_lite.
        with open(os.path.join(ROOT, "tests/e2e/run.sh")) as f:
            mods = m.run_sh_modules(f.read())
        scopes = [e["scope"] for e in m.build(m.DEFAULTS["integration/v0.5"], mods)["include"]]
        self.assertIn("lite:helm", scopes)
        self.assertIn("lite:root-app", scopes)

    def test_bad_timeout(self):
        rc, _, err = self.run_main("--event", "workflow_dispatch", "--scopes", '["tls:helm"]',
                                   "--timeout", "30 minutes")
        self.assertEqual(rc, 1)
        self.assertIn("timeout", err)

    def test_timeout_too_long(self):
        rc, _, err = self.run_main("--event", "workflow_dispatch", "--scopes", '["tls:helm"]',
                                   "--timeout", "2h")
        self.assertEqual(rc, 1)
        self.assertIn("longer than 100m", err)

    def test_timeout_in_entries(self):
        rc, out, _ = self.run_main("--event", "workflow_dispatch", "--scopes", '["tls:helm"]',
                                   "--timeout", "45m")
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["include"][0]["timeout"], "45m")

    def changed(self, *files):
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
            f.write("".join(x + "\n" for x in files))
        self.addCleanup(os.unlink, f.name)
        return f.name

    def test_pr_flux_only(self):
        # #394: no e2e-release label, a Flux file changed: the one Flux scope.
        rc, out, _ = self.run_main("--event", "pull_request", "--base", "integration/v0.6", "--head", "flux/1",
                                   "--release-label", "no", "--changed-files", self.changed("docs/a.md", "hack/kind-up.sh"))
        self.assertEqual(rc, 0)
        entry, = json.loads(out)["include"]
        self.assertEqual((entry["scope"], entry["engine"], entry["checks"], entry["timeout"]),
                         ("core:helm@flux", "flux", "tests/e2e/flux_checks.sh", "30m"))

    def test_pr_nothing_to_run(self):
        # No label and no Flux file: an empty matrix, which the workflow reads as "skip".
        for extra in ([], ["--changed-files", self.changed("docs/a.md")]):
            rc, out, _ = self.run_main("--event", "pull_request", "--base", "main", "--release-label", "no", *extra)
            self.assertEqual((rc, out), (0, '{"include":[]}\n'))

    def test_pr_release_output_is_unchanged(self):
        # The old call, and the new flags with no Flux file, print the same matrix.
        old = self.run_main("--event", "pull_request", "--base", "main", "--head", "fix/1")
        new = self.run_main("--event", "pull_request", "--base", "main", "--head", "fix/1",
                            "--release-label", "yes", "--changed-files", self.changed("docs/a.md"))
        self.assertEqual(old[0], 0)
        self.assertEqual(old[:2], new[:2])

    def test_push(self):
        # #395: a push runs exactly the two Flux scopes, whatever the other arguments say. They gate tags.
        self.assertEqual(m.PUSH_FLUX, ["profiles:helm@flux", "tls:helm@flux"])
        for extra in ([], ["--scopes", '["core:helm"]', "--base", "main", "--release-label", "no"]):
            rc, out, _ = self.run_main("--event", "push", *extra)
            self.assertEqual(rc, 0)
            got = json.loads(out)["include"]
            self.assertEqual([(e["scope"], e["engine"], e["install"]) for e in got],
                             [("profiles:helm@flux", "flux", "helm"), ("tls:helm@flux", "flux", "helm")])
            self.assertEqual([e["checks"].split()[-1] for e in got], [m.FLUX_CHECKS] * 2)

    def test_dispatch_and_pr_output_is_unchanged(self):
        # #395 changes no matrix of the other two events (main's list has no Flux scope).
        rc, out, _ = self.run_main("--event", "workflow_dispatch", "--scopes", '["profiles:helm","tls:helm"]')
        self.assertEqual((rc, out), (0, json.dumps(m.build(["profiles:helm", "tls:helm"], m.run_sh_modules(RUN_SH)),
                                                   separators=(",", ":")) + "\n"))
        rc, out, _ = self.run_main("--event", "pull_request", "--base", "main", "--head", "fix/1")
        self.assertEqual([e["scope"] for e in json.loads(out)["include"]],
                         ["profiles:helm", "profiles:root-app", "external-mysql:helm", "tls:helm", "upgrade:root-app"])

    def test_other_event(self):
        for event in ("schedule", "pushed", ""):
            rc, out, err = self.run_main("--event", event)
            self.assertEqual((rc, out), (1, ""))
            self.assertIn("has no release matrix", err)


if __name__ == "__main__":
    unittest.main()
