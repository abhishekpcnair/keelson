#!/usr/bin/env python3
"""SPIKE (#369) adapter: answer the Argo CD calls of the smoke tests from Flux objects. These calls exist:

  get applications.argoproj.io NAME -o json|jsonpath={.a.b}   (dashboard.py, profiles.py, workspaces.sh)
  get applications.argoproj.io -A -l keelson.io/module=dashboard -o name   (auth-redirect.sh picks its strict branch)
  get applications.argoproj.io keelson-root -o json           (lib.sh gateway_values: the install's values)
  patch applications.argoproj.io NAME ... {"operation": ...}  (dashboard.py, workspaces.sh: forced sync)
  annotate applications.argoproj.io NAME argocd.argoproj.io/refresh=hard   (profiles.py)

What each one means here, never weaker than in Argo:
  forced sync  Argo applies every object. Flux applies only what drifted, so a plain reconcile would prove nothing
               about caBundle. This first breaks Flux's owner label on each webhook configuration of the module, then
               reconciles. "Succeeded" needs: this reconcile handled, Ready=True, and every broken label repaired,
               which proves that a real apply of the webhook happened.
  refresh=hard reconcile now and remember the time.
  Synced       Ready=True for the current generation, the last request handled, and since that request the controller
               changed no object other than the ones the forced sync broke on purpose.
Any other call fails loudly.
"""
import json
import os
import pathlib
import re
import subprocess
import sys
import time

import yaml

REAL = os.environ["REAL_KUBECTL"]
STATE = pathlib.Path(os.environ["SPIKE_STATE"])
VALUES = os.environ["SPIKE_VALUES"]
NS, LABEL = "flux-system", "kustomize.toolkit.fluxcd.io/name"
KIND = "kustomizations.kustomize.toolkit.fluxcd.io"


def kubectl(*args):
    r = subprocess.run([REAL, *args], capture_output=True, text=True)
    if r.returncode:
        sys.exit(f"argo_shim: {r.stderr.strip()}")
    return r.stdout


def get(name):
    return json.loads(kubectl("-n", NS, "get", KIND, name, "-o", "json"))


def parts(name):
    """The Kustomizations of one Argo Application: itself, plus NAME-waveN when argo2flux.py split it."""
    names = [k["metadata"]["name"] for k in json.loads(kubectl("-n", NS, "get", KIND, "-o", "json"))["items"]]
    return [n for n in names if n == name or re.fullmatch(re.escape(name) + r"-wave\d+", n)] or [name]


def state(name):
    f = STATE / f"{name}.json"
    return json.loads(f.read_text()) if f.exists() else {}


def reconcile(name, user):
    broken = []
    if user:
        for e in get(name)["status"]["inventory"]["entries"]:
            ns, obj, group, kind = e["id"].split("_")
            if kind in ("MutatingWebhookConfiguration", "ValidatingWebhookConfiguration"):
                kubectl("label", kind, obj, f"{LABEL}=broken-by-e2e", "--overwrite")
                broken.append([kind, obj])
        if not broken:
            sys.exit(f"argo_shim: {name} has no webhook configuration; this forced sync would prove nothing")
    at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()) + f"-{time.time_ns()}"
    STATE.mkdir(parents=True, exist_ok=True)
    (STATE / f"{name}.json").write_text(json.dumps({"at": at, "user": user, "broken": broken}))
    kubectl("-n", NS, "annotate", KIND, name, f"reconcile.fluxcd.io/requestedAt={at}", "--overwrite", "--field-manager=keelson-e2e")


def changes_since(name, at):
    """Objects the controller created or configured after `at`, from its own log. None: it did not apply since."""
    out, seen = [], False
    since = at[:20]
    for line in kubectl("-n", NS, "logs", "deploy/kustomize-controller", f"--since-time={since}", "--tail=-1").splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("name") == name and e.get("msg") == "server-side apply completed":
            seen = True
            out += [o for o, action in e["output"].items() if action not in ("unchanged", "skipped")]
    return out if seen else None


