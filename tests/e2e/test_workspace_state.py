"""Offline tests for tests/e2e/lib/workspace_state.py and ws_verdict in workspaces.sh (#276).
Fixtures: `kubectl get pods -o json` (pull-time.json: `kubectl get pods,events -o json`)."""
import json
import pathlib
import subprocess
import unittest

HERE = pathlib.Path(__file__).resolve().parent
SCRIPT = HERE / "lib" / "workspace_state.py"
FIXTURES = HERE / "fixtures" / "workspace-state"


def run(*args, stdin=""):
    r = subprocess.run(["python3", str(SCRIPT), *args], input=stdin, capture_output=True, text=True)
    return r.returncode, r.stdout.strip()


class Verdict(unittest.TestCase):
    CASES = [  # fixture, Workspace state, verdict, reason
        ("pulling", "Error", "starting", "container main waiting: ContainerCreating"),
        ("probe-500", "Error", "starting", "container main running, not ready, 0 restarts"),
        ("running", "Running", "running", "Workspace state Running"),
        ("running", "Error", "error", "Workspace state Error"),
        ("crashloop", "Error", "crash", "container main waiting: CrashLoopBackOff"),
        ("imagepullbackoff", "Pending", "pull-error", "container main waiting: ImagePullBackOff"),
        ("no-pod", "Error", "error", "Workspace state Error, no pod ws-test-*"),
        ("no-pod", "", "pending", "Workspace state <none>"),
        ("terminated", "Error", "error", "container main terminated with exit code 1"),
        ("terminated-first", "Error", "error", "container main terminated with exit code 1"),
        ("create-config-error", "Pending", "error", "container main waiting: CreateContainerConfigError"),
        ("unschedulable", "Error", "starting",
         "pod ws-test-w775l-0 Pending (Unschedulable: 0/3 nodes are available: 2 Insufficient cpu.)"),
    ]

    def test_cases(self):
        for fixture, state, verdict, reason in self.CASES:
            with self.subTest(fixture=fixture, state=state):
                rc, out = run("verdict", "test", state, stdin=(FIXTURES / f"{fixture}.json").read_text())
                self.assertEqual((rc, out), (0, f"{verdict}\t{reason}"))

    def test_bad_input_fails(self):
        self.assertNotEqual(run("verdict", "test", "Error", stdin="not json")[0], 0)

    def test_pull_time_newest_pulled_event_of_the_workspace_image(self):
        rc, out = run("pull-time", "test", stdin=(FIXTURES / "pull-time.json").read_text())
        self.assertEqual(rc, 0)
        self.assertTrue(out.startswith('Successfully pulled image "ghcr.io/kubeflow/kubeflow/notebook-servers/'
                                       'jupyter-scipy:v1.10.0" in 3m5.1s'), out)

    def test_pull_time_no_event(self):
        self.assertEqual(run("pull-time", "test", stdin=(FIXTURES / "running.json").read_text()), (1, ""))


class PollFailsOpen(unittest.TestCase):
    """ws_verdict in workspaces.sh: when kubectl or the script fails, the Workspace state decides alone."""

    def poll(self, state, kubectl_rc=1, script=SCRIPT):
        func = subprocess.run(["sed", "-n", "/^ws_verdict() {/,/^}/p", str(HERE / "workspaces.sh")],
                              capture_output=True, text=True, check=True).stdout
        stub = f'kubectl() {{ cat "{FIXTURES}/probe-500.json"; return {kubectl_rc}; }}; py() {{ python3 "$@"; }}'
        r = subprocess.run(["bash", "-c", f'{stub}\n{func}\nPROFILE=p STATE_PY="$1" state="$2"; ws_verdict',
                            "x", str(script), state], capture_output=True, text=True)
        return r.stdout.strip()

    def test_kubectl_fails(self):
        self.assertEqual(self.poll("Error"), "error\tWorkspace state Error (pod state not read)")
        self.assertEqual(self.poll("Running"), "running\tWorkspace state Running")
        self.assertEqual(self.poll("Pending"), "pending\tWorkspace state Pending (pod state not read)")

    def test_script_fails(self):
        self.assertEqual(self.poll("Error", 0, "/nonexistent.py"), "error\tWorkspace state Error (pod state not read)")

    def test_both_work(self):
        self.assertEqual(self.poll("Error", 0), "starting\tcontainer main running, not ready, 0 restarts")


if __name__ == "__main__":
    unittest.main()
