"""Unit tests for the restated-file and upstream-name guards in hack/kustomize_check.py. Run: python3 -m unittest hack/test_kustomize_check_restated.py"""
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


if __name__ == "__main__":
    unittest.main()
