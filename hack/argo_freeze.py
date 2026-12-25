#!/usr/bin/env python3
"""Check that ArgoCD output and NOTES did not change since a baseline tag (#382).

Usage:
  hack/argo_freeze.py                    baseline: the tag in tests/argo-freeze/BASELINE
  hack/argo_freeze.py --baseline <tag>   any other release tag

It exports the chart and tests/golden/*/values.yaml at the baseline tag, and sets `version` and
`appVersion` in the exported Chart.yaml to those of the working tree. Then, for each baseline scenario,
it renders the baseline chart and the working tree chart with the baseline's values. The bytes must be equal.

  manifests: `helm template`, the same command as the Makefile golden target
  NOTES:     the text after `NOTES:` in `helm install --dry-run=client` (the header has a timestamp)

When the working tree's schema has `gitops.engine`, the working tree chart also renders with
`--set gitops.engine=argocd`, and must give the same bytes again. The baseline chart gets that key too when its
own schema has it (from v0.6.0). A baseline without it renders ArgoCD only, so its default render is the reference.
A scenario whose own values select flux is compared with gitops.engine=argocd only: Flux output may change.

Scenarios that only the working tree has are not compared. There is no list of expected differences and
no SKIP: a missing tag, scenario or tool fails. Standard library only.
"""
import argparse
import concurrent.futures
import difflib
import io
import json
import os
import pathlib
import re
import subprocess
import sys
import tarfile
import tempfile

CHART = "charts/keelson"
GOLDEN = "tests/golden"
BASELINE = "tests/argo-freeze/BASELINE"
ENGINE = ("--set", "gitops.engine=argocd")
DIFF_LINES = 20


class FreezeError(Exception):
    """The comparison could not run."""


def run(cmd, cwd=None):
    # No kubeconfig: a render that needs a cluster must fail, not read the caller's cluster.
    env = {**os.environ, "KUBECONFIG": os.devnull}
    try:
        r = subprocess.run([str(c) for c in cmd], cwd=cwd, env=env, capture_output=True)
    except OSError as e:
        raise FreezeError(f"could not run {cmd[0]}: {e}") from e
    if r.returncode:
        err = (r.stderr or r.stdout).decode(errors="replace").strip()
        raise FreezeError(f"`{' '.join(map(str, cmd[:2]))}` failed: {err or f'exit code {r.returncode}'}")
    return r.stdout


def export(root, tag, dest):
    """Write the chart and the golden scenarios at the tag into dest."""
    try:
        data = run(["git", "archive", "--format=tar", f"refs/tags/{tag}", CHART, GOLDEN], cwd=root)
    except FreezeError as e:
        raise FreezeError(f"cannot read baseline tag {tag!r} (git fetch --tags, or fetch-depth: 0 in CI): {e}") from e
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        tar.extractall(dest, filter="data")


def force_version(baseline_chart, head_chart):
    """Copy the `version` and `appVersion` lines of the head Chart.yaml into the baseline's."""
    target = baseline_chart / "Chart.yaml"
    text, head = target.read_text(), (head_chart / "Chart.yaml").read_text()
    for key in ("version", "appVersion"):
        line = re.compile(rf"^{key}:.*$", re.M)
        found = line.findall(head)
        if len(found) != 1 or len(line.findall(text)) != 1:
            raise FreezeError(f"Chart.yaml needs exactly one `{key}:` line on both sides")
        text = line.sub(lambda _: found[0], text)
    target.write_text(text)


def knows_engine(chart):
    """True when the chart's schema has gitops.engine. A `gitops` key without a readable `engine` fails."""
    props = json.loads((chart / "values.schema.json").read_text()).get("properties", {})
    if "gitops" not in props:
        return False
    if "engine" not in props["gitops"].get("properties", {}):
        raise FreezeError("values.schema.json has `gitops` but no `gitops.properties.engine`")
    return True


def notes(output):
    """The bytes after the `NOTES:` line of `helm install --dry-run=client` output."""
    parts = re.split(rb"^NOTES:\n", output, maxsplit=1, flags=re.M)
    if len(parts) != 2 or not parts[1].strip():
        raise FreezeError("no NOTES in the `helm install --dry-run=client` output")
    return parts[1]