def application(name):
    if name == "keelson-root":
        return {"spec": {"source": {"helm": {"valuesObject": yaml.safe_load(open(VALUES))}}}}
    apps = {n: one(n) for n in parts(name)}
    res = apps[name]
    for a in apps.values():   # the worst part decides
        for path, good in ((("sync", "status"), "Synced"), (("health", "status"), "Healthy"), (("operationState", "phase"), "Succeeded")):
            if a["status"][path[0]][path[1]] != good:
                res["status"][path[0]][path[1]] = a["status"][path[0]][path[1]]
    return res


def one(name):
    ks, st = get(name), state(name)
    status = ks.get("status", {})
    ready = next((c for c in status.get("conditions", []) if c["type"] == "Ready"), {})
    current = ks["metadata"]["generation"] == status.get("observedGeneration") == ready.get("observedGeneration")
    handled = not st or status.get("lastHandledReconcileAt") == st["at"]
    healthy = ready.get("status") == "True" and current
    phase = "Running"
    if handled and current and ready.get("status") in ("True", "False"):
        phase = "Succeeded" if healthy else "Failed"
        for kind, obj in st.get("broken", []):
            if json.loads(kubectl("get", kind, obj, "-o", "json"))["metadata"]["labels"].get(LABEL) != name:
                phase = "Error"   # the reconcile ended without applying the webhook
    sync = "OutOfSync"
    if phase == "Succeeded":
        on_purpose = {f"{kind}/{obj}" for kind, obj in st.get("broken", [])}
        changes = changes_since(name, st["at"]) if st else []
        extra = [o for o in changes or [] if o not in on_purpose]
        if changes is None:
            print(f"argo_shim: {name} is Ready but did not apply since the last request", file=sys.stderr)
        elif extra:
            print(f"argo_shim: {name} changed since the last request: {extra}", file=sys.stderr)
        else:
            sync = "Synced"
    src = {"targetRevision": status.get("lastAppliedRevision", ""), "path": ks["spec"]["path"]}
    if ks["spec"].get("patches"):
        src["kustomize"] = {"patches": ks["spec"]["patches"]}
    return {"metadata": {"name": name}, "spec": {"source": src}, "status": {
        "sync": {"status": sync}, "health": {"status": "Healthy" if healthy else "Progressing"},
        "operationState": {"phase": phase, "startedAt": st.get("at", ks["metadata"]["creationTimestamp"]),
                           "operation": {"initiatedBy": {"username": st.get("user") or ""}}}}}


def main(argv):
    i = argv.index("applications.argoproj.io")
    if "-l" in argv and argv[argv.index("-o") + 1] == "name":   # auth-redirect.sh: is the dashboard module installed?
        print(kubectl("-n", NS, "get", KIND, "-l", argv[argv.index("-l") + 1], "-o", "name"), end="")
        return
    verb = next(a for a in argv if a in ("get", "patch", "annotate"))
    name = argv[i + 1]
    if verb == "get":
        out = argv[argv.index("-o") + 1]
        obj = application(name)
        if out == "json":
            print(json.dumps(obj))
            return
        m = re.fullmatch(r"jsonpath=\{((?:\.[A-Za-z]+)+)\}", out)
        if not m:
            sys.exit(f"argo_shim: unsupported output {out}")
        for key in m.group(1).strip(".").split("."):
            obj = obj.get(key, "") if isinstance(obj, dict) else ""
        print(obj if isinstance(obj, str) else json.dumps(obj), end="")
    elif verb == "patch":
        op = json.loads(argv[argv.index("-p") + 1])
        if set(op) != {"operation"}:
            sys.exit("argo_shim: unsupported patch")
        reconcile(name, op["operation"]["initiatedBy"]["username"])
    elif "argocd.argoproj.io/refresh=hard" in argv:
        for n in parts(name):
            reconcile(n, None)
    else:
        sys.exit(f"argo_shim: unsupported call {argv}")


main(sys.argv[1:])
