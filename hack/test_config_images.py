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
    return c.extract("kserve", docs, table)[1]


class Extract(unittest.TestCase):
    def assertFails(self, docs, *parts):
        errs = errors(docs)
        self.assertEqual(len(errs), 1, errs)
        for p in parts:
            self.assertIn(p, errs[0])
        self.assertIn("#180", errs[0])

    def test_26_10_shape(self):
        images, errs = c.extract("kserve", build())
        self.assertEqual(errs, [])
        self.assertEqual(sorted(images), sorted([AGENT, SI, ROUTER, ART]))
        self.assertEqual(images[SI], ["ConfigMap/inferenceservice-config storageInitializer.image",
                                      "ConfigMap/inferenceservice-config localModel.defaultJobImage",
                                      "ClusterStorageContainer/default spec.container.image"])
        self.assertEqual(len(images[AGENT]), 3)
        self.assertEqual(images[ART], ["ConfigMap/inferenceservice-config explainers.art.image + "
                                       "explainers.art.defaultImageVersion"])

    def test_unknown_module_has_nothing(self):
        self.assertEqual(c.extract("trainer", build()), ({}, []))
        self.assertEqual(c.describe("kserve", ["A/b x", "C/d y"]), "kserve: A/b x; C/d y (#180)")

    def test_new_image_key_is_drift(self):
        self.assertFails(build(lambda d: d.update(foo={"image": "kserve/foo:v1"})), "foo.image", "new image key")
        self.assertFails(build(lambda d: d["router"].update(bar={"sidecarImage": "x"})), "router.bar.sidecarImage")
        self.assertFails(build(lambda d: d["agent"].update(containers=[{"image": "x"}])), "agent.containers[0].image")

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

    def test_pair_version_not_pinned_points_at_the_223_patch(self):
        for ver in ("latest", "0-latest", "v1-nightly"):
            self.assertFails(build(lambda d: d["explainers"]["art"].update(defaultImageVersion=ver)),
                             f"tag {ver!r} is not a pinned tag", "#223 patch")

    def test_pair_missing_or_tagged_image_is_stale_and_name_comes_from_the_build(self):
        for art in ({"image": "kserve/art-explainer:v0.22.0"}, {"image": ""}, {"defaultImageVersion": ""},
                    {"defaultImageVersion": 5}):
            self.assertFails(build(lambda d: d["explainers"]["art"].update(art)),
                             "explainers.art.image + explainers.art.defaultImageVersion is", "stale")
        self.assertFails(build(lambda d: d["explainers"].pop("art")), "(None, None)", "stale")
        images, errs = c.extract("kserve", build(lambda d: d["explainers"]["art"].update(image="kserve/art2")))
        self.assertEqual((sorted(images)[1], errs), ("kserve/art2:v0.21.0", []))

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


DRIVER, LAUNCHER, EXEC = "ghcr.io/kubeflow/kfp-driver:2.18.0", "ghcr.io/kubeflow/kfp-launcher:2.18.0", "quay.io/argoproj/argoexec:v4.1.6"
FRONT, SOLVER = "ghcr.io/kubeflow/kfp-frontend:2.18.0", "quay.io/jetstack/cert-manager-acmesolver:v1.21.2"
QUEUE = "gcr.io/knative-releases/knative.dev/serving/cmd/queue@sha256:" + "a" * 64
KATIB = "ghcr.io/kubeflow/katib/"


def deploy(name, container, image="x/ctl:1", env=None, args=None):
    c = {"name": container, "image": image, **({"env": env} if env else {}), **({"args": args} if args else {})}
    return {"kind": "Deployment", "metadata": {"name": name}, "spec": {"template": {"spec": {"containers": [c]}}}}


