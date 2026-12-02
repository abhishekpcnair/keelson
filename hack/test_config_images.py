"""Unit tests for hack/config_images.py. Run: python3 -m unittest hack/test_config_images.py"""
import copy
import json
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import config_images as c  # noqa: E402

SI, AGENT, ROUTER = "kserve/storage-initializer:v0.21.0", "kserve/agent:v0.21.0", "kserve/router:v0.21.0"
ART = "kserve/art-explainer:v0.21.0"
CSC = {"apiVersion": "serving.kserve.io/v1alpha1", "kind": "ClusterStorageContainer", "metadata": {"name": "default"},
       "spec": {"container": {"name": "storage-initializer", "image": SI}}}
DATA = {
    "storageInitializer": {"image": SI, "memoryRequest": "100Mi"},
    "localModel": {"enabled": False, "defaultJobImage": SI},
    "agent": {"image": AGENT}, "batcher": {"image": AGENT}, "logger": {"image": AGENT, "defaultUrl": "http://default-broker"},
    "router": {"image": ROUTER, "imagePullPolicy": "IfNotPresent"},
    "explainers": {"art": {"image": "kserve/art-explainer", "defaultImageVersion": "v0.21.0"}},  # after #223
    "kernelcache": {"enabled": False, "mcvImage": "kserve/kserve-mcv:v0.21.0-minimal"},
    "ingress": {"kserveIngressGateway": "kserve/kserve-ingress-gateway"},
}
DEPLOY = {"kind": "Deployment", "metadata": {"name": "ctl"},
          "spec": {"template": {"spec": {"containers": [{"name": "m", "image": "kserve/kserve-controller:v0.21.0"}]}}}}
CRD = {"kind": "CustomResourceDefinition", "metadata": {"name": "x"}, "spec": {"default": {"image": "a/b:1"}}}


def build(edit=None, csc=CSC, extra=()):
    data = copy.deepcopy(DATA)
    if edit:
        edit(data)
    cm = {"kind": "ConfigMap", "metadata": {"name": "inferenceservice-config"},
          "data": {"_example": "image: ubi/ubi-minimal:v0.21.0", **{k: json.dumps(v) for k, v in data.items()}}}
    return [cm, copy.deepcopy(csc), DEPLOY, CRD, *extra]


def errors(docs, table=c.CONFIG_IMAGES):
    return c.extract("kserve", docs, table)[2]


def floating_table():
    """The kserve row with the ART pair moved back to `floating`, as it was before #223."""
    row = copy.deepcopy(c.CONFIG_IMAGES["kserve"])
    cm = "ConfigMap/inferenceservice-config"
    row["fields"][cm] = [f for f in row["fields"][cm] if isinstance(f, str)]
    row["floating"] = {cm: [("explainers.art.image", "explainers.art.defaultImageVersion", "latest")]}
    return {"kserve": row}


def latest(d):
    d["explainers"]["art"]["defaultImageVersion"] = "latest"


