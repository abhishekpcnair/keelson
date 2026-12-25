#!/usr/bin/env python3
"""Helpers for the e2e upgrade test, tests/e2e/upgrade.sh (#191, #236).

  from-tag --chart-version V
      Read `git tag --list` on stdin. Print the newest final vX.Y.Z tag whose version is not
      above V. A prerelease tag is used only when you name it (E2E_UPGRADE_FROM).
  snapshot FILE... [--runs NAMESPACE=FILE]...
      Read kubectl `-o json` output (a List or one object) from each FILE. Print one compact JSON
      list: kind, namespace, name, uid, deletionTimestamp and ownerReferences of each object, plus
      volumeName and phase of a PVC, the home volume of a Workspace, and apiVersion and partOf (the
      app.kubernetes.io/part-of label) of a Flux object, and the images of a workload. --runs reads a KFP v2beta1
      runs list of NAMESPACE: each run is a PipelineRun named by its run_id, with its state.
  compare BEFORE AFTER --from TAG [--notes docs/upgrade.md] [--require KIND/NAMESPACE/NAME]...
          [--keep KIND]... [--images changed|same] [--deleted-by-test KIND/NAMESPACE/NAME]...
      Fail on a CRD, PVC, Profile, Workspace or PipelineRun that is gone or has a new UID (a lost
      volume, run or custom resources), on a PVC with a new volumeName, a Workspace with a new home
      volume or a finished run with a new state (#236), on a --require object missing from BEFORE,
      and on an Application, Kustomization or HelmRelease that is gone without a note in docs/upgrade.md.
      --keep adds a kind that must keep its UID. BEFORE must have at least one object of it, so the
      check can't pass on an empty list (#448). A replaced Flux source is information.
      --images changed fails unless a Deployment runs another image; --images same fails on a
      workload that does. --deleted-by-test names an object the smoke tests delete: it, and what it
      owns, may be gone.
      A PVC that was already being deleted before the upgrade is information. New objects are
      information. Prints one line per finding, then a summary table.

The notes are #187's format: under `## Notes per release`, one `### <from> to <to>` subsection per
step (`### v0.1 to v0.2`) and `### Unreleased`. A line with Removed Application `<name>` counts
under Unreleased, or under a subsection whose <to> version is above the "from" tag.
Standard library only.
"""
import argparse
import json
import os
import re
import sys

# Gone or new UID: fail.
KEPT = ("CustomResourceDefinition", "PersistentVolumeClaim", "Profile", "Workspace", "PipelineRun")
# Set before and changed after: fail (#236).
DELIVERY = ("Application", "Kustomization", "HelmRelease")   # gone: fail, unless docs/upgrade.md notes it
WORKLOADS = ("Deployment", "StatefulSet", "DaemonSet")
CHECKED = {"PersistentVolumeClaim": "volumeName", "Workspace": "home", "PipelineRun": "state"}
FLUX_GROUP = "toolkit.fluxcd.io"  # the end of every Flux API group (#381)
UNFINISHED = ("", "RUNTIME_STATE_UNSPECIFIED", "PENDING", "RUNNING", "CANCELING")   # a KFP run still going
VERSION_RE = re.compile(r"^v?(\d+)\.(\d+)(?:\.(\d+))?(?:-([0-9A-Za-z.-]+))?$")


def version_key(v):
    """Sort key; None when v is not a version. `v0.2` is 0.2.0. A prerelease sorts below its final."""
    m = VERSION_RE.match(v.strip())
    if not m:
        return None
    major, minor, patch, pre = m.groups()
    return (int(major), int(minor), int(patch or 0), 0 if pre else 1, pre or "")


def from_tag(tags, chart_version):
    limit = version_key(chart_version)
    if limit is None:
        raise ValueError(f"chart version '{chart_version}' is not a version")
    final = [t.strip() for t in tags if re.match(r"^v\d+\.\d+\.\d+$", t.strip())]
    final = [t for t in final if version_key(t) <= limit]
    return max(final, key=version_key) if final else None


def is_flux(o):
    return (o.get("apiVersion") or "").split("/")[0].endswith(FLUX_GROUP)


