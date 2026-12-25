import contextlib
import io
import json
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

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


class FluxPointers(unittest.TestCase):
    """#387: every ignore pointer hits a field in the build, or is marked `injected`."""
    HOOK = {"name": "a.example.com", "failurePolicy": "Ignore", "clientConfig": {"service": {"name": "a"}}}
    TARGET = {"group": "admissionregistration.k8s.io", "kind": "ValidatingWebhookConfiguration", "name": "v"}
    POLICY, CA = "/webhooks/0/failurePolicy", "/webhooks/0/clientConfig/caBundle"

    def check(self, entry=None, hooks=None, **module):
        built = yaml.safe_dump_all([
            {"apiVersion": "admissionregistration.k8s.io/v1", "kind": "ValidatingWebhookConfiguration",
             "metadata": {"name": "v"}, "webhooks": [self.HOOK] if hooks is None else hooks},
            {"apiVersion": "rbac.authorization.k8s.io/v1", "kind": "ClusterRole", "metadata": {"name": "r"}, "rules": []}])
        if entry:
            module["flux"] = {"ignore": [{"target": self.TARGET, **entry}]}
        errors = []
        self.count = kc.check_flux_pointers("m", module, built, errors)
        return errors

    def assertFails(self, errors, text):
        self.assertEqual(len(errors), 1, errors)
        self.assertIn(text, errors[0])

    def test_resolved_and_injected_pointers_pass(self):
        self.assertEqual(self.check({"paths": [self.POLICY, self.CA], "injected": [self.CA]}), [])
        self.assertEqual(self.count, 2)

    def test_empty_value_resolves(self):
        hook = {**self.HOOK, "clientConfig": {"caBundle": ""}}
        self.assertEqual(self.check({"paths": [self.CA]}, [hook]), [])

    def test_unresolved_pointer_fails(self):
        self.assertFails(self.check({"paths": [self.CA]}), f"{self.CA} does not resolve")

    def test_stale_injected_marker_fails(self):
        self.assertFails(self.check({"paths": [self.POLICY], "injected": [self.POLICY]}), "is in injected, but upstream ships it")

    def test_injected_outside_paths_fails(self):
        self.assertFails(self.check({"paths": [self.POLICY], "injected": [self.CA]}), "is in injected but not in paths")

    def test_second_or_no_webhook_fails(self):
        self.assertFails(self.check({"paths": [self.POLICY]}, [self.HOOK, self.HOOK]), "has 2 webhooks")
        self.assertIn("has 0 webhooks", self.check({"paths": [self.POLICY]}, [])[0])

    def test_missing_target_fails(self):
        for key in ("group", "kind", "name"):
            with self.subTest(key=key):
                self.assertFails(self.check({"target": {**self.TARGET, key: "x"}, "paths": [self.POLICY]}), "found 0 times")

    def test_entry_without_paths_fails(self):
        self.assertFails(self.check({"paths": []}), "has no paths")

    def test_json_pointers_entry(self):
        role = {"group": "rbac.authorization.k8s.io", "kind": "ClusterRole", "name": "r"}
        self.assertEqual(self.check(ignoreDifferences=[{**role, "jsonPointers": ["/rules"]}]), [])
        self.assertFails(self.check(ignoreDifferences=[{**role, "jsonPointers": ["/gone"]}]), "/gone does not resolve")
        self.assertEqual((self.check(ignoreDifferences=[{**role, "jqPathExpressions": [".x"]}]), self.count), ([], 0))

    def test_pointer_syntax(self):
        doc = {"a/b": {"c~d": [1]}, "s": "text"}
        for pointer, want in (("/a~1b/c~0d/0", True), ("/a~1b/c~0d/1", False), ("/a~1b/c~0d/-", False),
                              ("/s/0", False), ("a", False), ("", False)):
            with self.subTest(pointer=pointer):
                self.assertEqual(kc.pointer_resolves(doc, pointer), want)

    def test_registry_builds_every_path_and_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            modules = pathlib.Path(tmp) / "modules"
            modules.mkdir()
            errors = []
            self.assertEqual(kc.check_registry_pointers(pathlib.Path(tmp), lambda p: (0, ""), errors), (0, 0))
            self.assertFails(errors, "no pointer")
            entry = {"target": self.TARGET, "paths": [self.POLICY]}
            (modules / "m.yaml").write_text(yaml.safe_dump(
                {"name": "m", "source": {"path": "a", "platformPaths": {"kind": "b"}}, "flux": {"ignore": [entry]}}))
            built, errors = [], []
            kc.check_registry_pointers(pathlib.Path(tmp), lambda p: built.append(p) or (1, "boom"), errors)
            self.assertEqual(built, ["a", "b"])
            self.assertEqual([e for e in errors if "build fails: boom" in e], errors[:2])
            self.assertIn("no pointer", errors[2])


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



