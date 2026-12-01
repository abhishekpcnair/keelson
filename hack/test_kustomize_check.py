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


def _golden_patches(scenario, app):
    path = pathlib.Path(__file__).resolve().parents[1] / "tests/golden" / scenario / "expected.yaml"
    return next(d["spec"]["source"]["kustomize"]["patches"] for d in yaml.safe_load_all(path.read_text())
                if d and d.get("kind") == "Application" and d["metadata"]["name"] == app)


def _db_manager(env):
    return ("apiVersion: apps/v1\nkind: Deployment\nmetadata: {name: katib-db-manager}\n"
            "spec: {template: {spec: {containers: [{name: katib-db-manager, env: [%s]}]}}}\n" % env)


class KatibExternalDb(unittest.TestCase):
    """database.external.katib (#167)."""
    BASE = "".join(f"apiVersion: v1\nkind: {k.split('/')[0]}\nmetadata: {{name: {k.split('/')[1]}}}\n---\n"
                   for k in sorted(kc.BUNDLED_KATIB_DB)) + _db_manager(
        "{name: DB_NAME, value: mysql}, {name: DB_PASSWORD, valueFrom: {secretKeyRef: {name: katib-mysql-secrets, key: p}}}")
    CLEAN = _db_manager("{name: DB_NAME, value: mysql}, {name: DB_USER, valueFrom: {secretKeyRef: {name: katib-db, key: u}}}, "
                        "{name: DB_PASSWORD, valueFrom: {secretKeyRef: {name: katib-db, key: p}}}, "
                        "{name: KATIB_MYSQL_DB_HOST, value: db.example}, {name: KATIB_MYSQL_DB_PORT, value: '3306'}, "
                        "{name: KATIB_MYSQL_DB_DATABASE, value: katib}")
    UPSTREAM = _db_manager(", ".join(f"{{name: {n}}}" for n in sorted(kc.KATIB_DB_ENV | {"DB_NAME"})))

    def check(self, patched, upstream=None):
        errors = []
        kc.check_katib_external_db("katib", self.BASE, patched, upstream or self.UPSTREAM, errors)
        return errors

    def test_clean_build_passes(self):
        self.assertEqual(self.check(self.CLEAN), [])

    def test_leftover_pvc_fails(self):
        errors = self.check(self.CLEAN + "---\napiVersion: v1\nkind: PersistentVolumeClaim\nmetadata: {name: katib-mysql}\n")
        self.assertEqual(len(errors), 1)
        self.assertIn("missing ['PersistentVolumeClaim/katib-mysql']", errors[0])

    def test_env_still_reading_upstream_secret_fails(self):
        errors = self.check(self.CLEAN.replace("name: katib-db, key: p", "name: katib-mysql-secrets, key: p"))
        self.assertEqual(len(errors), 1)
        self.assertIn("still names katib-mysql-secrets", errors[0])

    def test_env_still_pointing_at_bundled_host_fails(self):
        errors = self.check(self.CLEAN.replace("value: db.example", "value: katib-mysql"))
        self.assertEqual(errors, ["katib: Deployment/katib-db-manager env KATIB_MYSQL_DB_HOST still points at katib-mysql"])

    def test_new_upstream_variable_fails(self):
        errors = self.check(self.CLEAN, self.UPSTREAM.replace("{name: DB_NAME}", "{name: DB_NAME}, {name: KATIB_MYSQL_DB_TLS}"))
        self.assertEqual(len(errors), 1)
        self.assertIn("KATIB_MYSQL_DB_TLS", errors[0])

    def test_detectors_tell_the_modules_apart(self):
        katib = _golden_patches("katib-external-mysql", "katib")
        pipelines = _golden_patches("pipelines-external-mysql", "pipelines")
        self.assertTrue(kc.katib_external_db(katib) and kc.external_db(pipelines))
        self.assertFalse(kc.external_db(katib) or kc.katib_external_db(pipelines))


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