def kfp(edit=None):
    """A pipelines build with the #222 locations (26.10.0 shape)."""
    docs = [deploy("ml-pipeline", "ml-pipeline-api-server", env=[{"name": "V2_DRIVER_IMAGE", "value": DRIVER},
                                                                 {"name": "V2_LAUNCHER_IMAGE", "value": LAUNCHER},
                                                                 {"name": "LOG_LEVEL", "value": "info"}]),
            deploy("workflow-controller", "workflow-controller", args=["--executor-image", EXEC, "--loglevel", "info"]),
            {"kind": "ConfigMap", "metadata": {"name": "pipeline-install-config"},
             "data": {"cacheImage": "mirror.gcr.io/library/alpine:3.23.7", "ConMaxLifeTime": "120s", "warning": "1. Do not"}},
            {"kind": "ConfigMap", "metadata": {"name": "ml-pipeline-ui-signing-key-init-ckk2d4958b"},
             "data": {"image": FRONT, "job-template": "spec:\n  containers:\n  - image: ghcr.io/kubeflow/kfp-frontend:dummy\n"}},
            {"kind": "Job", "metadata": {"name": "ml-pipeline-ui-signing-key-init-ckk2d4958b"},
             "spec": {"template": {"spec": {"containers": [{"name": "initialize", "image": FRONT}]}}}}]
    if edit:
        edit(docs)
    return docs


def katib(edit=None):
    cfg = {"runtime": {"metricsCollectors": [{"kind": "StdOut", "image": KATIB + "file-metrics-collector:v0.19.0"}],
                       "suggestions": [{"algorithmName": "random", "image": KATIB + "suggestion-hyperopt:v0.19.0"},
                                       {"algorithmName": "tpe", "image": KATIB + "suggestion-hyperopt:v0.19.0"},
                                       {"algorithmName": "grid", "image": KATIB + "suggestion-optuna:v0.19.0"}],
                       "earlyStoppings": [{"algorithmName": "medianstop", "image": KATIB + "earlystopping-medianstop:v0.19.0"}]}}
    job = {"spec": {"template": {"spec": {"containers": [{"name": "t", "image": KATIB + "pytorch-mnist-cpu:v0.19.0",
                                                          "command": ["python3", "--lr=${trialParameters.lr}"]}]}}}}
    pt = {"spec": {"pytorchReplicaSpecs": {r: copy.deepcopy(job["spec"]) for r in ("Master", "Worker")}}}
    templates = {"defaultTrialTemplate.yaml": job, "enasCPUTemplate": copy.deepcopy(job), "pytorchJobTemplate": pt}
    if edit:
        edit(cfg, templates)
    return [{"kind": "ConfigMap", "metadata": {"name": "katib-config"}, "data": {"katib-config.yaml": "---\n" + json.dumps(cfg)}},
            {"kind": "ConfigMap", "metadata": {"name": "trial-templates"}, "data": {k: json.dumps(v) for k, v in templates.items()}}]


