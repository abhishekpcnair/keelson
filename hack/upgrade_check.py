#!/usr/bin/env python3
"""Helpers for the e2e upgrade test, tests/e2e/upgrade.sh (#191).

  from-tag --chart-version V
      Read `git tag --list` on stdin. Print the newest final vX.Y.Z tag whose version is not
      above V. A prerelease tag is used only when you name it (E2E_UPGRADE_FROM).
  snapshot FILE...
      Read kubectl `-o json` output (a List or one object) from each FILE. Print one compact JSON
      list: kind, namespace, name, uid, deletionTimestamp and ownerReferences of each object.
  compare BEFORE AFTER --from TAG [--notes docs/upgrade.md]
      Fail on a CRD, PVC or Profile that is gone or has a new UID (a lost volume or lost custom
      resources), and on an Application that is gone without a note in docs/upgrade.md.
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

KEPT = ("CustomResourceDefinition", "PersistentVolumeClaim", "Profile")   # gone or new UID: fail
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


def snapshot(docs):
    out = []
    for doc in docs:
        for o in doc["items"] if "items" in doc else [doc]:
            md = o.get("metadata", {})
            out.append({
                "kind": o.get("kind", ""),
                "namespace": md.get("namespace", ""),
                "name": md.get("name", ""),
                "uid": md.get("uid", ""),
                "deletionTimestamp": md.get("deletionTimestamp"),
                "ownerReferences": [f"{r.get('kind')}/{r.get('name')}" for r in md.get("ownerReferences", [])],
            })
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


def compare(before, after, from_version, notes_text):
    """Returns (failures, infos, table rows). notes_text None means the notes file was not found."""
    key = lambda o: (o["kind"], o["namespace"], o["name"])  # noqa: E731
    old, new = {key(o): o for o in before}, {key(o): o for o in after}
    noted = noted_removals(notes_text, from_version) if notes_text is not None else set()
    fails, infos, counts = [], [], {}
    for k, o in sorted(old.items()):
        ref = f"{o['kind']} {o['namespace'] + '/' if o['namespace'] else ''}{o['name']}"
        row = counts.setdefault(o["kind"], [0, 0, 0, 0, 0])
        row[0] += 1
        n = new.get(k)
        problem = "gone" if n is None else ("re-created (new UID)" if n["uid"] != o["uid"] else None)
        if problem is None:
            continue
        row[2 if n is None else 3] += 1
        if o["kind"] == "PersistentVolumeClaim" and o.get("deletionTimestamp"):
            infos.append(f"{ref}: {problem}; it was already being deleted before the upgrade "
                         f"(owners: {', '.join(o.get('ownerReferences') or []) or 'none'})")
        elif o["kind"] in KEPT:
            fails.append(f"{ref}: {problem}")
        elif o["kind"] == "Application" and n is None:
            if o["name"] in noted:
                infos.append(f"{ref}: gone, with a removal note in docs/upgrade.md")
            else:
                why = "no 'Removed Application' note for it" if notes_text is not None else "docs/upgrade.md not found"
                fails.append(f"{ref}: gone, and {why}")
        else:
            infos.append(f"{ref}: {problem}")
    for k, n in sorted(new.items()):
        counts.setdefault(n["kind"], [0, 0, 0, 0, 0])[1] += 1
        if k not in old:
            counts[n["kind"]][4] += 1
            infos.append(f"{n['kind']} {n['namespace'] + '/' if n['namespace'] else ''}{n['name']}: new")
    return fails, infos, sorted(counts.items())


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("from-tag").add_argument("--chart-version", required=True)
    sub.add_parser("snapshot").add_argument("files", nargs="+")
    c = sub.add_parser("compare")
    c.add_argument("before")
    c.add_argument("after")
    c.add_argument("--from", dest="from_tag", required=True)
    c.add_argument("--notes", default="docs/upgrade.md")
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
        print(json.dumps(snapshot([json.load(open(f)) for f in a.files]), indent=1))
        return 0

    before, after = (json.load(open(f)) for f in (a.before, a.after))
    notes = open(a.notes).read() if os.path.isfile(a.notes) else None
    if notes is None:
        print(f"note: {a.notes} not found, so no removal notes apply")
    fails, infos, rows = compare(before, after, a.from_tag, notes)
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
