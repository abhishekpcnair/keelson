import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import kustomize_check as kc  # noqa: E402

BUILT = """
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRole
metadata: {name: kubeflow-admin}
aggregationRule: {clusterRoleSelectors: [{matchLabels: {a: b}}]}
---
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRole
metadata: {name: fixed-role}
rules: []
---
apiVersion: admissionregistration.k8s.io/v1
kind: ValidatingWebhookConfiguration
metadata: {name: istio-validator-istio-system}
"""
ROLE = {"group": "rbac.authorization.k8s.io", "kind": "ClusterRole", "name": "kubeflow-admin"}


def run(entries):
    errors = []
    kc.check_ignore_differences("m.yaml:app", BUILT, entries, errors, "common/x")
    return errors


class IgnoreDifferences(unittest.TestCase):
    def test_existing_resource_passes(self):
        self.assertEqual(run([{**ROLE, "jsonPointers": ["/rules"]}]), [])

    def test_renamed_resource_fails_with_index(self):
        errors = run([ROLE, {**ROLE, "name": "kubeflow-admin-v2"}])
        self.assertEqual(len(errors), 1)
        self.assertIn("ignoreDifferences[1]", errors[0])
        self.assertIn("rbac.authorization.k8s.io/ClusterRole kubeflow-admin-v2", errors[0])
        self.assertIn("not in common/x", errors[0])

    def test_wrong_group_fails(self):
        self.assertEqual(len(run([{**ROLE, "group": "example.com"}])), 1)

    def test_entry_without_name_needs_group_and_kind(self):
        self.assertEqual(run([{"group": "admissionregistration.k8s.io", "kind": "ValidatingWebhookConfiguration"}]), [])
        self.assertEqual(len(run([{"group": "admissionregistration.k8s.io", "kind": "MutatingWebhookConfiguration"}])), 1)

    def test_rules_on_aggregated_role_passes(self):
        self.assertEqual(run([{**ROLE, "jsonPointers": ["/rules"]}]), [])

    def test_rules_on_fixed_role_fails(self):
        errors = run([{**ROLE, "name": "fixed-role", "jsonPointers": ["/rules"]}])
        self.assertEqual(len(errors), 1)
        self.assertIn("no aggregationRule", errors[0])

    def test_non_rules_pointer_on_fixed_role_passes(self):
        self.assertEqual(run([{**ROLE, "name": "fixed-role", "jsonPointers": ["/metadata/labels"]}]), [])

    def test_namespace_mismatch_fails_and_unset_namespace_passes(self):
        built = "apiVersion: v1\nkind: ConfigMap\nmetadata: {name: c, namespace: other}\n"
        errors = []
        kc.check_ignore_differences("w", built, [{"kind": "ConfigMap", "name": "c", "namespace": "kubeflow"}], errors)
        self.assertEqual(len(errors), 1)
        errors = []
        kc.check_ignore_differences("w", "apiVersion: v1\nkind: ConfigMap\nmetadata: {name: c}\n",
                                    [{"kind": "ConfigMap", "name": "c", "namespace": "kubeflow"}], errors)
        self.assertEqual(errors, [])


