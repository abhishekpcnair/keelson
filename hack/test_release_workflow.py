"""Checks that the release workflow attests the image list with Keelson's own predicate type (#229).

Run: python3 -m unittest hack/test_release_workflow.py

The type is a permanent URI once a release uses it: verifiers match the string. So the workflow,
the schema page and the docs site's address must agree, and no image-list call may fall back to
`--type custom`.
"""
import pathlib
import re
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
WORKFLOW = ROOT / ".github/workflows/release.yaml"
PAGE = ROOT / "docs/attestation/image-list/v1.md"
MKDOCS = ROOT / "mkdocs.yml"
README = ROOT / "README.md"
ENV = "IMAGE_LIST_PREDICATE_TYPE"
USE = '--type "$' + ENV + '"'


def predicate_type(workflow):
    """The workflow-level value of IMAGE_LIST_PREDICATE_TYPE, or None."""
    return (workflow.get("env") or {}).get(ENV)


def run_lines(workflow):
    """Every line of every step's `run`, across all jobs."""
    for job in (workflow.get("jobs") or {}).values():
        for step in job.get("steps") or []:
            for line in str(step.get("run") or "").splitlines():
                yield line.strip()


def problems(workflow, page_text, site_url):
    """What is wrong with the image-list attestation setup; empty when it is right."""
    out = []
    uri = predicate_type(workflow)
    if not uri:
        return [f"no workflow-level env {ENV}"]
    if not re.fullmatch(r"https://\S+/v[0-9]+", uri):
        out.append(f"{ENV} must start with https:// and end in /v<n>: {uri}")
    want = site_url.rstrip("/") + "/attestation/image-list/v" + uri.rsplit("/v", 1)[-1]
    if uri != want:
        out.append(f"{ENV} is not the schema page's address on the docs site: {uri} != {want}")
    if uri not in page_text:
        out.append(f"the schema page does not name {uri}")
    attests = 0
    for line in run_lines(workflow):
        if "--type custom" in line:
            out.append(f"--type custom is left: {line}")
        if " attest " in f" {line} " and "images.json" in line:
            attests += 1
            if USE not in line:
                out.append(f"an image-list attest does not use {USE}: {line}")
    if attests < 2:
        out.append(f"expected the image-list attest in the publish and dry-run paths, found {attests}")
    dry = [line for line in run_lines(workflow) if "verify-attestation" in line and USE in line]
    if not dry:
        out.append(f"no verify-attestation uses {USE}")
    return out


def load():
    workflow = yaml.safe_load(WORKFLOW.read_text())
    page = PAGE.read_text() if PAGE.exists() else ""
    site_url = yaml.safe_load(MKDOCS.read_text())["site_url"]
    return workflow, page, site_url


GOOD = """
env:
  IMAGE_LIST_PREDICATE_TYPE: https://example.github.io/k/attestation/image-list/v1
jobs:
  publish:
    steps:
      - run: |
          hack/cosign_retry.sh attest --yes --type "$IMAGE_LIST_PREDICATE_TYPE" --predicate dist/images.json "$ref"
  dry:
    steps:
      - run: |
          hack/cosign_retry.sh attest --yes "${flags[@]}" --type "$IMAGE_LIST_PREDICATE_TYPE" --predicate dist/images.json "$ref"
          cosign verify-attestation "${verify[@]}" --type "$IMAGE_LIST_PREDICATE_TYPE" "$ref"
"""
SITE = "https://example.github.io/k/"
PAGE_OK = "Type: `https://example.github.io/k/attestation/image-list/v1`"


class Fixtures(unittest.TestCase):
    def test_good(self):
        self.assertEqual(problems(yaml.safe_load(GOOD), PAGE_OK, SITE), [])

    def test_no_env(self):
        wf = yaml.safe_load(GOOD)
        del wf["env"]
        self.assertTrue(problems(wf, PAGE_OK, SITE))

    def test_one_custom_left(self):
        wf = yaml.safe_load(GOOD.replace('--type "$IMAGE_LIST_PREDICATE_TYPE" --predicate dist/images.json "$ref"\n  dry',
                                          '--type custom --predicate dist/images.json "$ref"\n  dry'))
        out = problems(wf, PAGE_OK, SITE)
        self.assertTrue(any("custom" in p for p in out), out)

    def test_custom_verify_left(self):
        wf = yaml.safe_load(GOOD.replace('verify-attestation "${verify[@]}" --type "$IMAGE_LIST_PREDICATE_TYPE"',
                                          'verify-attestation "${verify[@]}" --type custom'))
        self.assertTrue(problems(wf, PAGE_OK, SITE))

    def test_page_mismatch(self):
        out = problems(yaml.safe_load(GOOD), "Type: `https://example.github.io/k/attestation/image-list/v2`", SITE)
        self.assertTrue(any("schema page" in p for p in out), out)

    def test_site_mismatch(self):
        out = problems(yaml.safe_load(GOOD), PAGE_OK, "https://other.example/")
        self.assertTrue(any("docs site" in p for p in out), out)

    def test_not_versioned(self):
        wf = yaml.safe_load(GOOD.replace("image-list/v1", "image-list/latest"))
        self.assertTrue(problems(wf, PAGE_OK.replace("v1", "latest"), SITE))


class Repo(unittest.TestCase):
    def test_release_workflow(self):
        self.assertEqual(problems(*load()), [])

    def test_readme_names_the_type(self):
        uri = predicate_type(load()[0])
        self.assertIn(f"--type {uri}", README.read_text())


if __name__ == "__main__":
    unittest.main()
