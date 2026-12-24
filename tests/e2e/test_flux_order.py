"""Offline tests for tests/e2e/lib/flux_order.py (#391): the dependsOn order check that run.sh runs
after the wait under Flux."""
import json
import pathlib
import subprocess
import sys
import unittest

SCRIPT = pathlib.Path(__file__).parent / "lib" / "flux_order.py"
OK = "ReconciliationSucceeded"


def entry(first, status=OK, last=None):
    """One status.history entry of a Kustomization; times are minutes after 10:00."""
    return {"digest": f"sha256:{first}{status}", "firstReconciled": f"2026-01-01T10:{first:02}:00Z",
            "lastReconciled": f"2026-01-01T10:{last or first:02}:00Z", "lastReconciledStatus": status,
            "totalReconciliations": 1}


def ks(name, history, after=(), ready_at=None):
    status = {"history": history}
    if ready_at is not None:   # the time the check must not read
        status["conditions"] = [{"type": "Ready", "status": "True", "lastTransitionTime": f"2026-01-01T10:{ready_at:02}:00Z"}]
    return {"kind": "Kustomization", "metadata": {"name": name, "namespace": "flux-system"},
            "spec": {"dependsOn": [{"name": n} for n in after]}, "status": status}


def hr(name, history, after=()):
    return {"kind": "HelmRelease", "metadata": {"name": name, "namespace": "flux-system"},
            "spec": {"dependsOn": [{"name": n} for n in after]}, "status": {"history": history}}


def release(last, status="deployed", version=1, first=None):
    """One status.history release of a HelmRelease. Helm copies firstDeployed from the first try."""
    return {"version": version, "status": status, "firstDeployed": f"2026-01-01T10:{first or last:02}:00Z",
            "lastDeployed": f"2026-01-01T10:{last:02}:00Z"}


def run(*items):
    return subprocess.run([sys.executable, str(SCRIPT)], input=json.dumps({"items": list(items)}),
                          capture_output=True, text=True)