def snapshot(docs, runs=()):
    """docs: kubectl JSON documents. runs: (namespace, KFP v2beta1 runs list) pairs."""
    out = []
    for doc in docs:
        for o in doc["items"] if "items" in doc else [doc]:
            md = o.get("metadata", {})
            item = {
                "kind": o.get("kind", ""),
                "namespace": md.get("namespace", ""),
                "name": md.get("name", ""),
                "uid": md.get("uid", ""),
                "deletionTimestamp": md.get("deletionTimestamp"),
                "ownerReferences": [f"{r.get('kind')}/{r.get('name')}" for r in md.get("ownerReferences", [])],
            }
            if item["kind"] == "PersistentVolumeClaim":
                item.update(volumeName=(o.get("spec") or {}).get("volumeName", ""),
                            phase=(o.get("status") or {}).get("phase", ""))
            elif item["kind"] == "Workspace":
                item["home"] = (((o.get("spec") or {}).get("podTemplate") or {}).get("volumes") or {}).get("home", "")
            elif item["kind"] in WORKLOADS:
                pod = (((o.get("spec") or {}).get("template") or {}).get("spec") or {})
                item["images"] = [c.get("image", "") for k in ("initContainers", "containers") for c in pod.get(k) or []]
            if is_flux(o):
                item.update(apiVersion=o["apiVersion"],
                            partOf=(md.get("labels") or {}).get("app.kubernetes.io/part-of", ""))
            out.append(item)
    for namespace, doc in runs:
        if doc.get("next_page_token"):  # one page of 100; a fresh Kind cluster has a few runs
            raise ValueError(f"namespace {namespace} has more KFP runs than one page; page through them")
        for r in doc.get("runs") or []:
            if not r.get("run_id"):
                raise ValueError(f"a run in namespace {namespace} has no run_id: {sorted(r)}")
            out.append({"kind": "PipelineRun", "namespace": namespace, "name": r["run_id"], "uid": r["run_id"],
                        "deletionTimestamp": None, "ownerReferences": [], "state": r.get("state", ""),
                        "displayName": r.get("display_name", "")})
    return sorted(out, key=lambda o: (o["kind"], o["namespace"], o["name"]))


def noted_removals(text, from_version):
    """Application names with a removal note that applies to an upgrade from from_version."""
    names, in_notes, counts = set(), False, False
    floor = version_key(from_version)
    for line in text.splitlines():
        if line.startswith("## "):
            in_notes, counts = line.strip() == "## Notes per release", False
        elif in_notes and line.startswith("### "):
            title = line[4:].strip()
            m = re.match(r"^(\S+) to (\S+)$", title)
            to = version_key(m.group(2)) if m else None
            counts = title == "Unreleased" or (to is not None and floor is not None and to > floor)
        elif counts:
            names.update(re.findall(r"Removed Application `([^`]+)`", line))
    return names


