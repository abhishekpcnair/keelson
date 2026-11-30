#!/usr/bin/env python3
"""Check that the values schema and defaults stay compatible with the last release (#186).

Usage:
  hack/schema_compat.py                 compare with the newest v* tag reachable from HEAD
  hack/schema_compat.py --base <ref>    compare with any git ref

It compares charts/keelson/values.schema.json and values.yaml at the base ref with the working tree.
It fails on:
  - a removed property (also inside $ref, items and additionalProperties);
  - a narrowed type, or an enum/const that allows fewer values;
  - a changed or removed default in values.yaml.
A key passes when docs/deprecations.md names it, or one of its parents, in backticks.
It does not compare allOf, if/then, pattern or length rules. With no tag, or no schema at the base,
it prints SKIP and passes. Standard library and PyYAML only.
"""
import argparse
import json
import pathlib
import re
import subprocess
import sys

import yaml

SCHEMA = "charts/keelson/values.schema.json"
VALUES = "charts/keelson/values.yaml"
DEPRECATIONS = "docs/deprecations.md"
ANY = None  # no "type" keyword: every type is allowed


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
    return ANY if t is ANY else {t} if isinstance(t, str) else set(t)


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
            old = "any" if bt is ANY else ", ".join(sorted(bt))
            problems.append(f"{path}: type narrowed from {old} to {', '.join(sorted(ht))}")
        bv, hv = allowed(base), allowed(head)
        if hv is not None and (bv is None or not bv <= hv):
            gone = "any value" if bv is None else ", ".join(repr(json.loads(v)) for v in sorted(bv - hv))
            problems.append(f"{path}: enum narrowed, removed {gone}")
    hkids = children(head)
    for key, bchild in children(base).items():
        p = join(path, key)
        if key not in hkids:
            problems.append(f"{p}: property removed")
        else:
            walk(bchild, hkids[key], bschema, hschema, p, problems, bseen, hseen)


def flatten(values, path="", out=None):
    """Leaf defaults by dotted path. Lists and empty maps are leaves."""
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
        if key not in hflat:
            # A whole map that became empty or a leaf that became a map is a change, not a removal.
            if not any(k.startswith(key + ".") for k in hflat):
                problems.append(f"{key}: default removed (was {old!r})")
        elif hflat[key] != old:
            problems.append(f"{key}: default changed from {old!r} to {hflat[key]!r}")
    return [p for p in problems if not covered(p, deprecated)]


def parse_deprecations(text):
    """Every backticked dotted key in docs/deprecations.md."""
    return set(re.findall(r"`([A-Za-z0-9_.*\[\]-]+)`", text))


def git(root, *args):
    r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)
    return r.stdout if r.returncode == 0 else None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", help="git ref to compare with (default: newest v* tag reachable from HEAD)")
    ap.add_argument("--root", default=str(pathlib.Path(__file__).resolve().parent.parent))
    args = ap.parse_args(argv)
    root = pathlib.Path(args.root)
    base = args.base or (git(root, "describe", "--tags", "--abbrev=0", "--match", "v*") or "").strip()
    if not base:
        print("schema-compat: SKIP, no v* tag reachable from HEAD (a shallow clone has no tags)")
        return 0
    bschema_text = git(root, "show", f"{base}:{SCHEMA}")
    if bschema_text is None:
        print(f"schema-compat: SKIP, {base} has no {SCHEMA}")
        return 0
    bvalues = yaml.safe_load(git(root, "show", f"{base}:{VALUES}") or "{}")
    hschema = json.loads((root / SCHEMA).read_text())
    hvalues = yaml.safe_load((root / VALUES).read_text())
    dep = root / DEPRECATIONS
    deprecated = parse_deprecations(dep.read_text()) if dep.exists() else set()
    problems = compare(json.loads(bschema_text), hschema, bvalues, hvalues, deprecated)
    for p in problems:
        print(f"schema-compat: {p}")
    if problems:
        print(f"schema-compat: {len(problems)} incompatible change(s) since {base}. "
              f"Undo them, or name each key in {DEPRECATIONS}.")
        return 1
    print(f"schema-compat: OK, compatible with {base}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
