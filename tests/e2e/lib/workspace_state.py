#!/usr/bin/env python3
"""Classify a Workspace poll for tests/e2e/workspaces.sh (#276).

The controller sets state Error on any Warning event of the Workspace Pod, also while the image pulls
or the readiness probe still fails (HTTP 500). So this reads the Pod too, named `ws-<workspace>-<random>-0`
(CI logs on #129 and #235; upstream documents `ws-{WORKSPACE_NAME}-{RANDOM_SUFFIX}` for the ServiceAccount
only). The prefix `ws-test-` also matches a Workspace named `test-<x>`; the test fixture has none.

  workspace_state.py verdict <workspace> <state>   stdin: kubectl get pods -o json
    Prints `<verdict>\t<reason>`, the first that matches, over all containers (init containers too):
    running (state Running), crash (CrashLoopBackOff), pull-error (PULL_ERRORS), error (a non-zero
    exit code, CREATE_ERRORS, or running not ready after a restart), starting (Pod Pending, STARTING,
    or running not ready with no restart: a failing probe), error (state Error or Unknown), pending.
  workspace_state.py pull-time <workspace>         stdin: kubectl get pods,events -o json
    Prints the newest kubelet Pulled message for the Workspace image; exits 1 when there is none.
"""
import json
import sys

PULL_ERRORS = {"ErrImagePull", "ImagePullBackOff", "InvalidImageName", "ErrImageNeverPull"}
CREATE_ERRORS = {"CreateContainerConfigError", "CreateContainerError", "RunContainerError"}
STARTING = {"ContainerCreating", "PodInitializing"}


def workspace_pods(items, workspace):
    return [p for p in items if p.get("kind", "Pod") == "Pod"
            and p["metadata"]["name"].startswith(f"ws-{workspace}-") and not p["metadata"].get("deletionTimestamp")]


def verdict(pods, workspace, state):
    if state == "Running":
        return "running", "Workspace state Running"
    pods = workspace_pods(pods.get("items") or [], workspace)
    statuses = [(p, c) for p in pods for key in ("initContainerStatuses", "containerStatuses")
                for c in (p.get("status") or {}).get(key) or []]

    def waiting(reasons):
        return [f"container {c['name']} waiting: {c['state']['waiting'].get('reason')}" for _, c in statuses
                if (c.get("state") or {}).get("waiting", {}).get("reason") in reasons]

    def running_not_ready(restarted):
        return [f"container {c['name']} running, not ready, {c.get('restartCount', 0)} restarts" for _, c in statuses
                if "running" in (c.get("state") or {}) and not c.get("ready")
                and (c.get("restartCount", 0) > 0) == restarted]

    if found := waiting({"CrashLoopBackOff"}):
        return "crash", found[0]
    if found := waiting(PULL_ERRORS):
        return "pull-error", found[0]
    terminated = [f"container {c['name']} terminated with exit code {c['state']['terminated'].get('exitCode')}"
                  for _, c in statuses if (c.get("state") or {}).get("terminated", {}).get("exitCode", 0) != 0]
    if found := terminated + waiting(CREATE_ERRORS) + running_not_ready(True):
        return "error", found[0]
    pending = [f"pod {p['metadata']['name']} Pending" + "".join(
        f" ({c.get('reason')}: {c.get('message')})" for c in (p.get("status") or {}).get("conditions") or []
        if c.get("type") == "PodScheduled" and c.get("status") == "False")
        for p in pods if (p.get("status") or {}).get("phase") == "Pending"]
    if found := waiting(STARTING) + running_not_ready(False) + pending:
        return "starting", found[0]
    if state in ("Error", "Unknown"):
        return "error", f"Workspace state {state}" + ("" if pods else f", no pod ws-{workspace}-*")
    return "pending", f"Workspace state {state or '<none>'}"


def pull_time(items, workspace):
    pods = workspace_pods(items, workspace)
    names = {p["metadata"]["name"] for p in pods}
    images = {c["image"] for p in pods for c in p["spec"].get("containers") or [] if c["name"] != "istio-proxy"}
    events = sorted((e for e in items if e.get("kind") == "Event" and e.get("reason") == "Pulled"
                     and (e.get("involvedObject") or {}).get("name") in names),
                    key=lambda e: e.get("lastTimestamp") or e.get("eventTime") or "")
    msgs = [e.get("message", "") for e in events if any(f'"{i}"' in e.get("message", "") for i in images)]
    return msgs[-1] if msgs else None


def main(argv):
    if len(argv) == 4 and argv[1] == "verdict":
        print("\t".join(verdict(json.load(sys.stdin), argv[2], argv[3])))
        return 0
    if len(argv) == 3 and argv[1] == "pull-time":
        msg = pull_time(json.load(sys.stdin).get("items") or [], argv[2])
        if msg:
            print(msg)
        return 0 if msg else 1
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
