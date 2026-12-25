#!/usr/bin/env bash
# Helpers of the Flux checks that compare the cluster before and after a step (#395, #441). Source this
# file; don't run it. Moved unchanged from flux/90-data-safety.sh, so that flux/60-helmrelease.sh
# compares UIDs the same way. tests/e2e/test_flux_check_parts.py runs `track` offline.
# Needs: lib.sh (py, fail, the engine_* functions), and from the check: W (a scratch directory),
# NS (the namespace of the Flux objects), RELEASE (for engine_expected) and k (a bounded kubectl).

# track <label> ["<Kind> <namespace>/<start of the name>"...]: compare the cluster with $W/state.json (see the
# header of flux/90-data-safety.sh), print the UID table, then add what is new. Fails when a tracked object is gone, is being deleted or
# has another UID. Each further argument is one generated object that this step must rename: the old one is pruned.
# shellcheck disable=SC2016  # Python, not shell
TRACK_PY='import concurrent.futures, json, subprocess, sys
state_file, ns, label = sys.argv[1:4]
expected = dict.fromkeys(sys.argv[4:], 0)
DATA = {"PersistentVolumeClaim|": "persistentvolumeclaims", "Namespace|": "namespaces", "Profile|kubeflow.org": "profiles.kubeflow.org",
        "CustomResourceDefinition|apiextensions.k8s.io": "customresourcedefinitions.apiextensions.k8s.io",
        "Deployment|apps": "deployments.apps", "StatefulSet|apps": "statefulsets.apps", "DaemonSet|apps": "daemonsets.apps",
        "Certificate|cert-manager.io": "certificates.cert-manager.io"}
SHOW = ("PersistentVolumeClaim", "Profile", "Namespace", "Certificate")
def kubectl(*args):
    r = subprocess.run(["kubectl", "--request-timeout=120s", *args], capture_output=True, text=True)
    if r.returncode and "the server doesn\x27t have a resource type" in r.stderr:
        return ""   # the kind itself is gone: every tracked object of it then counts as lost
    if r.returncode:
        sys.exit("kubectl " + " ".join(args) + ": " + r.stderr.strip())
    return r.stdout
try:
    state = json.load(open(state_file))
except FileNotFoundError:
    state = {"objects": {}, "resources": dict(DATA)}
inventory = {}
objects = state["objects"]
kustomizations = json.loads(kubectl("-n", ns, "get", "kustomizations.kustomize.toolkit.fluxcd.io", "-l", "app.kubernetes.io/part-of=keelson", "-o", "json"))["items"]
for ks in kustomizations:
    for e in ((ks.get("status") or {}).get("inventory") or {}).get("entries") or []:
        namespace, rest = e["id"].split("_", 1)   # <namespace>_<name>_<group>_<kind>; ":" in a name is "__"
        name, group, kind = rest.rsplit("_", 2)
        inventory["|".join((kind, group, namespace, name.replace("__", ":")))] = ks["metadata"]["name"]
        state["resources"].setdefault(kind + "|" + group, kind + "." + e["v"] + "." + group if group else kind)
present = {ks["metadata"]["name"] for ks in kustomizations}
columns = "custom-columns=NS:.metadata.namespace,NAME:.metadata.name,UID:.metadata.uid,DEL:.metadata.deletionTimestamp"
def rows(item):
    kg, resource = item
    return [(kg, l.split()) for l in kubectl("get", resource, "-A", "-o", columns, "--no-headers").splitlines() if l.strip()]
live = {}
with concurrent.futures.ThreadPoolExecutor(8) as pool:
    for found in pool.map(rows, sorted(state["resources"].items())):
        for kg, (namespace, name, uid, deleting) in found:
            live[kg + "|" + ("" if namespace == "<none>" else namespace) + "|" + name] = (uid, deleting != "<none>")
bad, new, table, kept = [], 0, [], {}
for key, (old, owner) in sorted(objects.items()):
    kind, _, namespace, name = key.split("|")
    uid, deleting = live.get(key, ("-", False))
    verdict = "LOST" if uid == "-" else "DELETING" if deleting else "kept" if uid == old else "REPLACED"
    shown = (namespace + "/" if namespace else "") + name
    rename = next((e for e in expected if (kind + " " + shown).startswith(e)), None)
    if verdict != "kept" and rename and key.rsplit("|", 2)[0] not in DATA and owner in present and key not in inventory:
        verdict = "pruned"   # it left the source of a Kustomization that is still there, as this step expects
        expected[rename] += 1
        del objects[key]
    elif verdict != "kept":
        bad.append(key)
    kept.setdefault(kind, [0, 0])
    kept[kind][0] += verdict == "kept"
    kept[kind][1] += 1
    if verdict != "kept" or kind in SHOW:
        table.append((verdict, kind, shown, old, uid + (" (Kustomization " + owner + ")" if verdict == "pruned" else "")))
