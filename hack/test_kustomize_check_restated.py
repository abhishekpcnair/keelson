"""Unit tests for the restated-file, upstream-name and dashboard menu guards in hack/kustomize_check.py. Run: python3 -m unittest hack/test_kustomize_check_restated.py"""
import json
import pathlib
import sys
import tempfile
import unittest

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import kustomize_check  # noqa: E402

OURS = "restated/labels.yaml"
THEIRS = "up/labels.yaml"
UPSTREAM = 'a: "1"\nb: "2"\n'


class CheckRestated(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = pathlib.Path(self.tmp.name)
        self.chart, self.upstream = root / "chart", root / "26.10.0"
        (self.chart / "restated").mkdir(parents=True)
        (self.upstream / "up").mkdir(parents=True)
        (self.upstream / THEIRS).write_text(UPSTREAM)
        self._restated = kustomize_check.RESTATED
        kustomize_check.RESTATED = {OURS: THEIRS}

    def tearDown(self):
        kustomize_check.RESTATED = self._restated
        self.tmp.cleanup()

    def check(self, ours):
        (self.chart / OURS).write_text(ours)
        return kustomize_check.check_restated(self.chart, self.upstream)

    def test_equal_passes_with_comments_and_order(self):
        self.assertEqual(self.check('# purpose: x\nb: "2"\na: "1"\n'), [])

    def test_changed_value_fails(self):
        self.assertIn("drift", self.check('a: "1"\nb: "3"\n')[0])

    def test_label_added_upstream_fails(self):
        self.assertIn("drift", self.check('a: "1"\n')[0])

    def test_label_removed_upstream_fails(self):
        self.assertIn("drift", self.check('a: "1"\nb: "2"\nc: "3"\n')[0])

    def test_upstream_file_missing_fails(self):
        (self.upstream / THEIRS).unlink()
        self.assertIn("missing", self.check(UPSTREAM)[0])

    def test_nested_list_drift_names_path(self):
        # #216: the drift message used set(items()), which raised on list values.
        (self.upstream / THEIRS).write_text("a: [{x: 1}, {x: 2}]\n")
        msg = self.check("a: [{x: 1}, {x: 3}]\n")[0]
        self.assertIn("drift", msg)
        self.assertIn("a[1].x", msg)


KFP_UPSTREAM = {"DBConfig": {"DBName": "mlpipeline", "ExtraParams": {}},
                "ObjectStoreConfig": {"AccessKey": "minio", "SecretAccessKey": "minio123", "BucketName": "mlpipeline"},
                "CacheEnabled": "true", "CACHE_IMAGE": "example.invalid/alpine:1@sha256:0"}
KFP_OURS = 'DBConfig: {DBName: mlpipeline, ExtraParams: {}}\nObjectStoreConfig: {BucketName: mlpipeline}\nCacheEnabled: "true"\n'


def kfp_built(app_version="2.18.0", api_env=("OBJECTSTORECONFIG_ACCESSKEY", "OBJECTSTORECONFIG_SECRETACCESSKEY"),
              cache_ref=("pipeline-install-config", "cacheImage"), api_extra=None, api_literal=()):
    api = {"name": "ml-pipeline-api-server",
           "env": [{"name": n, "value": "minio"} if n in api_literal else
                   {"name": n, "valueFrom": {"secretKeyRef": {"name": "s", "key": "k"}}} for n in api_env],
           **(api_extra or {})}
    cache_env = [{"name": "CACHE_IMAGE", "valueFrom": {"configMapKeyRef": {"name": cache_ref[0], "key": cache_ref[1]}}}]
    data = {"appVersion": app_version} if app_version else {}
    docs = [{"kind": "ConfigMap", "metadata": {"name": "pipeline-install-config"}, "data": data},
            {"kind": "Deployment", "metadata": {"name": "ml-pipeline"}, "spec": {"template": {"spec": {"containers": [api]}}}},
            {"kind": "Deployment", "metadata": {"name": "cache-server"},
             "spec": {"template": {"spec": {"containers": [{"name": "server", "env": cache_env}]}}}}]
    return yaml.safe_dump_all(docs)


class CheckRestatedKfp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = pathlib.Path(self.tmp.name)
        self.chart, self.upstream = root / "chart", root / "26.10.0"
        (self.chart / "restated").mkdir(parents=True)
        self.ref = self.upstream / ".kfp/2.18.0" / kustomize_check.KFP_CONFIG_JSON
        self.ref.parent.mkdir(parents=True)
        self.ref.write_text(json.dumps(KFP_UPSTREAM))

    def tearDown(self):
        self.tmp.cleanup()

    def check(self, ours=KFP_OURS, **built):
        (self.chart / kustomize_check.RESTATED_KFP).write_text(ours)
        return kustomize_check.check_restated_kfp(self.chart, self.upstream, kfp_built(**built))

    def test_equal_passes(self):
        self.assertEqual(self.check(), [])

    def test_left_out_keys_differ_passes(self):
        self.ref.write_text(json.dumps({**KFP_UPSTREAM, "CACHE_IMAGE": "other",
                                        "ObjectStoreConfig": {"AccessKey": "a", "SecretAccessKey": "b", "BucketName": "mlpipeline"}}))
        self.assertEqual(self.check(), [])

    def test_key_added_upstream_fails(self):
        self.ref.write_text(json.dumps({**KFP_UPSTREAM, "NewKey": "x"}))
        self.assertIn("drift", self.check()[0])

    def test_changed_value_fails(self):
        self.assertIn("drift", self.check(KFP_OURS.replace('"true"', '"false"'))[0])

    def test_left_out_key_in_ours_fails(self):
        self.assertIn("must be left out", self.check(KFP_OURS + "CACHE_IMAGE: x\n")[0])

    def test_left_out_key_gone_upstream_fails(self):
        self.ref.write_text(json.dumps({k: v for k, v in KFP_UPSTREAM.items() if k != "CACHE_IMAGE"}))
        self.assertIn("no longer in upstream", self.check()[0])

    def test_app_version_missing_fails(self):
        self.assertIn("no appVersion", self.check(app_version=None)[0])

    def test_reference_missing_fails(self):
        self.ref.unlink()
        self.assertIn("missing or empty", self.check()[0])

    def test_reference_empty_fails(self):
        self.ref.write_text("\n")
        self.assertIn("missing or empty", self.check()[0])

    def test_reference_for_other_app_version_fails(self):
        self.assertIn("missing or empty", self.check(app_version="2.19.0")[0])

    def test_object_store_env_missing_fails(self):
        self.assertIn("no OBJECTSTORECONFIG_SECRETACCESSKEY from a Secret",
                      self.check(api_env=("OBJECTSTORECONFIG_ACCESSKEY",))[0])

    def test_object_store_env_as_literal_value_fails(self):
        self.assertIn("no OBJECTSTORECONFIG_ACCESSKEY from a Secret",
                      self.check(api_literal=("OBJECTSTORECONFIG_ACCESSKEY",))[0])

    def test_reference_for_other_app_version_names_both(self):
        msg = self.check(app_version="2.19.0")[0]
        self.assertIn("2.19.0", msg)
        self.assertIn(".kfp has: 2.18.0", msg)

    def test_cache_image_not_from_configmap_fails(self):
        self.assertIn("does not set it from pipeline-install-config/cacheImage",
                      self.check(cache_ref=("pipeline-install-config", "other"))[0])

    def test_api_server_args_fails(self):
        self.assertIn("command or args", self.check(api_extra={"args": ["--config=/etc"]})[0])

    def test_api_server_config_mount_fails(self):
        self.assertIn("already mounts /config",
                      self.check(api_extra={"volumeMounts": [{"name": "c", "mountPath": "/config"}]})[0])


HOSTS = ["./*", "kubeflow/*", "istio-system/*"]


def sidecar(name, ns, spec):
    return {"apiVersion": "networking.istio.io/v1", "kind": "Sidecar", "metadata": {"name": name, "namespace": ns},
            "spec": spec}


def deployment(name, labels, sa):
    return {"kind": "Deployment", "metadata": {"name": name, "namespace": "kubeflow"},
            "spec": {"template": {"metadata": {"labels": labels}, "spec": {"serviceAccountName": sa}}}}


ML_PIPELINE_LABELS = {"app": "ml-pipeline", "app.kubernetes.io/component": "ml-pipeline",
                      "app.kubernetes.io/name": "kubeflow-pipelines", "application-crd-id": "kubeflow-pipelines"}


class CheckSidecarEgress(unittest.TestCase):
    """#220 amendment 25: the root Sidecar guard, (a) to (d)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.chart = pathlib.Path(self.tmp.name)
        (self.chart / "restated").mkdir()
        (self.chart / kustomize_check.RESTATED_SIDECAR).write_text("# purpose: x\nhosts:\n" + "".join(
            f'  - "{h}"\n' for h in HOSTS))
        self.root = sidecar("default", "istio-system", {"egress": [{"hosts": list(HOSTS)}]})
        self.ui = sidecar("ml-pipeline-ui-exception", "kubeflow",
                          {"workloadSelector": {"labels": {"app": "ml-pipeline-ui"}}, "egress": [{"hosts": ["*/*"]}]})
        self.kfp = [deployment("ml-pipeline", ML_PIPELINE_LABELS, "ml-pipeline"),
                    deployment("ml-pipeline-ui", {"app": "ml-pipeline-ui"}, "ml-pipeline-ui")]

    def tearDown(self):
        self.tmp.cleanup()

    def check(self, istio=None, kfp=None):
        istio = [self.root, self.ui] if istio is None else istio
        return kustomize_check.check_sidecar_egress(self.chart, yaml.safe_dump_all(istio),
                                                    yaml.safe_dump_all(self.kfp if kfp is None else kfp), "istio/path")

    def test_upstream_shape_passes(self):
        self.assertEqual(self.check(), [])

    def test_restated_missing_fails(self):
        (self.chart / kustomize_check.RESTATED_SIDECAR).unlink()
        self.assertIn("missing or has no hosts", self.check()[0])

    def test_a_root_default_gone_fails(self):
        self.assertIn("may no longer be needed", self.check(istio=[self.ui])[0])

    def test_a_root_default_with_selector_fails(self):
        self.root["spec"]["workloadSelector"] = {"labels": {"app": "x"}}
        self.assertIn("may no longer be needed", self.check()[0])

    def test_b_changed_host_fails(self):
        self.root["spec"]["egress"][0]["hosts"][1] = "kubeflow-other/*"
        self.assertIn("drift", self.check()[0])

    def test_b_second_egress_entry_fails(self):
        self.root["spec"]["egress"].append({"hosts": ["x/*"]})
        self.assertIn("drift", self.check()[0])

    def test_b_other_spec_field_fails(self):
        self.root["spec"]["outboundTrafficPolicy"] = {"mode": "REGISTRY_ONLY"}
        self.assertIn("drift", self.check()[0])

    def test_c_upstream_sidecar_selects_ml_pipeline_fails(self):
        extra = sidecar("ml-pipeline-exception", "kubeflow",
                        {"workloadSelector": {"labels": {"app": "ml-pipeline"}}, "egress": [{"hosts": ["*/*"]}]})
        self.assertIn("selects Deployment ml-pipeline", self.check(kfp=self.kfp + [extra])[0])

    def test_c_upstream_sidecar_selects_other_ml_pipeline_label_fails(self):
        extra = sidecar("x", "kubeflow", {"workloadSelector": {"labels": {"app.kubernetes.io/component": "ml-pipeline"}}})
        self.assertIn("selects Deployment ml-pipeline", self.check(kfp=self.kfp + [extra])[0])

    def test_c_upstream_sidecar_selects_unrelated_label_passes(self):
        extra = sidecar("x", "kubeflow", {"workloadSelector": {"labels": {"app.kubernetes.io/name": "kubeflow-pipelines",
                                                                          "app": "ml-pipeline-ui"}}})
        self.assertEqual(self.check(kfp=self.kfp + [extra]), [])

    def test_c_namespace_wide_sidecar_in_kubeflow_fails(self):
        extra = sidecar("default", "kubeflow", {"egress": [{"hosts": ["./*"]}]})
        self.assertIn("without a workloadSelector", self.check(istio=[self.root, self.ui, extra])[0])

    def test_d_deployment_missing_fails(self):
        self.assertIn("Deployment ml-pipeline not found", self.check(kfp=self.kfp[1:])[0])

    def test_d_label_changed_fails(self):
        self.kfp[0] = deployment("ml-pipeline", {"app": "ml-pipeline-api"}, "ml-pipeline")
        self.assertIn("Deployment ml-pipeline", self.check()[0])

    def test_d_service_account_changed_fails(self):
        self.kfp[0] = deployment("ml-pipeline", {"app": "ml-pipeline"}, "kfp-api")
        self.assertIn("Deployment ml-pipeline", self.check()[0])

    def test_d_other_pod_template_with_label_fails(self):
        self.assertIn("Deployment/other also has pod label app: ml-pipeline",
                      self.check(kfp=self.kfp + [deployment("other", {"app": "ml-pipeline"}, "x")])[0])


class CheckUpstreamRefs(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.upstream = pathlib.Path(self.tmp.name) / "26.10.0"
        (self.upstream / "overlay").mkdir(parents=True)
        self._refs = kustomize_check.UPSTREAM_REFS
        kustomize_check.UPSTREAM_REFS = {("overlay", "ClusterIssuer", "issuer-a"): "templates/x.yaml"}

    def tearDown(self):
        kustomize_check.UPSTREAM_REFS = self._refs
        self.tmp.cleanup()

    def check(self, text):
        (self.upstream / "overlay/issuer.yaml").write_text(text)
        return kustomize_check.check_upstream_refs(self.upstream)

    def test_present_passes(self):
        self.assertEqual(self.check("kind: ClusterIssuer\nmetadata: {name: issuer-a}\n"), [])

    def test_renamed_fails(self):
        self.assertIn("ClusterIssuer/issuer-a", self.check("kind: ClusterIssuer\nmetadata: {name: issuer-b}\n")[0])

    def test_directory_missing_fails(self):
        kustomize_check.UPSTREAM_REFS = {("gone", "ClusterIssuer", "issuer-a"): "templates/x.yaml"}
        self.assertIn("not in gone", kustomize_check.check_upstream_refs(self.upstream)[0])


DASH_LINKS = {"menuLinks": [{"type": "item", "link": "/workspaces/", "text": "Workspaces"},
                            {"type": "item", "link": "/katib/", "text": "Katib"},
                            {"type": "section", "items": [{"type": "item", "link": "/pipeline/#/runs", "text": "Runs"}]}],
              "externalLinks": [], "documentationItems": [{"link": "https://www.kubeflow.org/", "text": "Kubeflow"}],
              "quickLinks": [{"link": "/workspaces/", "text": "Open Workspaces"}]}
OWNERS = {"/workspaces/": "workspaces", "/katib/": "katib", "/pipeline/": "pipelines"}


class CheckDashboardMenu(unittest.TestCase):
    """#216: the re-stated dashboard `links` guard and the menu owner guard."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.chart = pathlib.Path(self.tmp.name)
        for d in ("restated", "templates", "modules"):
            (self.chart / d).mkdir()
        for m in OWNERS.values():
            (self.chart / f"modules/{m}.yaml").write_text(f"name: {m}\n")
        text = json.dumps(DASH_LINKS, indent=2, sort_keys=True)   # other key order and indent than the build
        (self.chart / kustomize_check.RESTATED_DASHBOARD).write_text(
            "# purpose: x\nlinks: |-\n" + "".join(f"  {line}\n" for line in text.splitlines()))
        self.owners(OWNERS)
        self.links = json.loads(json.dumps(DASH_LINKS))   # the build's copy; tests change it

    def tearDown(self):
        self.tmp.cleanup()

    def owners(self, owners):
        (self.chart / kustomize_check.DASHBOARD_TEMPLATE).write_text('{{- define "keelson.dashboard.menuOwners" -}}\n'
            + "".join(f"{p}: {m}\n" for p, m in owners.items()) + "{{- end -}}\n")

    def check(self, name="dashboard-config", key="links"):
        cm = {"kind": "ConfigMap", "metadata": {"name": name}, "data": {key: json.dumps(self.links, indent=4)}}
        return kustomize_check.check_dashboard_menu(self.chart, yaml.safe_dump_all([cm]), "dash/path")

    def test_upstream_shape_passes_ignoring_key_order(self):
        self.assertEqual(self.check(), [])

    def test_changed_menu_entry_fails(self):
        self.links["menuLinks"][1]["text"] = "Katib UI"
        self.assertIn("drift from data.links of ConfigMap dashboard-config in dash/path: ['menuLinks[1].text']",
                      self.check()[0])

    def test_configmap_or_key_missing_fails(self):
        self.assertIn("found 0 ConfigMap(s)", self.check(name="other")[0])
        self.assertIn("with data key links", self.check(key="other")[0])
        cm = {"kind": "ConfigMap", "metadata": {"name": "dashboard-config"}, "data": {"links": json.dumps(self.links)}}
        self.assertIn("found 2 ConfigMap(s)",
                      kustomize_check.check_dashboard_menu(self.chart, yaml.safe_dump_all([cm, cm]), "dash/path")[0])

    def test_restated_missing_fails(self):
        (self.chart / kustomize_check.RESTATED_DASHBOARD).unlink()
        self.assertIn("missing", self.check()[0])

    def test_link_without_owner_fails(self):
        self.links["menuLinks"][2]["items"].append({"type": "item", "link": "/trainer/", "text": "Trainer"})
        self.assertIn("/trainer/ in dash/path has no prefix", self.check()[-1])

    def test_link_without_leading_slash_needs_owner(self):
        self.links["quickLinks"].append({"link": "katib/", "text": "Katib"})
        self.links["quickLinks"].append({"link": "https://example.com/katib/", "text": "Absolute"})
        self.assertIn("katib/ in dash/path has no prefix", self.check()[-1])
        self.assertEqual(len([e for e in self.check() if "has no prefix" in e]), 1)

    def test_owner_names_unknown_module_fails(self):
        self.owners({**OWNERS, "/katib/": "katib-ui"})
        self.assertIn("names module katib-ui, which is not in modules/", self.check()[0])

    def test_unused_owner_prefix_fails(self):
        self.owners({**OWNERS, "/model-registry/": "workspaces"})
        self.assertIn("/model-registry/ matches no upstream menu link", self.check()[0])


if __name__ == "__main__":
    unittest.main()
