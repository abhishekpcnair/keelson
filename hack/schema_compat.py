#!/usr/bin/env python3
"""Check that the values schema and defaults stay compatible with the last release (#186).

Usage:
  hack/schema_compat.py                 compare with the last release (see "Base" below)
  hack/schema_compat.py --base <ref>    compare with any git ref

It compares charts/keelson/values.schema.json and values.yaml at the base ref with the working tree.
It fails on:
  - a removed property (also inside $ref, items and additionalProperties);
  - a narrowed type (integer counts as part of number), or an enum/const that allows fewer values;
  - a new "required" entry, or additionalProperties that changed from true or absent to false;
  - a changed or removed default in values.yaml, and a scalar or list default that became a map.

Base: the highest v* tag by version order that is not newer than Chart.yaml "version". Tags are
cut on main, so this also finds the last release from an integration branch that does not contain it.

Deprecations: docs/deprecations.md is a table. Only the first (Key) column is read, and a row counts
only when its "Changed in" version is newer than the base tag, or equals the chart version. So a row
stops exempting a key once the release that announced it is the base. A row also covers the keys
below its key.

Volatile keys: VOLATILE defaults may change without a row. upstream.manifestsRef changes in every
upstream bump. A base bump is always a minor release and is announced in the bump PR and upgrade notes.

Not checked (do not rely on this check for them): allOf, oneOf/anyOf (and properties declared only
under them), not, if/then/else, propertyNames, pattern, format, minLength/maxLength,
minimum/maximum, minItems/maxItems, uniqueItems and dependentRequired.
Paths join keys with "." and "[]", so a values key that itself contains "." or "/" (such as an
annotation name) gives an ambiguous path and cannot be named in docs/deprecations.md.

With no tag, or no schema at the base, it prints SKIP and passes. When the CI variable is set and no
tag is found (and no --base), it fails, so a lost fetch-depth: 0 does not turn the gate off.
Standard library and PyYAML only.
"""
import argparse
import json
import os
import pathlib
import re
import subprocess
import sys

import yaml

SCHEMA = "charts/keelson/values.schema.json"
VALUES = "charts/keelson/values.yaml"
CHART = "charts/keelson/Chart.yaml"
DEPRECATIONS = "docs/deprecations.md"
ANY = None  # no "type" keyword: every type is allowed
# Defaults that change by design. See "Volatile keys" above.
VOLATILE = {"upstream.manifestsRef"}


def version_key(text):
    """A sortable key for "v1.2.3" or "1.2.3-rc.1", or None when the text is not a version."""
    m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?", (text or "").strip())
    if not m:
        return None
    pre = m.group(4)
    # A release sorts after its pre-releases. Pre-release parts compare as numbers where they can.
    parts = tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in pre.split(".")) if pre else ()
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)), 0 if pre else 1, parts)


def resolve(node, schema, seen=()):
    """Follow a local "#/$defs/<name>" $ref. Returns (node, refs followed so far)."""
    while isinstance(node, dict) and "$ref" in node:
        ref = node["$ref"]
        if ref in seen:
            return {}, seen
        seen = seen + (ref,)
        node = schema.get("$defs", {}).get(ref.rsplit("/", 1)[-1], {})
    return node, seen


def types(node):
    t = node.get("type", ANY)
    if t is ANY:
        return ANY
    t = {t} if isinstance(t, str) else set(t)
    return t | {"integer"} if "number" in t else t


def allowed(node):
    """The set of allowed values (as JSON text), or None when any value is allowed."""
    vals = None
    if "enum" in node:
        vals = {json.dumps(v, sort_keys=True) for v in node["enum"]}
    if "const" in node:
        c = {json.dumps(node["const"], sort_keys=True)}
        vals = c if vals is None else vals & c
    return vals


def children(node):
    """Named child schemas: properties, list items ([]) and map values (*)."""
    out = dict(node.get("properties", {}))
    if isinstance(node.get("items"), dict):
        out["[]"] = node["items"]
    if isinstance(node.get("additionalProperties"), dict):
        out["*"] = node["additionalProperties"]
    return out


def join(path, key):
    if key == "[]":
        return f"{path}[]"
    return f"{path}.{key}" if path else key


def walk(base, head, bschema, hschema, path, problems, bseen=(), hseen=()):
    base, bseen = resolve(base, bschema, bseen)
    head, hseen = resolve(head, hschema, hseen)
    if path:
        bt, ht = types(base), types(head)
        if ht is not ANY and (bt is ANY or not bt <= ht):
            old = "any" if bt is ANY else ", ".join(sorted(type_names(base)))
            problems.append(f"{path}: type narrowed from {old} to {', '.join(sorted(type_names(head)))}")
        bv, hv = allowed(base), allowed(head)
        if hv is not None and (bv is None or not bv <= hv):
            gone = "any value" if bv is None else ", ".join(repr(json.loads(v)) for v in sorted(bv - hv))
            problems.append(f"{path}: enum narrowed, removed {gone}")
    where = path or "(root)"
    for key in sorted(set(head.get("required", [])) - set(base.get("required", []))):
        problems.append(f"{join(path, key)}: now required")
    if head.get("additionalProperties") is False and base.get("additionalProperties", True) is True:
        problems.append(f"{where}: additionalProperties changed to false")
    hkids = children(head)
    for key, bchild in children(base).items():
        p = join(path, key)
        if key not in hkids:
            problems.append(f"{p}: property removed")
        else:
            walk(bchild, hkids[key], bschema, hschema, p, problems, bseen, hseen)


