#!/usr/bin/env python3
"""Offline tests for hack/sidecar_check.py (#277): the sidecar rule that `make status` uses."""
import io
import json
import pathlib
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import sidecar_check  # noqa: E402

INJECTED = {"kubeflow"}


def pod(rs, containers, init=(), ns="kubeflow", phase="Running", owner_kind="ReplicaSet", **meta):
    return {
        "metadata": {"namespace": ns, "ownerReferences": [{"kind": owner_kind, "name": rs}], **meta},
        "spec": {"containers": [{"name": c} for c in containers],
                 "initContainers": [{"name": c} for c in init]},
        "status": {"phase": phase},
    }


def missing(*pods):
    return sidecar_check.missing({"items": list(pods)}, INJECTED)


class Rule(unittest.TestCase):
    def test_pod_without_sidecar(self):
        self.assertEqual(missing(pod("ml-pipeline-ui-7f7c744bc7", ["ml-pipeline-ui"])),
                         [("kubeflow", "ml-pipeline-ui")])

    def test_opt_out_pod(self):
        self.assertEqual(missing(
            pod("kubeflow-pipelines-profile-controller-7b9", ["c"], labels={"sidecar.istio.io/inject": "false"}),
            pod("metadata-envoy-deployment-5f6", ["c"], annotations={"sidecar.istio.io/inject": "false"})), [])

    def test_native_sidecar(self):
        self.assertEqual(missing(pod("metadata-grpc-deployment-5c8b", ["container"], init=["istio-proxy"])), [])

    def test_regular_sidecar(self):
        self.assertEqual(missing(pod("ml-pipeline-6d5f8b9c4d", ["api", "istio-proxy"])), [])

    def test_job_pod(self):
        self.assertEqual(missing(pod("some-job", ["main"], owner_kind="Job")), [])

    def test_pod_being_deleted(self):
        self.assertEqual(missing(pod("ml-pipeline-6d5", ["api"], deletionTimestamp="2026-11-27T10:00:00Z")), [])

    def test_pod_not_running(self):
        self.assertEqual(missing(pod("seaweedfs-5b6c7d", ["seaweedfs"], phase="Pending")), [])

    def test_namespace_without_the_label(self):
        self.assertEqual(missing(pod("coredns-5d78c9869d", ["coredns"], ns="kube-system")), [])

    def test_one_line_per_deployment_and_namespace(self):
        self.assertEqual(missing(pod("b-1", ["x"]), pod("b-1", ["x"]), pod("a-2", ["x"]),
                                 pod("a-3", ["x"], ns="team-a")),
                         [("kubeflow", "a"), ("kubeflow", "b")])

    def test_no_namespaces_given_counts_every_pod(self):
        pods = {"items": [pod("a-1", ["x"]), pod("b-1", ["x"], ns="team-a"), pod("a-2", ["x"], ns="team-a")]}
        self.assertEqual(sidecar_check.deployments_without_sidecar(pods), ["a", "b"])


class Main(unittest.TestCase):
    def run_main(self, stdin, argv):
        out = io.StringIO()
        with mock.patch("sys.stdin", io.StringIO(stdin)), mock.patch("sys.stdout", out), \
                mock.patch("sys.stderr", io.StringIO()):
            rc = sidecar_check.main(argv)
        return rc, out.getvalue()

    def test_prints_namespace_and_name(self):
        pods = {"items": [pod("a-1", ["x"]), pod("b-1", ["x"], ns="team-a")]}
        self.assertEqual(self.run_main(json.dumps(pods), ["kubeflow", "team-a"]),
                         (0, "kubeflow\ta\nteam-a\tb\n"))

    def test_not_a_pod_list(self):
        self.assertEqual(self.run_main("[]", ["kubeflow"])[0], 2)
        self.assertEqual(self.run_main("not json", ["kubeflow"])[0], 2)


if __name__ == "__main__":
    unittest.main()