class HubExternalDb(unittest.TestCase):
    DSN = "--embedmd-database-dsn=postgresql://$(POSTGRES_USER):$(POSTGRES_PASSWORD)@$(POSTGRES_HOST):$(POSTGRES_PORT)/$(POSTGRES_DB)?sslmode=disable"
    SERVER = """
apiVersion: apps/v1
kind: Deployment
metadata: {name: model-registry-deployment}
spec:
  template:
    metadata: {annotations: {traffic.sidecar.istio.io/excludeOutboundPorts: "%s"}}
    spec: {containers: [{name: rest-container, args: [a, b, c, d, "%s"], env: %s, envFrom: %s}]}
"""
    BUNDLED = "\n---\n".join(f"apiVersion: v1\nkind: {k.split('/')[0]}\nmetadata: {{name: {k.split('/')[1]}}}"
                              for k in sorted(kc.HUB_DB["model-registry"]["bundled"]))
    ENV_FROM = ("[{configMapRef: {name: model-registry-configmap}}, {secretRef: {name: model-registry-db-secrets}}, "
                "{configMapRef: {name: model-registry-db-parameters}}]")
    ENV = ("[{name: PGUSER, valueFrom: {secretKeyRef: {name: registry-db, key: username}}}, "
           "{name: PGPASSWORD, valueFrom: {secretKeyRef: {name: registry-db, key: password}}}]")
    BASE = SERVER % ("5432", DSN, "[]", ENV_FROM) + "---\n" + BUNDLED
    CLEAN = SERVER % ("6543", "--embedmd-database-dsn=postgresql://pg.example:6543/r?sslmode=require", ENV,
                      "[{configMapRef: {name: model-registry-configmap}}]")

    def run_check(self, base, patched):
        kc.check_hub_external_db("hub:model-registry", "model-registry", base, patched, errors := [])
        return errors

    def test_clean_build_passes(self):
        self.assertEqual(self.run_check(self.BASE, self.CLEAN), [])

    def test_bundled_pvc_left_fails(self):
        errors = self.run_check(self.BASE, self.CLEAN + "---\napiVersion: v1\nkind: PersistentVolumeClaim\nmetadata: {name: metadata-postgres}\n")
        self.assertEqual(len(errors), 1)
        self.assertIn("PersistentVolumeClaim/metadata-postgres", errors[0])

    def test_annotation_port_other_than_dsn_fails(self):
        errors = self.run_check(self.BASE, self.CLEAN.replace('"6543"', '"5432"'))
        self.assertEqual(len(errors), 1)
        self.assertIn("the DSN port is 6543", errors[0])

    def test_credentials_in_dsn_fail(self):
        errors = self.run_check(self.BASE, self.CLEAN.replace("pg.example", "u:p@pg.example"))
        self.assertEqual(len(errors), 1)
        self.assertIn("no credentials", errors[0])

    def test_upstream_env_added_at_bump_fails(self):
        base = self.SERVER % ("5432", self.DSN, "[{name: X, value: y}]", self.ENV_FROM) + "---\n" + self.BUNDLED
        errors = self.run_check(base, self.CLEAN)
        self.assertEqual(len(errors), 1)
        self.assertIn("database wiring changed", errors[0])

    def test_only_with_the_delete_patch(self):
        delete = {"target": {"name": "^(model-registry-db|metadata-postgres)$"}, "patch": "$patch: delete\n"}
        self.assertTrue(kc.hub_external_db("model-registry", [delete]))
        self.assertFalse(kc.hub_external_db("model-registry", [{"target": {"name": "model-registry"}, "patch": "- op: replace"}]))
        self.assertFalse(kc.hub_external_db("pipelines", [delete]))


class HubExternalCatalogDb(unittest.TestCase):
    SERVER = """
apiVersion: apps/v1
kind: Deployment
metadata: {name: model-catalog-server}
spec: {template: {spec: {containers: [{name: catalog, env: [%s]}]}}}
"""
    BUNDLED = "\n---\n".join(f"apiVersion: v1\nkind: {k.split('/')[0]}\nmetadata: {{name: {k.split('/')[1]}}}"
                              for k in sorted(kc.HUB_DB["model-catalog"]["bundled"]))
    BASE = SERVER % ("{name: PGHOST, value: model-catalog-postgres}, "
                     "{name: PGUSER, valueFrom: {secretKeyRef: {name: model-catalog-postgres, key: POSTGRES_USER}}}, "
                     "{name: PGPASSWORD, valueFrom: {secretKeyRef: {name: model-catalog-postgres, key: POSTGRES_PASSWORD}}}") + "---\n" + BUNDLED
    CLEAN = SERVER % ("{name: PGHOST, value: pg.example}, {name: PGUSER, valueFrom: {secretKeyRef: {name: catalog-db, key: username}}}, "
                      "{name: PGPASSWORD, valueFrom: {secretKeyRef: {name: catalog-db, key: password}}}")

    def run_check(self, base, patched):
        kc.check_hub_external_db("hub:model-catalog", "model-catalog", base, patched, errors := [])
        return errors

    def test_clean_build_passes(self):
        self.assertEqual(self.run_check(self.BASE, self.CLEAN), [])

    def test_env_still_reading_bundled_secret_fails(self):
        errors = self.run_check(self.BASE, self.CLEAN.replace("name: catalog-db, key: password", "name: model-catalog-postgres, key: x"))
        self.assertEqual(len(errors), 1)
        self.assertIn("still names the bundled database", errors[0])

    def test_new_upstream_pg_variable_fails(self):
        errors = self.run_check(self.BASE.replace("{name: PGHOST,", "{name: PGSSLMODE, value: x}, {name: PGHOST,"), self.CLEAN)
        self.assertEqual(len(errors), 1)
        self.assertIn("PG* env", errors[0])

    def test_changed_upstream_env_shape_fails(self):
        optional = self.BASE.replace("key: POSTGRES_USER}", "key: POSTGRES_USER, optional: true}")
        from_ref = self.BASE.replace("{name: PGHOST, value: model-catalog-postgres}",
                                     "{name: PGHOST, valueFrom: {configMapKeyRef: {name: c, key: h}}}")
        for base, var in ((optional, "PGUSER"), (from_ref, "PGHOST")):
            errors = self.run_check(base, self.CLEAN)
            self.assertEqual(len(errors), 1, errors)
            self.assertIn(f"env {var} has shape", errors[0])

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


RULE = {"forwardOriginalToken": True, "outputClaimToHeaders": [{"header": "kubeflow-userid", "claim": "sub"}],
        "fromHeaders": [{"name": "Authorization", "prefix": "Bearer "}]}


def clg(rule=RULE):
    rules = [dict(rule, issuer=i, jwksUri=j) for i, j in (("https://a", "http://j/a"), ("https://b", "http://j/b"))]
    return yaml.safe_dump({"apiVersion": "security.istio.io/v1", "kind": "RequestAuthentication",
                           "metadata": {"name": "cluster-local-gateway-jwt", "namespace": "istio-system"},
                           "spec": {"jwtRules": rules}})