class FluxOrder(unittest.TestCase):
    def test_correct_order_passes(self):
        r = run(ks("istio", [entry(1)]), ks("dex", [entry(3)], after=["istio"]),
                ks("dashboard", [entry(5)], after=["istio", "dex"]))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("checked 3 dependsOn edge(s)", r.stdout)
        self.assertIn("10:03:00", r.stdout)   # the table shows the first-success times

    def test_same_second_passes(self):
        r = run(ks("istio", [entry(1)]), ks("dex", [entry(1)], after=["istio"]))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_dependent_that_succeeded_first_fails(self):
        r = run(ks("istio", [entry(4)]), ks("dex", [entry(3)], after=["istio"]))
        self.assertEqual(r.returncode, 1)
        self.assertIn("ORDER FAIL: Kustomization/dex first succeeded at 10:03:00, before its dependency "
                      "Kustomization/istio (10:04:00)", r.stdout)

    def test_dependency_that_reconciled_again_later_passes(self):
        # istio succeeded first (10:01), then reconciled again at 10:09, after dex (10:03). Its Ready
        # condition changed at 10:09, so a check on that time would fail. This one must pass.
        r = run(ks("istio", [entry(1, last=9)], ready_at=9), ks("dex", [entry(3)], after=["istio"], ready_at=3))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_earliest_successful_entry_counts(self):
        # Two successful entries (a new digest later) and an earlier failure: 10:02 is the first success.
        istio = ks("istio", [entry(8), entry(1, "HealthCheckFailed"), entry(2)])
        self.assertEqual(run(istio, ks("dex", [entry(3)], after=["istio"])).returncode, 0)
        self.assertEqual(run(istio, ks("dex", [entry(1)], after=["istio"])).returncode, 1)

    def test_zero_edges_fails(self):
        r = run(ks("istio", [entry(1)]), ks("dex", [entry(3)]))
        self.assertEqual(r.returncode, 1)
        self.assertIn("ORDER FAIL: no dependsOn edge to check", r.stdout)
        self.assertEqual(run().returncode, 1)

    def test_missing_history_fails(self):
        for bad in (ks("dex", [], after=["istio"]), ks("dex", [entry(3, "ReconciliationFailed")], after=["istio"])):
            r = run(ks("istio", [entry(1)]), bad)
            self.assertEqual(r.returncode, 1)
            self.assertIn("ORDER FAIL: Kustomization/dex has no successful entry in status.history", r.stdout)
        # also for an object on no edge: after the wait every object has succeeded once
        r = run(ks("istio", [entry(1)]), ks("dex", [entry(3)], after=["istio"]), ks("alone", []))
        self.assertEqual(r.returncode, 1)
        self.assertIn("Kustomization/alone has no successful entry", r.stdout)

    def test_dependency_that_is_not_there_fails(self):
        r = run(ks("dex", [entry(3)], after=["istio"]))
        self.assertEqual(r.returncode, 1)
        self.assertIn("ORDER FAIL: Kustomization/dex depends on Kustomization/istio, which is not among the objects", r.stdout)

    def test_helmreleases(self):
        # dependsOn names an object of the same kind. A HelmRelease's time is lastDeployed of the
        # release with status deployed.
        good = [hr("profiles", [release(6)]), hr("access", [release(7)], after=["profiles"]),
                ks("istio", [entry(1)]), ks("profiles", [entry(30)])]   # a Kustomization of the same name is another object
        r = run(*good)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("checked 1 dependsOn edge(s)", r.stdout)
        r = run(hr("profiles", [release(8)]), hr("access", [release(7)], after=["profiles"]))
        self.assertIn("ORDER FAIL: HelmRelease/access first succeeded at 10:07:00, before its dependency "
                      "HelmRelease/profiles (10:08:00)", r.stdout)
        r = run(hr("profiles", [release(6, "failed")]), hr("access", [release(7)], after=["profiles"]))
        self.assertIn("ORDER FAIL: HelmRelease/profiles has no successful entry in status.history", r.stdout)

    def test_helmrelease_that_failed_first(self):
        # What Helm writes when the first try fails and a retry works: version 1 failed at 10:06,
        # version 2 deployed at 10:09 with firstDeployed copied from version 1. The first success is
        # 10:09, so a dependent that deployed at 10:07 broke the order.
        profiles = hr("profiles", [release(9, version=2, first=6), release(6, "failed")])
        r = run(profiles, hr("access", [release(7)], after=["profiles"]))
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("ORDER FAIL: HelmRelease/access first succeeded at 10:07:00, before its dependency "
                      "HelmRelease/profiles (10:09:00)", r.stdout)
        self.assertEqual(run(profiles, hr("access", [release(9)], after=["profiles"])).returncode, 0)
        # superseded is no proof of success: Helm also marks a release it replaced after a failure
        r = run(hr("profiles", [release(6, "superseded"), release(9, "failed", version=2, first=6)]),
                hr("access", [release(7)], after=["profiles"]))
        self.assertIn("ORDER FAIL: HelmRelease/profiles has no successful entry in status.history", r.stdout)

    def test_time_after_install(self):
        # The table shows each Kustomization's first success in seconds after the oldest object was
        # created. dex is created later than istio and still counts from istio's time.
        istio, dex = ks("istio", [entry(1)]), ks("dex", [entry(3)], after=["istio"])
        istio["metadata"]["creationTimestamp"] = "2026-01-01T09:59:30Z"
        dex["metadata"]["creationTimestamp"] = "2026-01-01T09:59:50Z"
        # A HelmRelease gets no time: lastDeployed is when the Helm action started, not when it succeeded.
        profiles = hr("profiles", [release(6)])
        profiles["metadata"]["creationTimestamp"] = "2026-01-01T09:59:40Z"
        r = run(istio, dex, profiles)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertRegex(r.stdout, r"10:01:00 +90s +Kustomization/istio")
        self.assertRegex(r.stdout, r"10:03:00 +210s +Kustomization/dex")
        self.assertRegex(r.stdout, r"10:06:00 +- +HelmRelease/profiles")
        self.assertRegex(run(ks("istio", [entry(1)]), ks("dex", [entry(3)], after=["istio"])).stdout, r"10:01:00 +- +Kustomization/istio")

    def test_other_namespace(self):
        dep = ks("istio", [entry(1)])
        dep["metadata"]["namespace"] = "other"
        dex = ks("dex", [entry(3)])
        dex["spec"]["dependsOn"] = [{"name": "istio", "namespace": "other"}]
        self.assertEqual(run(dep, dex).returncode, 0)
        dex["spec"]["dependsOn"] = [{"name": "istio"}]
        self.assertEqual(run(dep, dex).returncode, 1)


if __name__ == "__main__":
    unittest.main()