def catalog(init=("perf-data-init",), args=("--listen=0.0.0.0:8080",), image="ghcr.io/kubeflow/hub/server:v0.3.18"):
    spec = {"containers": [{"name": "catalog", "image": image, "args": list(args)}]}
    if init:
        spec["initContainers"] = [{"name": n, "image": "busybox"} for n in init]
    return kc.yaml.safe_dump({"apiVersion": "apps/v1", "kind": "Deployment",
                              "metadata": {"name": "model-catalog-server"},
                              "spec": {"template": {"spec": spec}}})


class ModelCatalog(unittest.TestCase):
    def run_check(self, base, patched):
        errors = []
        kc.check_model_catalog("m.yaml:model-catalog", base, patched, errors)
        return errors

    def test_clean_patch_passes(self):
        self.assertEqual(self.run_check(catalog(), catalog(init=())), [])

    def test_new_upstream_init_container_fails(self):
        errors = self.run_check(catalog(init=("perf-data-init", "other")), catalog(init=()))
        self.assertEqual(len(errors), 1)
        self.assertIn("expected exactly [perf-data-init]", errors[0])

    def test_init_container_left_fails(self):
        self.assertIn("still has init containers", self.run_check(catalog(), catalog())[0])

    def test_perf_arg_left_fails(self):
        errors = self.run_check(catalog(), catalog(init=(), args=("--performance-metrics=/perf-data",)))
        self.assertEqual(len(errors), 1)
        self.assertIn("--performance-metrics", errors[0])

    def test_missing_deployment_fails(self):
        self.assertIn("no Deployment", self.run_check("kind: ConfigMap\nmetadata: {name: x}\n", catalog(init=()))[0])


class UntaggedImages(unittest.TestCase):
    def test_tag_and_digest_pass(self):
        self.assertEqual(kc.untagged_images(catalog(init=())), [])
        self.assertEqual(kc.untagged_images(catalog(init=(), image="localhost:5000/x@sha256:" + "a" * 64)), [])

    def test_no_tag_fails(self):
        self.assertEqual(kc.untagged_images(catalog()), ["Deployment/model-catalog-server: busybox"])

    def test_registry_port_is_not_a_tag(self):
        self.assertEqual(len(kc.untagged_images(catalog(init=(), image="localhost:5000/server"))), 1)

    def test_cronjob_containers_are_found(self):
        cj = {"kind": "CronJob", "metadata": {"name": "c"},
              "spec": {"jobTemplate": {"spec": {"template": {"spec": {"containers": [{"name": "a", "image": "alpine"}]}}}}}}
        self.assertEqual(kc.untagged_images(kc.yaml.safe_dump(cj)), ["CronJob/c: alpine"])


def registry(ns="ml-team", vs_host=None, dr_ns=None, crb_ns=None, cm_ns=None):
    docs = [
        {"apiVersion": "v1", "kind": "Service", "metadata": {"name": "model-registry-service", "namespace": ns}},
        {"apiVersion": "networking.istio.io/v1alpha3", "kind": "VirtualService",
         "metadata": {"name": "model-registry", "namespace": ns},
         "spec": {"http": [{"route": [{"destination": {"host": vs_host or f"model-registry-service.{ns}.svc.cluster.local"}}]}]}},
        {"apiVersion": "networking.istio.io/v1alpha3", "kind": "DestinationRule",
         "metadata": {"name": "model-registry-service", "namespace": ns},
         "spec": {"host": f"model-registry-service.{dr_ns or ns}.svc.cluster.local"}},
        {"apiVersion": "rbac.authorization.k8s.io/v1", "kind": "ClusterRole", "metadata": {"name": "r"}},
        {"apiVersion": "rbac.authorization.k8s.io/v1", "kind": "ClusterRoleBinding", "metadata": {"name": "b"},
         "subjects": [{"kind": "ServiceAccount", "name": "model-registry-ui", "namespace": crb_ns or ns}]},
        {"apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": "c", "namespace": cm_ns or ns}},
    ]
    return kc.yaml.safe_dump_all(docs)