class LocalGatewayJwt(unittest.TestCase):
    """#172: the jwtRules patch restates upstream's rule fields; a change upstream fails."""
    KIND = [("https://a", "http://j/a"), ("https://b", "http://j/b")]

    def test_template_rule_matches_the_chart(self):
        self.assertEqual(kc.clg_jwt_rule(kc.CLG_TEMPLATE.read_text()), RULE)

    def test_equal_passes(self):
        self.assertEqual(kc.check_clg_jwt(RULE, self.KIND, clg()), [])

    def test_changed_rule_fails(self):
        errors = kc.check_clg_jwt(RULE, self.KIND, clg(dict(RULE, forwardOriginalToken=False)))
        self.assertEqual(len(errors), 2)
        self.assertIn("jwtRules[0]", errors[0])

    def test_changed_issuer_fails(self):
        self.assertIn("differ from keelson.profiles.kindServiceAccountIssuers",
                      kc.check_clg_jwt(RULE, self.KIND[:1], clg())[0])

    def test_missing_request_authentication_fails(self):
        self.assertIn("no RequestAuthentication", kc.check_clg_jwt(RULE, self.KIND, M2M)[0])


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


class FluxNamespaceGuard(unittest.TestCase):
    """#389: a ported module's build leaves no namespaced object without a namespace."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.chart, self.rendered = pathlib.Path(tmp.name) / "chart", pathlib.Path(tmp.name) / "render"
        (self.chart / "modules").mkdir(parents=True)
        self.rendered.mkdir()
        self.module("dex", "{name: dex, source: {type: kustomize}, flux: {}}")
        app = _app("dex", "https://github.com/kubeflow/manifests", "26.10.0")
        app["spec"]["destination"] = {"namespace": "auth"}
        (self.rendered / "s.yaml").write_text(yaml.safe_dump(app))

    def module(self, name, text):
        (self.chart / f"modules/{name}.yaml").write_text(text)

    def run_check(self, kind, namespace=None):
        """(guard, errors) after check_final on a build with one object."""
        meta = {"name": "x", **({"namespace": namespace} if namespace else {})}
        built, errors = yaml.safe_dump({"apiVersion": "v1", "kind": kind, "metadata": meta}), []
        guard = kc.FluxNamespaces(self.chart, self.rendered)
        kc.check_final("s.yaml:dex", {}, built, errors, guard)
        return guard, errors

    def report(self, guard):
        errors, out = [], io.StringIO()
        with contextlib.redirect_stdout(out):
            guard.report(errors)
        return errors, out.getvalue()

    def test_namespaced_object_without_a_namespace_fails(self):
        for kind in ("ConfigMap", "SomeNewKind"):  # an unknown kind counts as namespaced
            with self.subTest(kind=kind):
                _, errors = self.run_check(kind)
                self.assertEqual(len(errors), 1)
                for text in ("s.yaml:dex: ", f"{kind}/x has no namespace", "ArgoCD puts it in auth", "CLUSTER_KINDS"):
                    self.assertIn(text, errors[0])

    def test_placed_and_cluster_scoped_objects_pass(self):
        for kind, ns in (("ConfigMap", "auth"), ("ClusterRole", None), ("WorkspaceKind", None),
                         ("ClusterServingRuntime", None), ("ClusterStorageContainer", None)):
            with self.subTest(kind=kind):
                guard, errors = self.run_check(kind, ns)
                self.assertEqual((errors, guard.checked), ([], 1))
                self.assertEqual(self.report(guard), ([], "kustomize_check: Flux namespace guard: 1 build(s) checked\n"))

    def test_module_that_is_not_ported_is_not_checked(self):
        for text in ("{name: dex, source: {type: kustomize}}", "{name: dex, source: {type: helm}, flux: {}}"):
            with self.subTest(text=text):
                self.module("dex", text)
                guard, errors = self.run_check("ConfigMap")
                self.assertEqual((errors, guard.checked), ([], 0))
                self.assertEqual(self.report(guard)[0], [])  # no ported kustomize module, so zero is fine

    def test_zero_builds_with_a_ported_module_fails(self):
        errors, out = self.report(kc.FluxNamespaces(self.chart, self.rendered))
        self.assertIn("0 build(s) checked", out)
        self.assertIn("no build of one was checked", errors[0])

    def test_workspacekind_is_cluster_scoped_upstream(self):
        crds = list((pathlib.Path(__file__).parent.parent / ".cache/upstream").glob("*/applications/workspaces/**/*workspacekinds.yaml"))
        if not crds:
            self.skipTest("no upstream cache")
        for f in crds:
            self.assertEqual(yaml.safe_load(f.read_text())["spec"]["scope"], "Cluster", f)

    def test_kserve_cluster_kinds_are_cluster_scoped_upstream(self):
        """#435: both kinds are in CLUSTER_KINDS only because their CRD says so at the pinned tag."""
        files = list((pathlib.Path(__file__).parent.parent / ".cache/upstream").glob("*/applications/kserve/kserve/**/*.yaml"))
        scopes = {}
        for f in files:
            if "CustomResourceDefinition" not in f.read_text():
                continue
            for d in yaml.safe_load_all(f.read_text()):
                if isinstance(d, dict) and d.get("kind") == "CustomResourceDefinition":
                    scopes.setdefault(d["spec"]["names"]["kind"], set()).add(d["spec"]["scope"])
        if not scopes:
            self.skipTest("no upstream cache")
        for kind in ("ClusterServingRuntime", "ClusterStorageContainer"):
            self.assertEqual(scopes.get(kind), {"Cluster"}, kind)
            self.assertIn(kind, kc.CLUSTER_KINDS)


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


GATEWAY_SA = "cluster.local/ns/istio-system/sa/istio-ingressgateway-service-account"


PATCHED = ["system:serviceaccount:ml-team:*"]