def type_names(node):
    """The type names as written, for messages."""
    t = node.get("type")
    return {t} if isinstance(t, str) else set(t)


def flatten(values, path="", out=None):
    """Leaf defaults by dotted path. Lists, scalars and empty maps are leaves."""
    out = {} if out is None else out
    if isinstance(values, dict) and values:
        for k, v in values.items():
            flatten(v, join(path, str(k)), out)
    else:
        out[path] = values
    return out


def covered(problem, deprecated):
    key = problem.split(": ", 1)[0]
    parts = re.split(r"\.|(?=\[\])", key)
    return any(".".join(parts[:i]).replace(".[]", "[]") in deprecated for i in range(1, len(parts) + 1))


def compare(bschema, hschema, bvalues, hvalues, deprecated):
    problems = []
    walk(bschema, hschema, bschema, hschema, "", problems)
    bflat, hflat = flatten(bvalues or {}), flatten(hvalues or {})
    for key, old in bflat.items():
        if key in VOLATILE:
            continue
        if key in hflat:
            if hflat[key] != old:
                problems.append(f"{key}: default changed from {old!r} to {hflat[key]!r}")
        elif any(k.startswith(key + ".") for k in hflat):
            # The key now holds a map. An empty map that gained entries only adds defaults;
            # a scalar or list that became a map is a change.
            if old != {}:
                problems.append(f"{key}: default changed from {old!r} to a map")
        else:
            # Gone, or a map that became empty: each of its old defaults was removed.
            problems.append(f"{key}: default removed (was {old!r})")
    return [p for p in problems if not covered(p, deprecated)]


def parse_deprecations(text):
    """Table rows of docs/deprecations.md as {key: "Changed in" text}. Only the first column is read."""
    rows = {}
    for line in text.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")] if line.lstrip().startswith("|") else []
        if len(cells) < 2:
            continue
        for key in re.findall(r"`([A-Za-z0-9_.*\[\]-]+)`", cells[0]):
            rows[key] = cells[1]
    return rows


def active(rows, base, chart_version):
    """The keys whose row is newer than the base tag or equals the chart version.

    When the base is not a version (a branch or commit given with --base), every row counts.
    """
    bkey, ckey = version_key(base), version_key(chart_version)
    out = set()
    for key, changed in rows.items():
        k = version_key(changed)
        if bkey is None or (k is not None and (k > bkey or k == ckey)):
            out.add(key)
        elif k is None:
            print(f"schema-compat: WARN, {DEPRECATIONS} row `{key}` has no version in 'Changed in' ({changed!r})")
    return out


def git(root, *args):
    r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)
    return r.stdout if r.returncode == 0 else None


def chart_version(root):
    p = root / CHART
    return str((yaml.safe_load(p.read_text()) or {}).get("version", "")) if p.exists() else ""


def last_release(root, chart_ver):
    """The highest v* tag, by version, that is not newer than the chart version."""
    limit = version_key(chart_ver)
    tags = [t for t in (git(root, "tag", "-l", "v*") or "").split() if version_key(t)]
    tags = [t for t in tags if limit is None or version_key(t) <= limit]
    return max(tags, key=version_key, default="")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", help="git ref to compare with (default: the last release tag)")
    ap.add_argument("--root", default=str(pathlib.Path(__file__).resolve().parent.parent))
    args = ap.parse_args(argv)
    root = pathlib.Path(args.root)
    chart_ver = chart_version(root)
    base = args.base or last_release(root, chart_ver)
    if not base:
        if os.environ.get("CI"):
            print("schema-compat: FAIL, no v* tag found in CI. Check out with fetch-depth: 0, or pass --base.")
            return 1
        print("schema-compat: SKIP, no v* tag found (a shallow clone has no tags)")
        return 0
    bschema_text = git(root, "show", f"{base}:{SCHEMA}")
    if bschema_text is None:
        print(f"schema-compat: SKIP, {base} has no {SCHEMA}")
        return 0
    bvalues = yaml.safe_load(git(root, "show", f"{base}:{VALUES}") or "{}")
    hschema = json.loads((root / SCHEMA).read_text())
    hvalues = yaml.safe_load((root / VALUES).read_text())
    dep = root / DEPRECATIONS
    deprecated = active(parse_deprecations(dep.read_text()), base, chart_ver) if dep.exists() else set()
    problems = compare(json.loads(bschema_text), hschema, bvalues, hvalues, deprecated)
    for p in problems:
        print(f"schema-compat: {p}")
    if problems:
        print(f"schema-compat: {len(problems)} incompatible change(s) since {base}. "
              f"Undo them, or add a row for each key to {DEPRECATIONS}.")
        return 1
    print(f"schema-compat: OK, compatible with {base}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