def compare(before, after, from_version, notes_text, require=(), keep=(), images=None, deleted=()):
    """Returns (failures, infos, table rows). notes_text None means the notes file was not found.
    require: "kind/namespace/name" of objects that must be in before (#236). keep, images and deleted:
    --keep, --images and --deleted-by-test (#448)."""
    key = lambda o: (o["kind"], o["namespace"], o["name"])  # noqa: E731
    old, new = {key(o): o for o in before}, {key(o): o for o in after}
    noted = noted_removals(notes_text, from_version) if notes_text is not None else set()
    fails, infos, counts = [], [], {}
    fails += [f"before.json has no {kind}, so nothing shows that the upgrade keeps them"
              for kind in keep if not any(o["kind"] == kind for o in before)]
    moved = []
    for r in require:
        kind, namespace, name = r.split("/", 2)
        if (kind, namespace, name) not in old:
            ref = f"{kind} {namespace + '/' if namespace else ''}{name}"
            fails.append(f"{ref}: required, but not in before.json (not seeded)")
    for k, o in sorted(old.items()):
        ref = f"{o['kind']} {o['namespace'] + '/' if o['namespace'] else ''}{o['name']}"
        row = counts.setdefault(o["kind"], [0, 0, 0, 0, 0])
        row[0] += 1
        n = new.get(k)
        problem = "gone" if n is None else ("re-created (new UID)" if n["uid"] != o["uid"] else None)
        if n is not None and o.get("images") != n.get("images"):
            moved.append(o["kind"])
            (fails if images == "same" else infos).append(f"{ref}: images changed from {o.get('images')} to {n.get('images')}")
        field = CHECKED.get(o["kind"])
        if problem is None and field and o.get(field) and n.get(field) != o[field]:
            line = f"{ref}: {field} changed from {o[field]} to {n.get(field) or '<none>'}"
            (infos if o["kind"] == "PipelineRun" and o[field] in UNFINISHED else fails).append(line)
        if problem is None:
            continue
        row[2 if n is None else 3] += 1
        owners = [f"{r.split('/')[0]}/{o['namespace']}/{r.split('/', 1)[1]}" for r in o.get("ownerReferences") or []]
        if n is None and set(["/".join(k)] + owners) & set(deleted):
            infos.append(f"{ref}: gone; the smoke tests delete it, or its owner")
        elif o["kind"] == "PersistentVolumeClaim" and o.get("deletionTimestamp"):
            infos.append(f"{ref}: {problem}; it was already being deleted before the upgrade "
                         f"(owners: {', '.join(o.get('ownerReferences') or []) or 'none'})")
        elif o["kind"] in DELIVERY and n is None and o["name"] in noted:
            infos.append(f"{ref}: gone, with a removal note in docs/upgrade.md")
        elif o["kind"] in KEPT + tuple(keep):
            fails.append(f"{ref}: {problem}")
        elif o["kind"] in DELIVERY and n is None:
            why = "no 'Removed Application' note for it" if notes_text is not None else "docs/upgrade.md not found"
            fails.append(f"{ref}: gone, and {why}")
        else:
            infos.append(f"{ref}: {problem}")
    for k, n in sorted(new.items()):
        counts.setdefault(n["kind"], [0, 0, 0, 0, 0])[1] += 1
        if k not in old:
            counts[n["kind"]][4] += 1
            infos.append(f"{n['kind']} {n['namespace'] + '/' if n['namespace'] else ''}{n['name']}: new")
    if images == "changed" and "Deployment" not in moved:
        fails.append("no Deployment runs another image, so the upgrade did not change the upstream tag")
    return fails, infos, sorted(counts.items())


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("from-tag").add_argument("--chart-version", required=True)
    s = sub.add_parser("snapshot")
    s.add_argument("files", nargs="+")
    s.add_argument("--runs", action="append", default=[], metavar="NAMESPACE=FILE")
    c = sub.add_parser("compare")
    c.add_argument("before")
    c.add_argument("after")
    c.add_argument("--from", dest="from_tag", required=True)
    c.add_argument("--notes", default="docs/upgrade.md")
    c.add_argument("--require", action="append", default=[], metavar="KIND/NAMESPACE/NAME")
    c.add_argument("--keep", action="append", default=[], metavar="KIND")
    c.add_argument("--images", choices=("changed", "same"))
    c.add_argument("--deleted-by-test", action="append", default=[], metavar="KIND/NAMESPACE/NAME")
    a = p.parse_args(argv)

    if a.cmd == "from-tag":
        try:
            tag = from_tag(sys.stdin.read().split(), a.chart_version)
        except ValueError as e:
            print(f"upgrade_check: {e}", file=sys.stderr)
            return 1
        if tag is None:
            print(f"upgrade_check: no earlier release tag (vX.Y.Z, not above {a.chart_version}); "
                  "set E2E_UPGRADE_FROM", file=sys.stderr)
            return 1
        print(tag)
        return 0
    if a.cmd == "snapshot":
        bad = [r for r in a.runs if "=" not in r]
        if bad:
            print(f"upgrade_check: --runs {bad[0]} is not <namespace>=<file>", file=sys.stderr)
            return 1
        try:
            runs = [(ns, json.load(open(f))) for ns, _, f in (r.partition("=") for r in a.runs)]
            print(json.dumps(snapshot([json.load(open(f)) for f in a.files], runs), indent=1))
        except ValueError as e:
            print(f"upgrade_check: {e}", file=sys.stderr)
            return 1
        return 0
    bad = [r for r in a.require if r.count("/") != 2]
    if bad:
        print(f"upgrade_check: --require {bad[0]} is not <kind>/<namespace>/<name>", file=sys.stderr)
        return 1

    before, after = (json.load(open(f)) for f in (a.before, a.after))
    notes = open(a.notes).read() if os.path.isfile(a.notes) else None
    if notes is None:
        print(f"note: {a.notes} not found, so no removal notes apply")
    fails, infos, rows = compare(before, after, a.from_tag, notes, a.require, a.keep, a.images, a.deleted_by_test)
    for line in fails:
        print(f"FAIL {line}")
    for line in infos:
        print(f"info {line}")
    print(f"\n{'kind':<26}{'before':>8}{'after':>8}{'gone':>8}{'new UID':>9}{'new':>6}")
    for kind, r in rows:
        print(f"{kind:<26}{r[0]:>8}{r[1]:>8}{r[2]:>8}{r[3]:>9}{r[4]:>6}")
    print(f"\nupgrade check from {a.from_tag}: {'FAIL' if fails else 'PASS'} "
          f"({len(fails)} failures, {len(infos)} notes)")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