def render(chart, values, extra=()):
    """{"manifests": bytes, "NOTES": bytes}. Keep the template command the same as the Makefile golden target."""
    args = ["keelson", chart, "-f", values, *extra]
    return {"manifests": run(["helm", "template", *args]),
            "NOTES": notes(run(["helm", "install", *args, "--dry-run=client"]))}


def diff(old, new):
    a, b = (x.decode(errors="replace").splitlines(keepends=True) for x in (old, new))
    lines = [line.rstrip("\n") for line in difflib.unified_diff(a, b, "baseline", "head", n=1)]
    more = [f"... {len(lines) - DIFF_LINES} more diff lines"] if len(lines) > DIFF_LINES else []
    return "\n".join("    " + line for line in lines[:DIFF_LINES] + more)


def compare(name, base_chart, head_chart, values, modes, base_engine):
    """Failure messages for one scenario. base_engine: the baseline chart accepts gitops.engine."""
    try:
        own = render(base_chart, values)
        argo = render(base_chart, values, ENGINE) if base_engine else own
    except FreezeError as e:
        return [f"{name}: baseline chart: {e}"]
    out = []
    for mode, extra in modes:
        if not extra and own != argo:
            continue   # the scenario's own values select flux
        want = argo if extra else own
        try:
            got = render(head_chart, values, extra)
        except FreezeError as e:
            out.append(f"{name} ({mode}): head chart: {e}")
            continue
        out += [f"{name} ({mode}): {part} differ from the baseline\n{diff(want[part], got[part])}"
                for part in want if want[part] != got[part]]
    return out


def check(root, tag, tmp):
    """Compare every baseline scenario. Returns the failure messages."""
    export(root, tag, tmp)
    base_chart, head_chart = tmp / CHART, root / CHART
    force_version(base_chart, head_chart)
    modes, base_engine = [("default engine", ())], knows_engine(base_chart)
    if knows_engine(head_chart):
        modes.append(("gitops.engine=argocd", ENGINE))
    else:
        print("argo-freeze: the schema has no gitops.engine; only the default render runs")
    print(f"argo-freeze: baseline {tag}, head modes: {', '.join(m for m, _ in modes)}")

    names = sorted(d.name for d in (tmp / GOLDEN).iterdir() if d.is_dir())
    if not names:
        raise FreezeError(f"{tag} has no scenario under {GOLDEN}")
    failures, ready = [], []
    for name in names:
        missing = [side for side, top in (("baseline", tmp), ("head", root))
                   if not (top / GOLDEN / name / "values.yaml").is_file()]
        if missing:
            failures.append(f"{name}: no values.yaml in {' and '.join(missing)}")
        else:
            ready.append(name)
    with concurrent.futures.ThreadPoolExecutor(max_workers=os.cpu_count() or 2) as pool:
        jobs = [pool.submit(compare, n, base_chart, head_chart, tmp / GOLDEN / n / "values.yaml", modes, base_engine)
                for n in ready]
        for job in jobs:
            failures += job.result()
    print(f"argo-freeze: compared {len(ready)} scenarios (baseline has {len(names)})")
    return failures


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--baseline", help=f"release tag to compare with (default: the tag in {BASELINE})")
    ap.add_argument("--root", default=str(pathlib.Path(__file__).resolve().parent.parent))
    args = ap.parse_args(argv)
    root = pathlib.Path(args.root).resolve()
    try:
        tag = args.baseline or (root / BASELINE).read_text().strip()
        if not tag:
            raise FreezeError(f"{BASELINE} is empty")
        with tempfile.TemporaryDirectory() as tmp:
            failures = check(root, tag, pathlib.Path(tmp))
    except (FreezeError, OSError, ValueError) as e:
        print(f"argo-freeze: FAIL, {e}")
        return 1
    for f in failures:
        print(f"argo-freeze: FAIL {f}")
    if failures:
        print("argo-freeze: ArgoCD output changed. Undo the change, or ask the maintainer.")
        return 1
    print("argo-freeze: OK, manifests and NOTES are equal")
    return 0


if __name__ == "__main__":
    sys.exit(main())