class Namespace(unittest.TestCase):
    def run_check(self, built, ns="ml-team"):
        errors = []
        kc.check_namespace("m.yaml:model-registry", built, ns, errors)
        return errors

    def test_moved_build_passes(self):
        self.assertEqual(self.run_check(registry()), [])

    def test_object_left_behind_fails(self):
        errors = self.run_check(registry(cm_ns="kubeflow-user-example-com"))
        self.assertEqual(len(errors), 1)
        self.assertIn("ConfigMap/c is in namespace 'kubeflow-user-example-com'", errors[0])

    def test_clusterrolebinding_subject_left_behind_fails(self):
        errors = self.run_check(registry(crb_ns="kubeflow-user-example-com"))
        self.assertEqual(len(errors), 1)
        self.assertIn("ClusterRoleBinding/b subject model-registry-ui", errors[0])

    def test_example_profile_build_passes(self):
        ns = "kubeflow-user-example-com"
        self.assertEqual(self.run_check(registry(ns=ns), ns=ns), [])

    def test_build_honours_the_namespace(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            d = pathlib.Path(tmp) / "app"
            d.mkdir()
            (d / "kustomization.yaml").write_text("namespace: old\nresources: [cm.yaml]\n")
            (d / "cm.yaml").write_text("apiVersion: v1\nkind: ConfigMap\nmetadata: {name: c}\n")
            rc, out = kc.build(pathlib.Path(tmp), "app", [], "ml-team")
            if rc and "No such file" in out:
                self.skipTest("kustomize not installed")
            self.assertEqual(rc, 0, out)
            self.assertIn("namespace: ml-team", out)
            self.assertIn("namespace: old", (d / "kustomization.yaml").read_text())


class ModelRegistry(unittest.TestCase):
    def run_check(self, built, ns="ml-team"):
        errors = []
        kc.check_model_registry("m.yaml:model-registry", built, ns, errors)
        return errors

    def test_clean_build_passes(self):
        self.assertEqual(self.run_check(registry()), [])

    def test_upstream_namespace_left_fails(self):
        errors = self.run_check(registry(dr_ns="kubeflow-user-example-com"))
        self.assertEqual(len(errors), 2)  # the DR host is no Service here, and the namespace is left
        self.assertIn("kubeflow-user-example-com is still in ['DestinationRule/model-registry-service']", errors[1])

    def test_host_of_unknown_service_fails(self):
        errors = self.run_check(registry(vs_host="model-registry-api.ml-team.svc.cluster.local"))
        self.assertEqual(len(errors), 1)
        self.assertIn("VirtualService/model-registry host", errors[0])

    def test_upstream_namespace_is_fine_in_upstream_namespace(self):
        ns = "kubeflow-user-example-com"
        self.assertEqual(self.run_check(registry(ns=ns), ns=ns), [])


class CheckedApps(unittest.TestCase):
    def test_namespace_only_application_is_built(self):
        import tempfile
        apps = [{"kind": "Application", "metadata": {"name": n}, "spec": {"source": src}} for n, src in (
            ("plain", {"path": "a"}),
            ("ns-only", {"path": "b", "kustomize": {"namespace": "ml-team"}}),
        )]
        with tempfile.TemporaryDirectory() as tmp:
            f = pathlib.Path(tmp) / "r.yaml"
            f.write_text(kc.yaml.safe_dump_all(apps))
            self.assertEqual([w for w, *_ in kc.checked_apps(f)], ["r.yaml:ns-only"])

    def test_plain_sources_cover_unbuilt_applications_once(self):
        import tempfile
        apps = [{"kind": "Application", "metadata": {"name": n}, "spec": {"source": src}} for n, src in (
            ("plain", {"path": "a", "targetRevision": "1"}),
            ("plain-again", {"path": "a", "targetRevision": "1"}),
            ("patched", {"path": "c", "targetRevision": "1", "kustomize": {"patches": [{}]}}),
            ("ns-only", {"path": "b", "targetRevision": "1", "kustomize": {"namespace": "ml-team"}}),
            ("helm", {"chart": "x", "targetRevision": "1"}),
        )]
        with tempfile.TemporaryDirectory() as tmp:
            f = pathlib.Path(tmp) / "r.yaml"
            f.write_text(kc.yaml.safe_dump_all(apps))
            self.assertEqual(kc.plain_sources(f), {("a", "1"): "r.yaml:plain"})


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


if __name__ == "__main__":
    unittest.main()