def registry_policy(users=None, extra=None):
    """Upstream's AuthorizationPolicy/model-registry-service; users adds the #173 `when` to rule 0,
    and extra is a third rule."""
    rule0 = {"from": [{"source": {"principals": [GATEWAY_SA]}}]}
    if users is not None:
        rule0["when"] = [{"key": "request.headers[kubeflow-userid]", "values": users}]
    rule1 = {"from": [{"source": {"namespaces": ["kubeflow"]}}],
             "when": [{"key": "request.headers[authorization]", "values": ["*"]},
                      {"key": "request.headers[kubeflow-userid]", "notValues": ["*"]}]}
    rules = [rule0, rule1] + ([extra] if extra is not None else [])
    return kc.yaml.safe_dump({"apiVersion": "security.istio.io/v1beta1", "kind": "AuthorizationPolicy",
                              "metadata": {"name": "model-registry-service", "namespace": "ml-team"},
                              "spec": {"action": "ALLOW", "rules": rules}})


class RegistryApi(unittest.TestCase):
    def run_check(self, built, ns="ml-team"):
        errors = []
        kc.check_registry_api("m.yaml:model-registry", built, ns, errors)
        return errors

    def test_patched_policy_passes(self):
        self.assertEqual(self.run_check(registry_policy(["system:serviceaccount:ml-team:*"])), [])

    def test_unpatched_upstream_rule_fails(self):
        errors = self.run_check(registry_policy())
        self.assertEqual(len(errors), 1)
        self.assertIn("AuthorizationPolicy/model-registry-service rule 0 admits every gateway user "
                      "(update keelson.translate.hub, #173)", errors[0])

    def test_other_namespace_fails(self):
        errors = self.run_check(registry_policy(["system:serviceaccount:ml-team:*", "system:serviceaccount:*"]))
        self.assertEqual(len(errors), 1)
        self.assertIn("rule 0 admits every gateway user", errors[0])

    def test_missing_policy_fails(self):
        errors = self.run_check(registry())
        self.assertEqual(errors, ["m.yaml:model-registry: no AuthorizationPolicy/model-registry-service in the build "
                                  "(update keelson.translate.hub, #173)"])

    def assert_rule2_fails(self, rule):
        errors = self.run_check(registry_policy(PATCHED, extra=rule))
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("rule 2 admits every gateway user", errors[0])
        rule = dict(rule, when=[{"key": "request.headers[kubeflow-userid]", "values": PATCHED}])
        self.assertEqual(self.run_check(registry_policy(PATCHED, extra=rule)), [])

    def test_rule_without_from_admits_the_gateway(self):
        self.assert_rule2_fails({"to": [{"operation": {"methods": ["GET"]}}]})

    def test_rule_with_empty_from_admits_the_gateway(self):
        self.assert_rule2_fails({"from": []})

    def test_wildcard_principal_admits_the_gateway(self):
        self.assert_rule2_fails({"from": [{"source": {"principals": ["*"]}}]})

    def test_istio_system_principal_prefix_admits_the_gateway(self):
        self.assert_rule2_fails({"from": [{"source": {"principals": ["cluster.local/ns/istio-system/sa/*"]}}]})

    def test_istio_system_namespace_admits_the_gateway(self):
        self.assert_rule2_fails({"from": [{"source": {"namespaces": ["istio-system"]}}]})

    def test_not_principals_admits_the_gateway(self):
        self.assert_rule2_fails({"from": [{"source": {"notPrincipals": ["cluster.local/ns/kubeflow/sa/x"]}}]})

    def test_not_namespaces_admits_the_gateway(self):
        self.assert_rule2_fails({"from": [{"source": {"notNamespaces": ["kubeflow"]}}]})

    def test_non_gateway_rule_is_ignored(self):
        rule = {"from": [{"source": {"principals": ["cluster.local/ns/kubeflow/sa/kserve-controller"],
                                     "namespaces": ["kubeflow"]}}]}
        self.assertEqual(self.run_check(registry_policy(PATCHED, extra=rule)), [])


def pvcs(*claims):
    """A build with a Service and the given PVCs, each (name, sync-options or None)."""
    docs = [{"apiVersion": "v1", "kind": "Service", "metadata": {"name": "model-registry-service"}}]
    for name, opts in claims:
        meta = {"name": name}
        if opts is not None:
            meta["annotations"] = {"argocd.argoproj.io/sync-options": opts}
        docs.append({"apiVersion": "v1", "kind": "PersistentVolumeClaim", "metadata": meta})
    return kc.yaml.safe_dump_all(docs)


class RegistryPvc(unittest.TestCase):
    BASE = pvcs(("metadata-postgres", None))

    def run_check(self, base, patched):
        errors = []
        kc.check_registry_pvc("m.yaml:model-registry", base, patched, errors)
        return errors

    def test_clean_patch_passes(self):
        self.assertEqual(self.run_check(self.BASE, pvcs(("metadata-postgres", "Prune=false,Delete=false"))), [])

    def test_option_order_and_spaces_do_not_matter(self):
        self.assertEqual(self.run_check(self.BASE, pvcs(("metadata-postgres", "Delete=false, Prune=false"))), [])

    def test_second_upstream_pvc_fails(self):
        base = pvcs(("metadata-postgres", None), ("other", None))
        errors = self.run_check(base, pvcs(("metadata-postgres", "Prune=false,Delete=false"), ("other", None)))
        self.assertEqual(len(errors), 1)
        self.assertIn("expected exactly ['metadata-postgres']", errors[0])

    def test_renamed_upstream_pvc_fails(self):
        errors = self.run_check(pvcs(("registry-db", None)), pvcs(("registry-db", None)))
        self.assertEqual(len(errors), 2)
        self.assertIn("expected exactly ['metadata-postgres']", errors[0])
        self.assertIn("no PersistentVolumeClaim/metadata-postgres", errors[1])

    def test_missing_annotation_fails(self):
        errors = self.run_check(self.BASE, self.BASE)
        self.assertEqual(len(errors), 1)
        self.assertIn("sync-options []", errors[0])

    def test_only_prune_false_fails(self):
        errors = self.run_check(self.BASE, pvcs(("metadata-postgres", "Prune=false")))
        self.assertEqual(len(errors), 1)
        self.assertIn("['Prune=false']", errors[0])

    DELETE = {"target": {"name": "^(model-registry-db|metadata-postgres)$"}, "patch": "$patch: delete\n"}
    PVC_PATCH = {"target": {"version": "v1", "kind": "PersistentVolumeClaim", "name": "metadata-postgres"}, "patch": ""}

    def test_external_db_without_pvc_patch_passes(self):
        errors = []
        kc.check_registry_pvc("m.yaml:model-registry", self.BASE, pvcs(), errors, [self.DELETE])
        self.assertEqual(errors, [])

    def test_external_db_with_pvc_patch_fails(self):
        errors = []
        kc.check_registry_pvc("m.yaml:model-registry", self.BASE, pvcs(), errors, [self.PVC_PATCH, self.DELETE])
        self.assertEqual(len(errors), 1)
        self.assertIn("rendered with an external database", errors[0])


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