class Extract(unittest.TestCase):
    def assertFails(self, docs, *parts, table=c.CONFIG_IMAGES):
        errs = errors(docs, table)
        self.assertEqual(len(errs), 1, errs)
        for p in parts:
            self.assertIn(p, errs[0])
        self.assertIn("#180", errs[0])

    def test_26_10_shape(self):
        images, floating, errs = c.extract("kserve", build())
        self.assertEqual(errs, [])
        self.assertEqual(sorted(images), sorted([AGENT, SI, ROUTER, ART]))
        self.assertEqual(images[SI], ["ConfigMap/inferenceservice-config storageInitializer.image",
                                      "ConfigMap/inferenceservice-config localModel.defaultJobImage",
                                      "ClusterStorageContainer/default spec.container.image"])
        self.assertEqual(len(images[AGENT]), 3)
        self.assertEqual(images[ART], ["ConfigMap/inferenceservice-config explainers.art.image + "
                                       "explainers.art.defaultImageVersion"])
        self.assertEqual(floating, {})

    def test_unknown_module_has_nothing(self):
        self.assertEqual(c.extract("pipelines", build()), ({}, {}, []))
        self.assertEqual(c.describe("kserve", ["A/b x", "C/d y"]), "kserve: A/b x; C/d y (#180)")

    def test_new_image_key_is_drift(self):
        self.assertFails(build(lambda d: d.update(foo={"image": "kserve/foo:v1"})), "foo.image", "new image key")
        self.assertFails(build(lambda d: d["router"].update(bar={"sidecarImage": "x"})), "router.bar.sidecarImage")

    def test_images_list_is_drift_for_each_string(self):
        errs = errors(build(lambda d: d["agent"].update(extraImages=["a/b:1", "c/d:2"])))
        self.assertEqual(len(errs), 2, errs)

    def test_image_shaped_value_under_another_key_is_drift(self):
        self.assertFails(build(lambda d: d["ingress"].update(helper="ghcr.io/x/helper:1.0")), "ingress.helper", "ghcr.io/x/helper:1.0")

    def test_urls_and_names_without_a_tag_are_not_images(self):
        for s in ("http://default-broker", "kserve/kserve-ingress-gateway", "svc.ns.svc:4317", "busybox:1.36"):
            self.assertFalse(c.IMAGE.search(s), s)

    def test_removed_key_or_non_string_is_stale(self):
        self.assertFails(build(lambda d: d["router"].pop("image")), "router.image", "stale")
        self.assertFails(build(lambda d: d["agent"].update(image=5)), "agent.image", "stale")
        self.assertTrue(c.is_image("x/helper@sha256:" + "a" * 64))

    def test_missing_object_is_stale(self):
        self.assertFails(build(csc={"kind": "Service", "metadata": {"name": "default"}}),
                         "ClusterStorageContainer/default is not in the kserve build")

    def test_second_cluster_storage_container_is_drift(self):
        other = copy.deepcopy(CSC)
        other["metadata"]["name"] = "hf"
        self.assertFails(build(extra=[other]), "ClusterStorageContainer/hf spec.container.image")

    def test_unlisted_configmap_raw_value_and_image_key_are_drift(self):
        cm = {"kind": "ConfigMap", "metadata": {"name": "other"}, "data": {"cfg": "a: 1\nhelper: quay.io/x/y:2\n"}}
        self.assertFails(build(extra=[cm]), "ConfigMap/other data.cfg", "quay.io/x/y:2")
        cm["data"] = {"queue-sidecar-image": "busybox"}
        self.assertFails(build(extra=[cm]), "data.queue-sidecar-image")

    def test_listed_object_twice_fails(self):
        cm = copy.deepcopy(build()[0])
        cm["metadata"]["namespace"] = "other"
        self.assertFails(build(extra=[cm]), "ConfigMap/inferenceservice-config is in the kserve build more than once")

    def test_kernelcache_on_or_missing_fails(self):
        for edit in (lambda d: d["kernelcache"].update(enabled=True), lambda d: d["kernelcache"].pop("enabled"),
                     lambda d: d.pop("kernelcache"), lambda d: d["kernelcache"].update(enabled=0)):
            self.assertFails(build(edit), "kernelcache.enabled")

    def test_pair_floating_missing_or_tagged_is_stale(self):
        for art in ({"defaultImageVersion": "latest"}, {"defaultImageVersion": ""}, {"defaultImageVersion": 5},
                    {"image": "kserve/art-explainer:v0.22.0"}, {"image": ""}):
            self.assertFails(build(lambda d: d["explainers"]["art"].update(art)),
                             "explainers.art.image + explainers.art.defaultImageVersion is", "stale")
        self.assertFails(build(lambda d: d["explainers"].pop("art")), "(None, None)", "stale")

    def test_pair_name_comes_from_the_build(self):
        images, _, errs = c.extract("kserve", build(lambda d: d["explainers"]["art"].update(image="kserve/art2")))
        self.assertEqual((sorted(images)[1], errs), ("kserve/art2:v0.21.0", []))

    def test_floating_pinned_now(self):
        self.assertFails(build(), "pinned now", "list the pair in `fields`", table=floating_table())

    def test_floating_changed_to_empty_or_another_tag_or_a_tagged_image(self):
        for art in ({"defaultImageVersion": ""}, {"defaultImageVersion": "nightly"}, {"image": "kserve/art-explainer:v0.22.0"}):
            errs = errors(build(lambda d: d["explainers"]["art"].update(art)), floating_table())
            self.assertEqual(len(errs), 1, errs)
            self.assertIn("floating entry changed", errs[0])

    def test_floating_name_comes_from_the_build(self):
        docs = build(lambda d: (latest(d), d["explainers"]["art"].update(image="kserve/art2")))
        _, floating, errs = c.extract("kserve", docs, floating_table())
        self.assertEqual((list(floating), errs), (["kserve/art2:latest"], []))

    def test_example_key_is_ignored_and_non_json_fails(self):
        docs = build()
        docs[0]["data"]["deploy"] = "not json {"
        self.assertFails(docs, "data.deploy is not JSON")

    def test_workspacekind_image_options_are_not_drift(self):
        wsk = {"kind": "WorkspaceKind", "metadata": {"name": "jl"}, "spec": {"podTemplate": {"options": {
            "imageConfig": {"values": [{"id": "a", "spec": {"image": "ghcr.io/k/nb:1"}}]}}}}}
        self.assertEqual(errors(build(extra=[wsk])), [])

    def test_kustomize_check_guards_every_row_and_fails_closed(self):
        import kustomize_check as kc
        self.assertLessEqual(set(c.CONFIG_IMAGES), kc.GUARDED_MODULES)
        errs = kc.unguarded(set())
        self.assertTrue(any("hack/config_images.py" in e and "module kserve" in e for e in errs), errs)
        self.assertTrue(any("hack/unpublished_images.py" in e and "module kserve" in e for e in errs), errs)
        self.assertEqual(kc.unguarded(kc.GUARDED_MODULES), [])


if __name__ == "__main__":
    unittest.main()
