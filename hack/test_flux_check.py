"""`gitops.engine` (#385): ArgoCD output does not change, and `flux` fails the render with a message that
names the key. Run: python3 -m unittest hack/test_flux_check.py (needs helm)"""
import os
import pathlib
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
NOT_YET = "gitops.engine: flux is not available in this build yet"
ARGOCD_ONLY = {  # values text -> the key the message must name
    "advanced: {modules: {kserve: {appSpecOverride: {syncPolicy: {automated: {prune: false}}}}}}":
        "advanced.modules.kserve.appSpecOverride",
    "argocd: {extraSourceRepos: ['https://example.com/patches.git']}": "argocd.extraSourceRepos",
    "argocd: {destinationServer: 'https://10.0.0.1:6443'}": "argocd.destinationServer",
    "argocd: {pruneProtection: {crds: false}}": "argocd.pruneProtection.crds",
    "argocd: {pruneProtection: {pvcs: false}}": "argocd.pruneProtection.pvcs",
    "argocd: {pruneProtection: {namespaces: false}}": "argocd.pruneProtection.namespaces",
}
PROFILE = "profiles: [{name: %s, owner: a@example.com}]"


def render(*values, command="template"):
    with tempfile.TemporaryDirectory() as tmp:
        f = pathlib.Path(tmp) / "values.yaml"
        f.write_text("\n".join(values) + "\n")
        extra = ["--dry-run=client"] if command == "install" else []
        return subprocess.run(["helm", command, "keelson", str(ROOT / "charts/keelson"), "-f", str(f), *extra],
                              capture_output=True, text=True, env={**os.environ, "KUBECONFIG": os.devnull})


class Engine(unittest.TestCase):
    def fails(self, want, *values):
        r = render(*values)
        self.assertNotEqual(r.returncode, 0, "the render must fail")
        self.assertIn(want, r.stderr)
        return r.stderr

    def test_argocd_is_the_default_and_changes_nothing(self):
        base = render()
        self.assertEqual(base.returncode, 0, base.stderr)
        self.assertIn("kind: Application", base.stdout)
        for values in ("gitops: {engine: argocd}", "gitops: {}", "gitops: {flux: {namespace: flux}}"):
            self.assertEqual(render(values).stdout, base.stdout, values)

    def test_flux_never_renders_an_empty_release(self):
        for command in ("template", "install"):
            r = render("gitops: {engine: flux}", command=command)
            self.assertNotEqual(r.returncode, 0, command)
            self.assertIn(NOT_YET, r.stderr)
            self.assertEqual(r.stdout.strip(), "", command)

    def test_unknown_engine_is_rejected_by_the_schema(self):
        self.fails("/gitops/engine", "gitops: {engine: fluxcd}")

    def test_argocd_only_settings_fail_under_flux_and_name_the_key(self):
        for values, key in ARGOCD_ONLY.items():
            with self.subTest(key=key):
                err = self.fails(key + ":", "gitops: {engine: flux}", values)
                self.assertNotIn(NOT_YET, err, "the key's own message comes before the last one")
                self.assertEqual(render(values).returncode, 0, "under argocd the setting still renders")

    def test_default_argocd_settings_reach_the_last_failure(self):
        self.fails(NOT_YET, "gitops: {engine: flux}", "argocd: {destinationServer: 'https://kubernetes.default.svc', "
                   "extraSourceRepos: [], pruneProtection: {crds: true, pvcs: true, namespaces: true}}")

    def test_flux_namespace_is_a_reserved_profile_name_under_flux_only(self):
        want = 'profiles[0].name: "%s" is a system namespace'
        self.fails(want % "flux-system", "gitops: {engine: flux}", PROFILE % "flux-system")
        self.fails(want % "gitops", "gitops: {engine: flux, flux: {namespace: gitops}}", PROFILE % "gitops")
        for values in ("", "gitops: {engine: argocd}"):
            r = render(values, PROFILE % "flux-system")
            self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
