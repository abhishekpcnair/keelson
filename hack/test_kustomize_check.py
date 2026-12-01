import pathlib
import sys
import unittest

import yaml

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


def dex_cm(cfg):
    return yaml.safe_dump({"apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": "dex"},
                           "data": {"config.yaml": yaml.safe_dump(cfg)}})


UP = {"issuer": "http://dex.auth.svc.cluster.local:5556/dex", "enablePasswordDB": True}
PUBLIC = "https://kubeflow.example.com/dex"


def connector(uri):
    return {"type": "oidc", "id": "corp", "config": {"redirectURI": uri}}


class DexIssuer(unittest.TestCase):
    """#257: with connectors, Dex uses the public issuer and each redirectURI is issuer + /callback."""

    def check(self, cfg):
        errors = []
        kc.check_dex_config("m.yaml:dex", dex_cm(UP), dex_cm(cfg), errors)
        return errors

    def test_public_issuer_with_connectors_passes(self):
        self.assertEqual(self.check(dict(UP, issuer=PUBLIC, connectors=[connector(PUBLIC + "/callback")])), [])

    def test_redirect_uri_on_another_host_fails(self):
        errors = self.check(dict(UP, issuer=PUBLIC, connectors=[connector("https://other.example.com/dex/callback")]))
        self.assertEqual(len(errors), 1)
        self.assertIn("redirectURI", errors[0])

    def test_in_cluster_issuer_with_public_redirect_fails(self):
        self.assertEqual(len(self.check(dict(UP, connectors=[connector(PUBLIC + "/callback")]))), 1)

    def test_changed_issuer_without_connectors_fails(self):
        self.assertIn("'issuer'", self.check(dict(UP, issuer=PUBLIC, enablePasswordDB=False))[0])


OAUTH2_PROXY = """
apiVersion: security.istio.io/v1beta1
kind: RequestAuthentication
metadata: {name: dex-jwt}
spec: {jwtRules: [{issuer: %s, jwksUri: %s}]}
---
apiVersion: v1
kind: ConfigMap
metadata: {name: oauth2-proxy-abc}
data:
  oauth2_proxy.cfg: |
    provider = "oidc"
    oidc_issuer_url = "http://dex.auth.svc.cluster.local:5556/dex"
    oidc_jwks_url = "http://dex.auth.svc.cluster.local:5556/dex/keys"
---
apiVersion: apps/v1
kind: Deployment
metadata: {name: oauth2-proxy}
spec: {template: {spec: {containers: [{name: p, env: %s}]}}}
"""
ENV = '[{name: OAUTH2_PROXY_OIDC_ISSUER_URL, value: "%s"}]' % PUBLIC
KEYS = UP["issuer"] + "/keys"


class OAuth2ProxyIssuers(unittest.TestCase):
    def issuers(self, jwt, env, jwks=KEYS):
        return kc.oauth2_proxy_issuers(OAUTH2_PROXY % (jwt, jwks, env))

    def errors(self, *args, **kw):
        errors = []
        kc.check_dex_issuers("m.yaml", PUBLIC, self.issuers(*args, **kw), errors)
        return errors

    def test_env_overrides_the_config_file(self):
        self.assertEqual(self.issuers(PUBLIC, ENV), {"jwt": PUBLIC, "jwksUri": KEYS, "proxy": PUBLIC, "jwks": KEYS})

    def test_config_file_without_env(self):
        self.assertEqual(self.issuers(PUBLIC, "[]")["proxy"], UP["issuer"])

    def test_matching_issuers_pass(self):
        self.assertEqual(self.errors(PUBLIC, ENV), [])

    def test_in_cluster_dex_jwt_and_config_fail(self):
        self.assertEqual(len(self.errors(UP["issuer"], "[]")), 2)

    def test_jwks_uri_other_than_oauth2_proxy_fails(self):
        errors = self.errors(PUBLIC, ENV, jwks=PUBLIC + "/keys")
        self.assertEqual(len(errors), 1)
        self.assertIn("oidc_jwks_url", errors[0])

    def test_no_oauth2_proxy_build_fails(self):
        errors = []
        kc.check_dex_issuers("m.yaml", PUBLIC, None, errors)
        self.assertIn("no oauth2-proxy build", errors[0])


if __name__ == "__main__":
    unittest.main()