class ExternalDb(unittest.TestCase):
    BASE = "\n---\n".join(f"apiVersion: v1\nkind: {k.split('/')[0]}\nmetadata: {{name: {k.split('/')[1]}}}"
                          for k in sorted(kc.BUNDLED_DB)) + "\n---\n" + """
apiVersion: apps/v1
kind: Deployment
metadata: {name: cache-server}
spec: {template: {spec: {containers: [{name: server, env: [{name: DBCONFIG_USER, valueFrom: {secretKeyRef: {name: mysql-secret, key: username}}}]}]}}}
"""
    CLEAN = """
apiVersion: apps/v1
kind: Deployment
metadata: {name: cache-server}
spec: {template: {spec: {containers: [{name: server, env: [{name: DBCONFIG_USER, valueFrom: {secretKeyRef: {name: kfp-db, key: username}}}]}]}}}
"""

    def test_clean_build_passes(self):
        errors = []
        kc.check_external_db("pipelines", self.BASE, self.CLEAN, errors)
        self.assertEqual(errors, [])

    def test_bundled_object_left_fails(self):
        errors = []
        kc.check_external_db("pipelines", self.BASE, self.CLEAN + "---\napiVersion: v1\nkind: Service\nmetadata: {name: mysql}\n", errors)
        self.assertEqual(len(errors), 2)
        self.assertIn("Service/mysql", errors[0])

    def test_new_consumer_of_mysql_secret_fails(self):
        errors = []
        kc.check_external_db("pipelines", self.BASE, self.CLEAN.replace("kfp-db", "mysql-secret"), errors)
        self.assertEqual(len(errors), 1)
        self.assertIn("still reads mysql-secret", errors[0])

    def test_new_bundled_object_removed_unexpectedly_fails(self):
        errors = []
        base = self.BASE + "---\napiVersion: v1\nkind: ConfigMap\nmetadata: {name: mysql-config}\n"
        kc.check_external_db("pipelines", base, self.CLEAN, errors)
        self.assertEqual(len(errors), 1)
        self.assertIn("ConfigMap/mysql-config", errors[0])

    def test_only_with_the_delete_patch(self):
        delete = {"target": {"name": "^(mysql|mysql-pv-claim|mysql-secret|ml-pipeline-mysql)$"}, "patch": "$patch: delete\n"}
        self.assertTrue(kc.external_db([delete]))
        self.assertFalse(kc.external_db([{"target": {"name": "pipeline-install-config"}, "patch": "data: {}"}]))


M2M = """
apiVersion: security.istio.io/v1beta1
kind: RequestAuthentication
metadata: {name: m2m-token-issuer, namespace: istio-system}
spec:
  jwtRules:
  - {issuer: https://a, jwksUri: http://j/a}
  - {issuer: https://b, jwksUri: http://j/b}
"""


class KindServiceAccountIssuers(unittest.TestCase):
    def test_template_pairs_match_the_chart(self):
        ours = kc.kind_sa_issuers(kc.PROFILES_TEMPLATE.read_text())
        self.assertEqual(len(ours), 2)
        self.assertTrue(all(i and j for i, j in ours))

    def test_equal_passes(self):
        self.assertEqual(kc.check_kind_sa_issuers([("https://a", "http://j/a"), ("https://b", "http://j/b")], M2M), [])

    def test_changed_jwks_uri_fails(self):
        self.assertIn("differ", kc.check_kind_sa_issuers([("https://a", "http://j/a"), ("https://b", "http://x")], M2M)[0])

    def test_missing_request_authentication_fails(self):
        self.assertIn("no RequestAuthentication", kc.check_kind_sa_issuers([("https://a", "http://j/a")], "kind: ConfigMap\nmetadata: {name: x}\n")[0])


if __name__ == "__main__":
    unittest.main()



class CheckedAppsSkipCharts(unittest.TestCase):
    """A Helm chart source has no path to build: skipped, with a NOTE for a third-party chart (#161)."""

    def test_chart_sources_skipped(self):
        import contextlib
        import io
        import tempfile
        apps = """
apiVersion: argoproj.io/v1alpha1
kind: Application
metadata: {name: mlflow-team-a}
spec:
  source: {repoURL: ghcr.io/mlflow/charts, chart: mlflow, targetRevision: 3.18.0, helm: {valuesObject: {}}}
---
apiVersion: argoproj.io/v1alpha1
kind: Application
metadata: {name: keelson-profiles}
spec:
  source: {repoURL: ghcr.io/abhishekpcnair/charts, chart: keelson, targetRevision: 0.1.0}
---
apiVersion: argoproj.io/v1alpha1
kind: Application
metadata: {name: dex}
spec:
  source: {repoURL: https://github.com/kubeflow/manifests, path: common/dex, targetRevision: 26.10.0,
           kustomize: {patches: [{patch: x}]}}
"""
        with tempfile.TemporaryDirectory() as d:
            f = pathlib.Path(d) / "s.yaml"
            f.write_text(apps)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                got = [w for w, *_ in kc.checked_apps(f)]
        self.assertEqual(got, ["s.yaml:dex"])
        self.assertIn("NOTE s.yaml:mlflow-team-a: chart source ghcr.io/mlflow/charts/mlflow skipped", out.getvalue())
        self.assertNotIn("keelson-profiles", out.getvalue())
