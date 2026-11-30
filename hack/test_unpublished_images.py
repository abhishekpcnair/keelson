"""Unit tests for hack/unpublished_images.py. Run: python3 -m unittest hack/test_unpublished_images.py"""
import copy
import pathlib
import sys
import unittest

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import unpublished_images as u  # noqa: E402

IMAGE = "example.io/up/agent:v1"
EXPR = {"key": "example.io/agent", "operator": "In", "values": ["disabled"]}
TABLE = {IMAGE: {"module": "mod", "workload": "DaemonSet/agent", "requiredNodeAffinity": EXPR, "issue": 1}}

DAEMONSET = {
    "apiVersion": "apps/v1", "kind": "DaemonSet", "metadata": {"name": "agent", "namespace": "ns"},
    "spec": {"template": {"spec": {
        "affinity": {"nodeAffinity": {"requiredDuringSchedulingIgnoredDuringExecution": {
            "nodeSelectorTerms": [{"matchExpressions": [dict(EXPR)]}]}}},
        "containers": [{"name": "manager", "image": IMAGE}],
    }}},
}
DEPLOYMENT = {"apiVersion": "apps/v1", "kind": "Deployment", "metadata": {"name": "controller"},
              "spec": {"template": {"spec": {"containers": [{"name": "c", "image": "example.io/up/controller:v1"}]}}}}


def ds(edit=None):
    d = copy.deepcopy(DAEMONSET)
    if edit:
        edit(d["spec"]["template"]["spec"])
    return d


def terms(spec):
    return spec["affinity"]["nodeAffinity"]["requiredDuringSchedulingIgnoredDuringExecution"]["nodeSelectorTerms"]


def check(builds):
    return u.check(builds, TABLE)


class Check(unittest.TestCase):
    def test_dormant_daemonset_passes(self):
        self.assertEqual(check({"mod": [ds(), DEPLOYMENT]}), [])

    def test_extra_expression_in_the_term_passes(self):
        # Expressions in one term are ANDed, so an extra one keeps the pod off every node.
        extra = {"key": "kubernetes.io/os", "operator": "In", "values": ["linux"]}
        self.assertEqual(check({"mod": [ds(lambda s: terms(s)[0]["matchExpressions"].append(extra))]}), [])

    def test_other_affinity_value_fails(self):
        errors = check({"mod": [ds(lambda s: terms(s)[0]["matchExpressions"][0].update(values=["enabled"]))]})
        self.assertEqual(len(errors), 1)
        self.assertIn("lacks the recorded", errors[0])

    def test_second_term_without_the_expression_fails(self):
        # Terms are ORed: the second one alone would match a linux node.
        other = {"matchExpressions": [{"key": "kubernetes.io/os", "operator": "In", "values": ["linux"]}]}
        errors = check({"mod": [ds(lambda s: terms(s).append(other))]})
        self.assertEqual(len(errors), 1)
        self.assertIn("nodeSelectorTerms[1]", errors[0])

    def test_match_fields_only_term_fails(self):
        other = {"matchFields": [{"key": "metadata.name", "operator": "In", "values": ["node-1"]}]}
        errors = check({"mod": [ds(lambda s: terms(s).append(other))]})
        self.assertEqual(len(errors), 1)
        self.assertIn("nodeSelectorTerms[1]", errors[0])

    def test_node_name_fails(self):
        errors = check({"mod": [ds(lambda s: s.update(nodeName="node-1"))]})
        self.assertTrue(any("nodeName" in e for e in errors), errors)

    def test_no_affinity_fails(self):
        errors = check({"mod": [ds(lambda s: s.pop("affinity"))]})
        self.assertEqual(len(errors), 1)
        self.assertIn("no required node affinity", errors[0])

    def test_empty_terms_fail(self):
        errors = check({"mod": [ds(lambda s: terms(s).clear())]})
        self.assertIn("no required node affinity", errors[0])

    def test_image_in_another_workload_fails(self):
        other = copy.deepcopy(DEPLOYMENT)
        other["spec"]["template"]["spec"]["initContainers"] = [{"name": "i", "image": IMAGE}]
        errors = check({"mod": [ds()], "other": [other]})
        self.assertEqual(len(errors), 1)
        self.assertIn("other Deployment/controller also uses", errors[0])

    def test_ephemeral_container_counts_as_a_use(self):
        other = copy.deepcopy(DEPLOYMENT)
        other["spec"]["template"]["spec"]["ephemeralContainers"] = [{"name": "e", "image": IMAGE}]
        self.assertEqual(len(check({"mod": [ds(), other]})), 1)

    def test_missing_workload_is_stale(self):
        errors = check({"mod": [DEPLOYMENT]})
        self.assertEqual(len(errors), 1)
        self.assertIn("stale", errors[0])

    def test_workload_with_another_image_is_stale(self):
        errors = check({"mod": [ds(lambda s: s["containers"][0].update(image="example.io/up/agent:v2"))]})
        self.assertEqual(len(errors), 1)
        self.assertIn("stale", errors[0])

    def test_module_not_in_the_run_is_not_checked(self):
        self.assertEqual(check({"other": [DEPLOYMENT]}), [])

    def test_reason_names_module_workload_and_issue(self):
        self.assertEqual(u.reason(IMAGE, TABLE),
                         "mod DaemonSet/agent: not published by upstream; workload dormant (#1)")


class RealTable(unittest.TestCase):
    def test_every_entry_is_complete(self):
        for image, e in u.UNPUBLISHED.items():
            self.assertRegex(image, r":[^:/]+$", "an entry names a tag")
            self.assertEqual(sorted(e), ["issue", "module", "requiredNodeAffinity", "workload"])
            self.assertIsInstance(e["issue"], int)
            self.assertEqual(sorted(e["requiredNodeAffinity"]), ["key", "operator", "values"])

    def test_parses_yaml_text(self):
        text = yaml.safe_dump_all([ds(), DEPLOYMENT])
        self.assertEqual(u.check({"mod": list(yaml.safe_load_all(text))}, TABLE), [])


if __name__ == "__main__":
    unittest.main()
