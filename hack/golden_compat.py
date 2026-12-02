#!/usr/bin/env python3
"""Check that the golden values of the last release still render with the current chart (#240).

Usage:
  hack/golden_compat.py                 check the last release (the same base as schema_compat.py)
  hack/golden_compat.py --base <ref>    check the golden values at any git ref

For each tests/golden/<scenario>/values.yaml at the base ref, it runs
  helm template keelson charts/keelson -f <file>
against the chart in the working tree. It fails when one of them no longer renders (a schema or
template error). It renders every scenario and lists each failure before it exits.

It does not compare the output with the old expected.yaml. Output may change between releases;
golden-check covers the current output. It does not run kubeconform or check_rules.py on the output.

Skips: a docs/deprecations.md row whose first column is `golden/<scenario>` skips that scenario.
The row counts under the same rule as key rows in schema_compat.py: its "Changed in" version is newer
than the base, or equals the chart version. It warns about an active row for a scenario that the base
does not have, or for a scenario that renders fine. A row whose "Changed in" is not a version skips nothing.

With no tag, or no tests/golden at the base, it prints SKIP and passes. When the CI variable is set,
no tag is found (and no --base), or the base has no scenario with a values.yaml, it fails.
Standard library and PyYAML only.
"""
import argparse
import os
import pathlib
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from schema_compat import DEPRECATIONS, active, chart_version, git, last_release, version_key  # noqa: E402

GOLDEN = "tests/golden"
ROW = re.compile(r"`(golden/[A-Za-z0-9_.-]+)`")


def parse_golden_rows(text):
    """`golden/<scenario>` rows of docs/deprecations.md as {"golden/<name>": "Changed in" text}."""
    rows = {}
    for line in text.splitlines():
        if not line.lstrip().startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 2:
            continue
        for key in ROW.findall(cells[0]):
            rows[key] = cells[1]
    return rows


def helm_render(root, values_file):
    """Render like the Makefile golden target. Keep the two commands the same.

    Returns None on success, or helm's error text. Raises OSError (FileNotFoundError) without helm.
    """
    r = subprocess.run(["helm", "template", "keelson", "charts/keelson", "-f", str(values_file)],
                       cwd=root, capture_output=True, text=True)
    return None if r.returncode == 0 else (r.stderr or r.stdout or f"exit code {r.returncode}")


def scenarios(root, base):
    """{name: values.yaml text} at the base, or None when the base has no tests/golden."""
    listing = git(root, "ls-tree", "-d", "--name-only", f"{base}:{GOLDEN}")
    if listing is None:
        return None
    out = {}
    for name in listing.split():
        text = git(root, "show", f"{base}:{GOLDEN}/{name}/values.yaml")
        if text is not None:
            out[name] = text
    return out


def main(argv=None, render=helm_render):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", help="git ref to read golden values from (default: the last release tag)")
    ap.add_argument("--root", default=str(pathlib.Path(__file__).resolve().parent.parent))
    args = ap.parse_args(argv)
    root = pathlib.Path(args.root)
    ci = bool(os.environ.get("CI"))
    chart_ver = chart_version(root)
    base = args.base or last_release(root, chart_ver)
    if not base:
        if ci:
            print("golden-compat: FAIL, no v* tag found in CI. Check out with fetch-depth: 0, or pass --base.")
            return 1
        print("golden-compat: SKIP, no v* tag found (a shallow clone has no tags)")
        return 0
    found = scenarios(root, base)
    if found is None:
        print(f"golden-compat: SKIP, {base} has no {GOLDEN}")
        return 0
    if not found:
        if ci:
            print(f"golden-compat: FAIL, {base} has no scenario with a values.yaml under {GOLDEN}")
            return 1
        print(f"golden-compat: SKIP, {base} has no scenario with a values.yaml under {GOLDEN}")
        return 0
    dep = root / DEPRECATIONS
    rows = parse_golden_rows(dep.read_text()) if dep.exists() else {}
    for key, changed in sorted(rows.items()):
        if version_key(changed) is None:
            print(f"golden-compat: WARN, row `{key}` has no version in 'Changed in' ({changed!r}); it skips nothing")
    skips = active({k: v for k, v in rows.items() if version_key(v) is not None}, base, chart_ver)
    for key in sorted(skips):
        if key.split("/", 1)[1] not in found:
            print(f"golden-compat: WARN, {DEPRECATIONS} row `{key}` names no scenario at {base}")
    failures, skipped = [], 0
    with tempfile.TemporaryDirectory() as tmp:
        for name in sorted(found):
            f = pathlib.Path(tmp) / f"{name}.yaml"
            f.write_text(found[name])
            try:
                err = render(root, f)
            except FileNotFoundError:
                print("golden-compat: FAIL, helm is not on PATH. Install helm to run this check.")
                return 1
            except OSError as e:
                print(f"golden-compat: FAIL, could not run helm: {e}")
                return 1
            row = f"golden/{name}"
            if row in skips and err is None:
                print(f"golden-compat: WARN, {name} renders fine; the {DEPRECATIONS} row `{row}` is not needed")
            elif row in skips:
                skipped += 1
                print(f"golden-compat: SKIP {name} ({DEPRECATIONS} row `{row}`)")
            elif err is not None:
                lines = err.strip().splitlines()[:5] or ["(no output)"]
                failures.append(name)
                print(f"golden-compat: {name} (from {base}) no longer renders: " + "\n    ".join(lines))
    if failures:
        print(f"golden-compat: {len(failures)} scenario(s) from {base} no longer render. Undo the change, or add a "
              f"`golden/<scenario>` row to {DEPRECATIONS}. A removed or narrowed key also needs its own key row "
              "for schema-compat.")
        return 1
    print(f"golden-compat: OK, {len(found) - skipped} scenario(s) from {base} render, {skipped} skipped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
