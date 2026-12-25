#!/usr/bin/env bash
# Offline test (#441): the HelmRelease example in docs/flux.md has exactly the settings that were decided,
# and the version of the helm install lines. E2E_INSTALL=helmrelease applies this example on a cluster
# (lib/engine_flux_parent.py), so users read the text that was run. Run by `make rules`; needs no cluster.
set -euo pipefail
# shellcheck source=tests/e2e/lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
page="$E2E_ROOT/docs/flux.md"
parent="$E2E_ROOT/tests/e2e/lib/engine_flux_parent.py"
tmp=$(mktemp -d)
# shellcheck disable=SC2016  # expanded at exit, on purpose
on_exit 'rm -rf "$tmp"'
fails=0
# expect <name> <got> <want>
expect() {
  if [[ "$2" == "$3" ]]; then echo "ok   $1"; else echo "FAIL $1: got '$2', want '$3'"; fails=$((fails + 1)); fi
}

out="$(python3 "$parent" check "$page" 2>&1)" || { echo "FAIL docs/flux.md: the HelmRelease example is not as decided:"; echo "$out"; exit 1; }
echo "ok   the example in docs/flux.md has the decided settings and the version of the helm lines"

# The test itself must notice each change. bad <name> <sed expression> <text the message must have>
bad() {
  local out
  sed -E "$2" "$page" >"$tmp/page.md"
  if cmp -s "$page" "$tmp/page.md"; then echo "FAIL $1: the change did not apply"; fails=$((fails + 1)); return; fi
  if out="$(python3 "$parent" check "$tmp/page.md" 2>&1)"; then echo "FAIL $1 passes"; fails=$((fails + 1)); return; fi
  if [[ "$out" == *"$3"* ]]; then echo "ok   $1 fails"; else echo "FAIL $1: the message is '$out', want '$3' in it"; fails=$((fails + 1)); fi
}
bad "another tag than the helm lines" 's/^    tag: .*/    tag: 0.0.1/' "OCIRepository spec"
bad "a helm line with another version" '0,/--version [0-9.]+/s//--version 0.0.1/' "2 chart and version pairs"
bad "a version range" 's/^    tag: (.*)/    semver: ">=\1"/' "OCIRepository spec"
bad "a floating version" 's/^    tag: .*/    tag: latest/; s/--version [0-9.]+/--version latest/' "not an exact release"
bad "install.remediation.retries" 's/^  install:$/  install:\n    remediation: {retries: 3}/' "HelmRelease spec"
bad "upgrade.remediation" 's/^  upgrade:$/  upgrade:\n    remediation: {retries: 3}/' "HelmRelease spec"
bad "no disableWait" '/^    disableWait: true$/d' "HelmRelease spec"
bad "the default strategy" '/^    strategy: \{name: RetryOnFailure/d' "HelmRelease spec"
bad "driftDetection" 's/^  chartRef:$/  driftDetection: {mode: enabled}\n  chartRef:/' "HelmRelease spec"
bad "targetNamespace" 's/^  chartRef:$/  targetNamespace: kubeflow\n  chartRef:/' "HelmRelease spec"
bad "the prune annotation" '/^kind: HelmRelease$/,/^spec:$/s/^  namespace: flux-system$/&\n  annotations: {kustomize.toolkit.fluxcd.io\/prune: disabled}/' "HelmRelease metadata"
bad "another name" '/^kind: HelmRelease$/,/^spec:$/s/^  name: keelson$/  name: kubeflow/' "HelmRelease metadata"
bad "another engine" 's/^      engine: flux$/      engine: argocd/' "HelmRelease spec"
bad "no example" '/^kind: HelmRelease$/d' "0 yaml blocks with a HelmRelease"
bad "the example under another heading" 's/^## Install from Git with a HelmRelease$/## Other/' "0 yaml blocks with a HelmRelease"

# What the e2e applies: only url, ref.tag, insecure and values differ from the example.
python3 - "$parent" "$page" "$E2E_ROOT/tests/golden/profiles/values.yaml" <<'PY' || fails=$((fails + 1))
import importlib.util, sys, yaml
spec = importlib.util.spec_from_file_location("parent", sys.argv[1])
parent = importlib.util.module_from_spec(spec)
spec.loader.exec_module(parent)
text, scenario = open(sys.argv[2]).read(), yaml.safe_load(open(sys.argv[3]))
doc_source, doc_release = parent.example(text)
source, release = yaml.safe_load_all(parent.e2e(text, scenario, "registry.test:5000/charts", "0.6.1-e2e.7.gabc", "flux-system"))
fails = 0
def expect(name, got, want):
    global fails
    print(("ok   " if got == want else f"FAIL (got {got!r}, want {want!r}) ") + name)
    fails += got != want
spec_now = dict(source["spec"])
expect("e2e: the source is on the e2e registry, at the chart under test, over plain HTTP",
       (spec_now.pop("url"), spec_now.pop("insecure"), spec_now.pop("ref")),
       ("oci://registry.test:5000/charts/keelson", True, {"tag": "0.6.1-e2e.7.gabc"}))
expect("e2e: nothing else of the source differs", (spec_now, source["metadata"]),
       ({k: v for k, v in doc_source["spec"].items() if k not in ("url", "ref")}, doc_source["metadata"]))
values = release["spec"].pop("values")
doc_release["spec"].pop("values")
expect("e2e: nothing of the HelmRelease differs but the values", release, doc_release)
expect("e2e: the values are the scenario, the self source without a revision, and engine flux", values,
       {**scenario, "keelson": {"selfSource": {"repoURL": "registry.test:5000/charts", "insecure": True}}, "gitops": {"engine": "flux"}})
for name, args, message in [
        ("another namespace", (scenario, "r", "1.0.0", "gitops"), "another namespace is not tested"),
        ("a scenario with targetRevision", ({"keelson": {"selfSource": {"targetRevision": "1.0.0"}}}, "r", "1.0.0", "flux-system"), "leave it empty")]:
    try:
        parent.e2e(text, *args)
        got = "passed"
    except parent.ExampleError as e:
        got = message if message in str(e) else str(e)
    expect(f"e2e: {name} is refused", got, message)
sys.exit(1 if fails else 0)
PY
if (( fails )); then echo "$fails test(s) failed" >&2; exit 1; fi
echo "test_docs_flux_helmrelease.sh: all passed"