for key, (uid, deleting) in live.items():
    if key not in objects and not deleting and (key.rsplit("|", 2)[0] in DATA or key in inventory):
        objects[key] = (uid, inventory.get(key))
        new += 1
absent = sorted(k for k in inventory if k not in live)
print(f"== UIDs {label}: {len(objects) - new} tracked, {len(bad)} lost or replaced, {new} new, "
      f"{len(inventory)} in the inventories of {len(kustomizations)} Kustomizations")
for row in table:
    print("  %-8s %-21s %-45s %s -> %s" % row)
print("  kept per kind: " + ", ".join(f"{kind} {a}/{b}" for kind, (a, b) in sorted(kept.items())))
if absent:
    print(f"  note: {len(absent)} inventory entries are not in the cluster (never tracked): " + ", ".join(absent[:5]))
if bad:
    sys.exit(f"{label}: {len(bad)} tracked objects were lost or replaced (rows above)")
if any(n != 1 for n in expected.values()):
    sys.exit(f"{label}: want each of these pruned exactly once, got {expected}")
json.dump(state, open(state_file, "w"))'
track() { py -c "$TRACK_PY" "$W/state.json" "$NS" "$@" || fail "data safety: $1: not as expected, see the line above (ADR 0012 point 3). Do not retry: report it"; }

# uid <resource> <namespace or ""> <name>: the UID, or nothing when the object is not there. On an API
# error it prints ERROR and fails, so an error is never read as "gone" or as "there".
uid() { k get "$1" ${2:+-n "$2"} "$3" --ignore-not-found -o jsonpath='{.metadata.uid}' || { echo ERROR; return 1; }; }
present() { local u; u="$(uid "$@")" || fail "could not read $1 ${2:+$2/}$3"; [[ -n "$u" ]] || fail "$1 ${2:+$2/}$3 is not there"; }
gone() { local u; u="$(uid "$@")" || fail "could not read $1 ${2:+$2/}$3"; [[ -z "$u" ]] || fail "$1 ${2:+$2/}$3 is still there"; }
# uids <file>: the "<resource> <namespace> <name> <uid>" lines of <file> with the UIDs of now ("-": not there)
uids() { local r n name u; while read -r r n name _; do u="$(uid "$r" "$n" "$name")" || true; echo "$r $n $name ${u:--}"; done <"$1"; }
wait_until() {  # wait_until <seconds> <what> <command...>
  local end=$(( SECONDS + $1 )) what="$2"; shift 2
  until "$@" >/dev/null 2>&1; do (( SECONDS < end )) || fail "$what: not true in time"; sleep 5; done
}
no_object() { local out; out="$(k -n "$NS" get "$@" --ignore-not-found -o name)" && [[ -z "$out" ]]; }   # no_object <resource> [name or selector]: false on an API error too
all_ready() {  # all_ready <seconds>: every Kustomization and HelmRelease of the release is there and Ready
  local end=$(( SECONDS + $1 )) want status
  # shellcheck disable=SC2119  # no helm arguments: it reads the installed release
  want="$(engine_expected)" || fail "could not count the objects of the release"
  while :; do
    status="$(engine_status 2>/dev/null || true)"
    if [[ "$(grep -c . <<<"$status")" == "$want" ]] && ! awk '$3 != "ready"' <<<"$status" | grep -q .; then return 0; fi
    (( SECONDS < end )) || { echo "$status"; fail "not all $want objects are Ready after $1s"; }
    sleep 10
  done
}
# access_objects <file> [namespace]: write "<resource> <namespace> <name> <uid>" for each object of the access release
access_objects() {
  local manifest out="$1"; shift
  manifest="$(helm get manifest keelson-profiles-access -n "$NS")" || fail "could not read the manifest of keelson-profiles-access"
  py -c 'import sys, yaml
for d in yaml.safe_load_all(sys.stdin):
    if d and (len(sys.argv) < 2 or d["metadata"]["namespace"] == sys.argv[1]):
        group, _, version = d["apiVersion"].rpartition("/")
        print(d["kind"] + "." + version + "." + group, d["metadata"]["namespace"], d["metadata"]["name"])' "$@" <<<"$manifest" >"$out.list" \
    || fail "could not parse the manifest of keelson-profiles-access"
  uids "$out.list" >"$out"
  cat "$out"
}