def isvc_cm(ingress):
    raw = ingress if isinstance(ingress, str) else json.dumps(ingress)
    return yaml.safe_dump({"apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": "inferenceservice-config"},
                           "data": {"ingress": raw}})


KSERVE_UP = {"ingressGateway": "kubeflow/kubeflow-gateway", "ingressDomain": "example.com", "urlScheme": "http",
             "pathTemplate": "/serving/{{ .Namespace }}/{{ .Name }}"}


class KServeIngress(unittest.TestCase):
    """#164: a patched KServe ingress keeps upstream's keys and values, except ingressDomain and urlScheme."""

    def check(self, ingress, patched=None):
        errors = []
        self.ran = kc.check_kserve_ingress("m.yaml:kserve", isvc_cm(KSERVE_UP), patched or isvc_cm(ingress), errors)
        return errors

    def test_only_managed_keys_changed_passes(self):
        self.assertEqual(self.check(dict(KSERVE_UP, ingressDomain="kubeflow.example.com", urlScheme="https")), [])
        self.assertTrue(self.ran)

    def test_extra_key_fails(self):
        errors = self.check(dict(KSERVE_UP, ingressDomain="kubeflow.example.com", newKey=True))
        self.assertEqual(len(errors), 1)
        self.assertIn("extra ['newKey']", errors[0])

    def test_missing_key_fails(self):
        cfg = dict(KSERVE_UP, ingressDomain="kubeflow.example.com")
        del cfg["pathTemplate"]
        errors = self.check(cfg)
        self.assertEqual(len(errors), 1)
        self.assertIn("missing ['pathTemplate']", errors[0])

    def test_removed_ingress_key_fails(self):
        errors = self.check(None, isvc_cm(KSERVE_UP).replace("ingress:", "other:"))
        self.assertEqual((len(errors), self.ran), (1, False))
        self.assertIn("KServe ingress key removed", errors[0])

    def test_changed_unmanaged_key_fails(self):
        errors = self.check(dict(KSERVE_UP, ingressDomain="kubeflow.example.com", ingressGateway="kubeflow/other"))
        self.assertEqual(len(errors), 1)
        self.assertIn("'ingressGateway'", errors[0])

    def test_not_json_or_not_object_is_an_error(self):
        for bad in ("{not json", "[1, 2]"):
            errors = self.check(bad)
            self.assertEqual(len(errors), 1, bad)
            self.assertIn("update keelson.kserve.upstreamIngress", errors[0])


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


def obj(kind="CustomResourceDefinition", name="profiles.kubeflow.org", opts=None, api="apiextensions.k8s.io/v1"):
    ann = f", annotations: {{argocd.argoproj.io/sync-options: '{opts}'}}" if opts else ""
    return f"apiVersion: {api}\nkind: {kind}\nmetadata: {{name: {name}{ann}}}\n---\n"


PVC = obj("PersistentVolumeClaim", "mysql-pv-claim", api="v1")
NS = obj("Namespace", "kubeflow", api="v1")
KEEP_NS = {"target": {"version": "v1", "kind": "Namespace"},
           "patch": "# purpose: x\nmetadata:\n  annotations:\n    argocd.argoproj.io/sync-options: Prune=false\n"}
KEEP_CRD = {"target": {"group": "apiextensions.k8s.io", "version": "v1", "kind": "CustomResourceDefinition"},
            "patch": "# purpose: x\nmetadata:\n  annotations:\n    argocd.argoproj.io/sync-options: Prune=false\n"}