class ConfigEnvArgs(unittest.TestCase):
    """#222: Knative, Katib, Pipelines and cert-manager rows, and their mechanisms."""

    def fails(self, module, docs, *parts):
        errs = c.extract(module, docs)[1]
        self.assertEqual(len(errs), 1, errs)
        for p in parts:
            self.assertIn(p, errs[0])
        self.assertIn("#222", errs[0])

    def test_env_and_args_images_are_extracted(self):
        images, errs = c.extract("pipelines", kfp())
        self.assertEqual((sorted(images), errs), (sorted([DRIVER, LAUNCHER, EXEC, "mirror.gcr.io/library/alpine:3.23.7"]), []))
        self.assertEqual(images[DRIVER], ["Deployment/ml-pipeline spec.template.spec.containers[ml-pipeline-api-server].env[V2_DRIVER_IMAGE]"])
        cm = [deploy("cert-manager", "cert-manager-controller", args=["--v=2", f"--acme-http01-solver-image={SOLVER}"])]
        self.assertEqual(c.extract("cert-manager", cm), ({SOLVER: ["Deployment/cert-manager spec.template.spec.containers"
                                                                   "[cert-manager-controller].args"]}, []))

    def test_new_env_or_args_image_is_drift(self):
        env = lambda e: lambda d: d[0]["spec"]["template"]["spec"]["containers"][0]["env"].append(e)  # noqa: E731
        self.fails("pipelines", kfp(env({"name": "FOO_IMAGE", "value": "x"})), "env[FOO_IMAGE]")
        self.fails("pipelines", kfp(env({"name": "HELPER", "value": "ghcr.io/x/helper:1"})), "env[HELPER]", "ghcr.io/x/helper:1")
        self.fails("pipelines", kfp(lambda d: d.append(deploy("other", "o", args=["--img=ghcr.io/x/o:1"]))),
                   "Deployment/other spec.template.spec.containers[o].args")

    def test_removed_env_or_args_image_is_stale(self):
        self.fails("pipelines", kfp(lambda d: d[0]["spec"]["template"]["spec"]["containers"][0]["env"].pop(1)),
                   "env[V2_LAUNCHER_IMAGE] is None", "stale")
        self.fails("pipelines", kfp(lambda d: d[1]["spec"]["template"]["spec"]["containers"][0].update(args=["--x"])),
                   "containers[workflow-controller].args is None", "stale")

    def test_raw_and_yaml_formats(self):
        cm = {"kind": "ConfigMap", "metadata": {"name": "config-deployment"},
              "data": {"progressDeadline": "600s", "queue-sidecar-image": QUEUE, "_example": "x: ghcr.io/a/b:1"}}
        img = {"kind": "Image", "metadata": {"name": "queue-proxy"}, "spec": {"image": QUEUE}}
        self.assertEqual(c.extract("knative-serving", [cm, img]), ({QUEUE: ["ConfigMap/config-deployment queue-sidecar-image",
                                                                            "Image/queue-proxy spec.image"]}, []))
        docs = katib()
        docs[0]["data"]["bad"] = "a: [b"
        self.fails("katib", docs, "data.bad is not YAML")

    def test_dotted_key_and_list_items(self):
        images, errs = c.extract("katib", katib())
        self.assertEqual((len(images), errs), (5, []))
        self.assertEqual(images[KATIB + "suggestion-hyperopt:v0.19.0"],
                         ["ConfigMap/katib-config katib-config.yaml.runtime.suggestions[].image"])
        self.fails("katib", katib(lambda cfg, t: cfg["runtime"]["suggestions"][1].pop("image")), "suggestions[].image is None")
        self.fails("katib", katib(lambda cfg, t: cfg["runtime"].update(earlyStoppings=[])), "earlyStoppings[].image is None", "stale")
        self.fails("katib", katib(lambda cfg, t: cfg["runtime"].update(foo=[{"image": "ghcr.io/x/f:1"}])), "runtime.foo[0].image")
        self.fails("katib", katib(lambda cfg, t: cfg["runtime"]["suggestions"][0].update(x=[{}, {"image": "ghcr.io/x/d:1"}])),
                   "suggestions[0].x[1].image")  # only `[]` itself matches a numeric index

    def test_bad_or_stale_format_entry_fails(self):
        for fmt, part in (({"ConfigMap/gone": "raw"}, "format names ConfigMap/gone"), ({"ConfigMap/katib-config": "toml"}, "'toml'")):
            row = {**c.CONFIG_IMAGES["katib"], "format": {**c.CONFIG_IMAGES["katib"]["format"], **fmt}}
            images, errs = c.extract("katib", katib(), {"katib": row})
            self.assertEqual((images, len(errs)), ({}, 1), errs)
            self.assertIn(part, errs[0])

    def test_container_lists_in_listed_data_are_read(self):
        side = {"name": "side", "image": "ghcr.io/x/side:1"}
        images, errs = c.extract("katib", katib(lambda cfg, t: t["enasCPUTemplate"]["spec"]["template"]["spec"]["containers"].append(side)))
        self.assertEqual((side["image"] in images, errs), (True, []))  # `[]` reads each container
        self.fails("katib", katib(lambda cfg, t: t.update(newTemplate={"spec": {"containers": [side]}})),
                   "newTemplate.spec.containers[0].image")

    def test_copies_share_a_container_repository(self):
        def cm(edit):
            return lambda d: edit(d[3]["data"])
        self.fails("pipelines", kfp(cm(lambda data: data.update(image="ghcr.io/fork/kfp-frontend:2.18.0"))),
                   "ml-pipeline-ui-signing-key-init-ckk2d4958b image", "not a copy")
        self.fails("pipelines", kfp(cm(lambda data: data.update(other="ghcr.io/x/y:1"))), "init-ckk2d4958b other")
        self.fails("pipelines", kfp(lambda d: d.pop(3)), "no object matches ConfigMap/ml-pipeline-ui-signing-key-init-*", "stale")

    def test_kserve_container_env_image_is_drift(self):
        env = deploy("ctl2", "m", env=[{"name": "SIDECAR", "value": "kserve/sidecar:v0.21.0"}])
        self.assertEqual(len(errors(build(extra=[env]))), 1)
        self.assertIn("containers[m].env[SIDECAR]", errors(build(extra=[env]))[0])


if __name__ == "__main__":
    unittest.main()
