#!/usr/bin/env python3
"""The HelmRelease example of docs/flux.md (#441): the text a user copies is the text the e2e applies.

  check <docs/flux.md>   fail unless the example has exactly the settings that were decided
  e2e <docs/flux.md> <scenario values> <registry path> <chart version> <namespace>
                         print the example as E2E_INSTALL=helmrelease applies it

The example is the one ```yaml block with a HelmRelease under the heading HEADING.
"""
import re
import sys

import yaml

HEADING = "## Install from Git with a HelmRelease"
HELM_LINE = re.compile(r"helm (?:install|upgrade) keelson (oci://\S+) --version (\S+)")
ACTION = {"disableWait": True, "strategy": {"name": "RetryOnFailure", "retryInterval": "1m"}}
LAYER = {"mediaType": "application/vnd.cncf.helm.chart.content.v1.tar+gzip", "operation": "copy"}


class ExampleError(ValueError):
    pass


def example(text):
    """The source and the HelmRelease of the example, as two dicts."""
    blocks, on, fence = [], False, None
    for line in text.splitlines():
        if fence is None and re.match(r"#+ ", line):
            on = line == HEADING
        elif fence is None and on and line == "```yaml":
            fence = []
        elif fence is not None and line == "```":
            blocks.append("\n".join(fence))
            fence = None
        elif fence is not None:
            fence.append(line)
    blocks = [b for b in blocks if re.search(r"^kind: HelmRelease$", b, re.M)]
    if len(blocks) != 1:
        raise ExampleError(f'{len(blocks)} yaml blocks with a HelmRelease under "{HEADING}", want 1')
    docs = [d for d in yaml.safe_load_all(blocks[0]) if d]
    if [d.get("kind") for d in docs] != ["OCIRepository", "HelmRelease"]:
        raise ExampleError("the example must be one OCIRepository, then one HelmRelease")
    return docs


def check(text):
    """Every problem of the example, as a list of lines. Empty: the example is as decided."""
    source, release = example(text)
    pins = set(HELM_LINE.findall(text))
    problems = []

    def want(what, got, wanted):
        if got != wanted:
            problems.append(f"{what}: got {got!r}, want {wanted!r}")

    if len(pins) != 1:
        problems.append(f"the helm install and upgrade lines name {len(pins)} chart and version pairs, want 1: {sorted(pins)}")
        return problems
    url, version = next(iter(pins))
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
        problems.append(f"the version of the helm lines is not an exact release: {version!r}")
    for kind, obj in (("OCIRepository", source), ("HelmRelease", release)):
        want(f"{kind} metadata", obj.get("metadata"), {"name": "keelson", "namespace": "flux-system"})
    # The tag of the helm lines, so a release bump changes both. A tag only: no semver range (hard rule 3).
    want("OCIRepository spec", source.get("spec"), {"interval": "60m", "url": url, "ref": {"tag": version}, "layerSelector": LAYER})
    # Exactly these keys: no remediation, no targetNamespace, no serviceAccountName, no driftDetection.
    want("HelmRelease spec", release.get("spec"), {
        "interval": "30m", "chartRef": {"kind": "OCIRepository", "name": "keelson"},
        "install": ACTION, "upgrade": ACTION, "values": {"gitops": {"engine": "flux"}}})
    return problems


def merge(base, over):
    for key, value in over.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            merge(base[key], value)
        else:
            base[key] = value
    return base


def e2e(text, scenario, repo, version, namespace):
    """The example for the e2e registry. Only url, ref.tag, insecure and values differ from the docs."""
    source, release = example(text)
    if namespace != release["metadata"]["namespace"]:
        raise ExampleError(f"the example is for namespace {release['metadata']['namespace']}, the Flux controllers "
                           f"of this run are in {namespace}: another namespace is not tested")
    source["spec"].update({"url": f"oci://{repo}/keelson", "insecure": True})
    source["spec"]["ref"]["tag"] = version
    # keelson.selfSource.targetRevision stays empty, as a user leaves it: the chart source of the
    # children then comes from the version that helm-controller passes in.
    values = merge(dict(scenario or {}), {"keelson": {"selfSource": {"repoURL": repo, "insecure": True}}})
    if values["keelson"]["selfSource"].get("targetRevision"):
        raise ExampleError("the scenario sets keelson.selfSource.targetRevision: leave it empty in helmrelease mode")
    release["spec"]["values"] = merge(values, release["spec"].get("values") or {})
    return yaml.safe_dump_all([source, release], sort_keys=False)


def main(argv):
    try:
        with open(argv[2]) as f:
            text = f.read()
        if argv[1] == "check" and len(argv) == 3:
            problems = check(text)
            for p in problems:
                print(p, file=sys.stderr)
            return 1 if problems else 0
        if argv[1] == "e2e" and len(argv) == 7:
            with open(argv[3]) as f:
                scenario = yaml.safe_load(f)
            print(e2e(text, scenario, *argv[4:7]), end="")
            return 0
    except (ExampleError, OSError, yaml.YAMLError) as e:
        print(f"engine_flux_parent.py: {e}", file=sys.stderr)
        return 1
    except IndexError:
        pass
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