class Keep(unittest.TestCase):
    """Keep guard (#166, #289)."""

    def run_check(self, keep, base, final=None, patches=()):
        errors = []
        kc.check_keep("s.yaml:m", "m", keep, base, base if final is None else final, list(patches), errors)
        return errors

    def test_kind_without_keep_fails(self):
        self.assertEqual(self.run_check(set(), obj("ConfigMap", "c", api="v1") + obj()),
                         ["s.yaml:m: module m ships CustomResourceDefinition/profiles.kubeflow.org; "
                          "add crds to keep in modules/m.yaml (#166)"])
        self.assertIn("add pvcs to keep", self.run_check({"crds"}, obj() + PVC)[0])
        self.assertIn("add namespaces to keep", self.run_check(set(), NS)[0])  # #289

    def test_namespace_keep_patch_applied_passes(self):  # #289
        self.assertEqual(self.run_check({"namespaces"}, NS, obj("Namespace", "kubeflow", opts="Prune=false", api="v1"), [KEEP_NS]), [])
        errors = self.run_check({"namespaces"}, NS, NS, [KEEP_NS])
        self.assertEqual(len(errors), 1)
        self.assertIn("Namespace/kubeflow has no Prune=false", errors[0])

    def test_no_crd_or_pvc_or_no_module_file_passes(self):
        self.assertEqual(self.run_check(set(), obj("ConfigMap", "c", api="v1")) + self.run_check(None, obj()), [])

    def test_kept_kind_missing_from_build_fails(self):
        self.assertEqual(self.run_check({"crds", "pvcs"}, obj(), obj(opts="Prune=false"), [KEEP_CRD]),
                         ["s.yaml:m: modules/m.yaml keeps pvcs, but the build has none; remove it from keep (#166)"])

    def test_kept_kind_deleted_by_a_translation_passes(self):
        # #169 deletes the bundled metadata PVC; keep reads the unpatched build.
        self.assertEqual(self.run_check({"pvcs"}, PVC, obj("ConfigMap", "c", api="v1"), []), [])

    def test_keep_patch_applied_or_switched_off_passes(self):
        self.assertEqual(self.run_check({"crds"}, obj(), obj(opts="ServerSideApply=true, Prune=false"), [KEEP_CRD]), [])
        self.assertEqual(self.run_check({"crds"}, obj()), [])

    def test_later_patch_drops_annotation_fails(self):
        drop = {"target": {"kind": "CustomResourceDefinition"}, "patch": "# purpose: y\n- op: remove\n"}
        errors = self.run_check({"crds"}, obj(), obj(name="b.kubeflow.org") + obj(opts="Prune=false"), [KEEP_CRD, drop])
        self.assertEqual(len(errors), 1)
        self.assertIn("CustomResourceDefinition/b.kubeflow.org has no Prune=false", errors[0])

    def test_upstream_sync_options_fails_but_resource_policy_passes(self):
        errors = self.run_check({"crds"}, obj(opts="Replace=true"), obj(opts="Prune=false"), [KEEP_CRD])
        self.assertEqual(len(errors), 1)
        self.assertIn("upstream sets argocd.argoproj.io/sync-options on CustomResourceDefinition/", errors[0])
        # cert-manager and Istio CRDs carry helm.sh/resource-policy: keep; only sync-options counts.
        self.assertEqual(self.run_check({"crds"}, obj().replace("profiles.kubeflow.org", "c, annotations: {helm.sh/resource-policy: keep}")), [])

    def test_registry_keep_and_app_modules(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            chart = pathlib.Path(tmp)
            (chart / "modules").mkdir()
            (chart / "modules/pipelines.yaml").write_text("name: pipelines\nkeep: [crds, pvcs]\n")
            (chart / "modules/istio.yaml").write_text("name: istio\n")
            self.assertEqual((kc.registry_keep(chart, "pipelines"), kc.registry_keep(chart, "istio")), ({"crds", "pvcs"}, set()))
            self.assertIsNone(kc.registry_keep(chart, "nope"))
            (chart / "r.yaml").write_text(kc.yaml.safe_dump_all([
                {"kind": "Application", "metadata": {"name": "mlflow-a", "labels": {"keelson.io/module": "mlflow"}}},
                {"kind": "Application", "metadata": {"name": "dex"}}]))
            self.assertEqual(kc.app_modules(chart / "r.yaml"), {"r.yaml:mlflow-a": "mlflow", "r.yaml:dex": "dex"})


class BuildCache(unittest.TestCase):
    def test_same_build_runs_once(self):  # #166: scenarios share Applications
        calls, real = [], kc._build
        kc._build = lambda *a: calls.append(a) or (0, "out")
        try:
            for p, ns in (([{"patch": "x", "target": {"kind": "C"}}], None), ([{"target": {"kind": "C"}, "patch": "x"}], None),
                          ([], None), ([], "ml-team")):
                self.assertEqual(kc.build(pathlib.Path("/t"), "a", p, ns), (0, "out"))
            self.assertEqual(len(calls), 3)
        finally:
            kc._build = real
            kc.BUILDS.clear()
def kserve_build(version="latest", controller="kserve/kserve-controller:v0.21.0", ingress="{}",
                 image="kserve/art-explainer", explainers=None, configmap=True, extra=None):
    """A minimal kserve build: the controller Deployment and ConfigMap/inferenceservice-config (#223)."""
    data = {"ingress": ingress, "_example": "art-explainer latest",
            "explainers": explainers or '{"art": {"image" : "%s", "defaultImageVersion": "%s"}}' % (image, version)}
    data.update(extra or {})
    if explainers is False:
        del data["explainers"]
    docs = [{"kind": "ConfigMap", "metadata": {"name": "inferenceservice-config"}, "data": data}] if configmap else []
    if controller:
        docs.append({"kind": "Deployment", "metadata": {"name": "kserve-controller-manager"},
                     "spec": {"template": {"spec": {"containers": [{"name": "manager", "image": controller}]}}}})
    return yaml.safe_dump_all(docs)


class KserveArt(unittest.TestCase):
    """KServe ART guard (#223). Each case: (unpatched kwargs, patched kwargs, expected error text)."""

    V22 = "kserve/kserve-controller:v0.22.0"
    CASES = {
        "upstream explainers change": ({"version": "v0.22.0"}, {}, "upstream explainers is"),
        "upstream adds an explainer": ({"explainers": '{"art": {"image": "kserve/art-explainer", '
                                                      '"defaultImageVersion": "latest"}, "x": {}}'}, {}, "upstream explainers is"),
        "tag is not the controller tag": ({}, {"version": "v0.20.0"}, "must equal the kserve-controller tag"),
        "controller bump without a patch update": ({"controller": V22}, {"controller": V22},
                                                   "must equal the kserve-controller tag"),
        "other repository": ({}, {"image": "ghcr.io/x/art-explainer"}, "must equal the kserve-controller tag"),
        "another key differs": ({}, {"extra": {"logger": "{1}"}}, "key logger differs"),
        "latest left in a key KServe reads": ({"ingress": "kserve/art-explainer:latest"},
                                              {"ingress": "kserve/art-explainer:latest"}, "key ingress still names"),
        "controller image missing": ({}, {"controller": None}, "no kserve/kserve-controller: image"),
        "ConfigMap missing": ({"configmap": False}, {}, "no JSON explainers"),
        "explainers key missing": ({}, {"explainers": False}, "no JSON explainers"),
        "explainers not JSON": ({}, {"explainers": "{nope"}, "no JSON explainers"),
    }

    def run_check(self, base, patched):
        errors = []
        kc.check_kserve_art("m.yaml:kserve", kserve_build(**base), kserve_build(**{"version": "v0.21.0", **patched}), errors)
        return errors

    def test_clean_patch_passes(self):
        self.assertEqual(self.run_check({}, {}), [])

    def test_ingress_change_is_left_to_the_ingress_guard(self):
        self.assertEqual(self.run_check({}, {"ingress": '{"ingressDomain": "kubeflow.test"}'}), [])

    def test_each_case_fails_once(self):
        for name, (base, patched, want) in self.CASES.items():
            with self.subTest(name):
                errors = self.run_check(base, patched)
                self.assertEqual(len(errors), 1, errors)
                self.assertIn(want, errors[0])


def _app(name, repo, rev, path="common/x"):
    src = {"repoURL": repo, "targetRevision": rev}
    if repo.startswith("ghcr.io"):
        src.update(chart="mlflow")
    else:
        src.update(path=path)
    return {"apiVersion": "argoproj.io/v1alpha1", "kind": "Application", "metadata": {"name": name},
            "spec": {"source": src}}


class StaleRender(unittest.TestCase):
    """#283: kustomize-check stops on a render made at another upstream tag."""
    OLD, NEW = "https://github.com/kubeflow/manifests", "https://github.com/kubeflow/community-distribution"

    def write(self, files):
        import tempfile
        d = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(__import__("shutil").rmtree, d)
        for name, apps in files.items():
            (d / name).write_text(yaml.safe_dump_all(apps))
        return d

    def test_render_at_pinned_tag_passes(self):
        d = self.write({"a.yaml": [_app("dex", self.OLD, "26.10.0"), {"kind": "ConfigMap"}],
                        "b.yaml": [_app("istio", self.NEW, "26.10.0")]})
        self.assertEqual(kc.stale_render(d, "26.10.0"), [])

    def test_render_at_old_tag_fails_and_names_the_source(self):
        d = self.write({"a.yaml": [_app("dex", self.OLD, "26.10.0")], "b.yaml": [_app("istio", self.OLD, "26.03.1")]})
        errors = kc.stale_render(d, "26.10.0")
        self.assertEqual(len(errors), 1)
        self.assertIn("rendered at 26.03.1, upstream.manifestsRef is 26.10.0", errors[0])
        self.assertIn("b.yaml:istio", errors[0])
        self.assertIn("make clean golden-check", errors[0])

    def test_new_upstream_name_is_checked_too(self):
        d = self.write({"a.yaml": [_app("istio", self.NEW, "26.03.1")]})
        self.assertEqual(len(kc.stale_render(d, "26.10.0")), 1)

    def test_third_party_chart_is_ignored(self):
        d = self.write({"a.yaml": [_app("mlflow", "ghcr.io/mlflow/charts", "1.2.3"), _app("dex", self.OLD, "26.10.0")]})
        self.assertEqual(kc.stale_render(d, "26.10.0"), [])

    def test_empty_or_missing_render_fails(self):
        d = self.write({})
        self.assertIn("no rendered scenarios", kc.stale_render(d, "26.10.0")[0])
        self.assertIn("no rendered scenarios", kc.stale_render(d / "missing", "26.10.0")[0])

    def test_upstream_urls_match_check_rules(self):
        import check_rules
        self.assertEqual(set(kc.UPSTREAM_REPO_URLS), set(check_rules.UPSTREAM_REPOS))

    def test_one_error_per_stale_tag(self):
        d = self.write({"a.yaml": [_app("dex", self.OLD, "26.03.1"), _app("istio", self.OLD, "26.03.0"),
                                   _app("katib", self.OLD, "26.03.1")]})
        errors = kc.stale_render(d, "26.10.0")
        self.assertEqual(len(errors), 2)
        self.assertIn("(2 source(s), first a.yaml:dex)", errors[1])


class FluxScenarios(unittest.TestCase):
    """#381: a Flux scenario is skipped only when it names an ArgoCD twin."""
    FLUX = {"apiVersion": "kustomize.toolkit.fluxcd.io/v1", "kind": "Kustomization", "metadata": {"name": "dex"}}

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.rendered, self.golden = pathlib.Path(tmp.name) / "render", pathlib.Path(tmp.name) / "golden"
        self.rendered.mkdir()
        self.scenario("argo", [_app("dex", "https://github.com/kubeflow/manifests", "26.10.0")])

    def scenario(self, name, docs, twin=None, values="{}"):
        d = self.golden / name
        d.mkdir(parents=True)
        text = yaml.safe_dump_all(docs)
        (self.rendered / f"{name}.yaml").write_text(text)
        (d / "expected.yaml").write_text(text)
        (d / "values.yaml").write_text(values)
        if twin is not None:
            (d / "twin").write_text(twin + "\n")

    def check(self):
        return kc.flux_scenarios(self.rendered, self.golden)

    def assertFails(self, text):
        errors, skipped = self.check()
        self.assertEqual((len(errors), skipped), (1, {}), errors)
        self.assertIn(text, errors[0])

    def test_argocd_scenarios_pass(self):
        self.scenario("component", [{"kind": "ConfigMap"}], values="component: profiles")
        self.assertEqual(self.check(), ([], {}))
        self.assertEqual(kc.built_scenarios(self.rendered), {"argo.yaml"})

    def test_flux_kind_without_twin_fails(self):
        self.scenario("flux", [self.FLUX])
        self.assertFails("flux.yaml: renders Flux Kustomization/dex")

    def test_every_flux_group_without_golden_directory_fails(self):
        for api in ("helm.toolkit.fluxcd.io/v2", "source.toolkit.fluxcd.io/v1"):
            with self.subTest(api=api):
                (self.rendered / "gone.yaml").write_text(yaml.safe_dump({**self.FLUX, "apiVersion": api}))
                self.assertFails("gone.yaml: renders Flux")

    def test_other_kustomization_group_passes(self):
        self.scenario("other", [{**self.FLUX, "apiVersion": "kustomize.config.k8s.io/v1beta1"}])
        self.assertEqual(self.check(), ([], {}))

    def test_engine_flux_without_twin_fails(self):
        self.scenario("flux", [{"kind": "ConfigMap"}], values="gitops: {engine: flux}")
        self.assertFails("flux.yaml: values set gitops.engine: flux")

    def test_valid_twin_is_skipped_and_counted(self):
        self.scenario("flux", [self.FLUX], twin="argo", values="gitops: {engine: flux}")
        errors, skipped = self.check()
        self.assertEqual((errors, skipped), ([], {"flux": "argo"}))
        built = kc.built_scenarios(self.rendered)
        self.assertEqual(built, {"argo.yaml"})
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            kc.report_scenarios("t", len(built), skipped)
        self.assertEqual(out.getvalue(), "skipped flux: covered by twin argo\nt: 1 scenario(s) built, 1 skipped\n")

    def test_missing_or_empty_twin_fails(self):
        for twin in ("nope", ""):
            with self.subTest(twin=twin):
                self.scenario("flux" + twin, [self.FLUX], twin=twin)
                self.assertFails(f"twin names '{twin}'")
                (self.rendered / f"flux{twin}.yaml").unlink()

    def test_twin_that_is_a_flux_scenario_fails(self):
        self.scenario("flux", [self.FLUX], twin="flux")
        self.assertFails("which is a Flux scenario too")

    def test_twin_without_an_application_fails(self):
        self.scenario("component", [{"kind": "ConfigMap"}], values="component: profiles")
        self.scenario("flux", [self.FLUX], twin="component")
        self.assertFails("holds no ArgoCD Application")

    def test_twin_file_does_not_hide_an_application(self):
        self.scenario("flux", [_app("istio", "https://github.com/kubeflow/manifests", "26.10.0")], twin="argo")
        self.assertFails("renders ArgoCD Application istio")

    def run_main(self):
        cache = self.rendered.parent / "cache"
        (cache / "26.10.0").mkdir(parents=True)
        argv = ["kc", "--rendered", str(self.rendered), "--golden", str(self.golden), "--cache", str(cache)]
        with mock.patch.object(sys, "argv", argv), self.assertRaises(SystemExit) as e:
            kc.main()
        return str(e.exception)

    def test_main_stops_on_flux_before_any_build(self):
        self.scenario("flux", [self.FLUX])
        self.assertIn("flux.yaml: renders Flux Kustomization/dex", self.run_main())

    def test_main_fails_when_nothing_is_built(self):
        self.scenario("flux", [self.FLUX], twin="argo")
        (self.rendered / "argo.yaml").unlink()
        self.assertIn("no scenario to build", self.run_main())

    def test_main_prints_the_scenario_counts(self):
        self.scenario("flux", [self.FLUX], twin="argo")
        failed, out = subprocess.CompletedProcess([], 1, "", "not built"), io.StringIO()
        with mock.patch.multiple(kc, check_version=mock.DEFAULT, check_restated=mock.Mock(return_value=[]),
                                 check_upstream_refs=mock.Mock(return_value=[]), build=mock.Mock(return_value=(1, "not built"))), \
                mock.patch.object(kc.kustomize_run, "build", return_value=failed), contextlib.redirect_stdout(out):
            self.assertEqual(self.run_main(), "1")
        self.assertIn("skipped flux: covered by twin argo\nkustomize_check: 1 scenario(s) built, 1 skipped\n", out.getvalue())

    def test_main_runs_the_flux_namespace_guard_on_plain_sources(self):  # #400
        """An Application with no patches, ignore rules or namespace is built only in the plain source loop."""
        app = _app("dex", "https://github.com/kubeflow/manifests", "26.10.0")
        app["spec"]["destination"] = {"namespace": "auth"}
        self.scenario("argo2", [app])
        self.assertEqual(list(kc.checked_apps(self.rendered)), [])
        failed = subprocess.CompletedProcess([], 1, "", "not built")
        for built, count, want in (("kind: ConfigMap\nmetadata: {name: x}\n", 1, "dex: ConfigMap/x has no namespace; ArgoCD puts it in"),
                                   (None, 0, "Flux namespace guard (#389): ")):
            with self.subTest(want=want):
                out = io.StringIO()
                shutil.rmtree(self.rendered.parent / "cache", ignore_errors=True)
                with mock.patch.multiple(kc, check_version=mock.DEFAULT, check_restated=mock.Mock(return_value=[]),
                                         check_upstream_refs=mock.Mock(return_value=[]), check_dashboard_menu=mock.Mock(return_value=[]),
                                         check_registry_pointers=mock.Mock(return_value=(1, 1)),
                                         build=mock.Mock(return_value=(0, built) if built else (1, "not built"))), \
                        mock.patch.object(kc.kustomize_run, "build", return_value=failed), contextlib.redirect_stdout(out):
                    self.assertEqual(self.run_main(), "1")
                self.assertIn(f"kustomize_check: Flux namespace guard: {count} build(s) checked\n", out.getvalue())
                self.assertRegex(out.getvalue(), "(?m)^FAIL .*" + re.escape(want))

    def test_main_runs_the_pointer_guard_and_reports_its_errors(self):  # #390
        seen, out = [], io.StringIO()

        def guard(chart, build_path, errors):
            seen.append((chart, build_path("some/path")))
            errors.append("pointer guard ran")
            return 7, 3
        with mock.patch.multiple(kc, check_version=mock.DEFAULT, check_restated=mock.Mock(return_value=[]),
                                 check_upstream_refs=mock.Mock(return_value=[]), build=mock.Mock(return_value=(1, "not built")),
                                 check_registry_pointers=guard), \
                mock.patch.object(kc.kustomize_run, "build", return_value=subprocess.CompletedProcess([], 1, "", "not built")), \
                contextlib.redirect_stdout(out):
            self.assertEqual(self.run_main(), "1")
        self.assertEqual(seen, [(pathlib.Path("charts/keelson"), (1, "not built"))])
        self.assertIn("kustomize_check: 7 ignore pointer(s) checked in 3 build(s)\n", out.getvalue())
        self.assertIn("FAIL pointer guard ran\n", out.getvalue())


if __name__ == "__main__":
    unittest.main()
