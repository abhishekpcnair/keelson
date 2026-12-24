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


def steps(workflow):
    """Every step once. YAML aliases (the dry-run job reuses publish's steps) are counted once."""
    seen = set()
    for job in (workflow.get("jobs") or {}).values():
        listed = job.get("steps") or []
        if id(listed) in seen:
            continue
        seen.add(id(listed))
        yield from listed


def commands(step):
    """The step's `run` as commands: continuation lines (a trailing backslash) joined."""
    return [line.strip() for line in str(step.get("run") or "").replace("\\\n", " ").splitlines()]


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
    attests = {}
    verified = False
    for job in (workflow.get("jobs") or {}).values():
        if ENV in (job.get("env") or {}):
            out.append(f"a job sets its own {ENV}")
    for step in steps(workflow):
        if ENV in (step.get("env") or {}):
            out.append(f"a step sets its own {ENV}: {step.get('name')}")
        for line in commands(step):
            if "--type custom" in line:
                out.append(f"--type custom is left: {line}")
            if " attest " in f" {line} " and "images.json" in line:
                key = str(step.get("if", "")).replace(" ", "")
                attests[key] = attests.get(key, 0) + 1
                if USE not in line:
                    out.append(f"an image-list attest does not use {USE}: {line}")
            if "verify-attestation" in line and USE in line:
                verified = True
    for path in ("false", "true"):
        n = attests.get(f"env.DRY_RUN=='{path}'", 0)
        if n != 1:
            out.append(f"expected one image-list attest in the step with DRY_RUN == '{path}', found {n}")
    if not verified:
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
    steps: &steps
      - if: env.DRY_RUN == 'false'
        run: |
          hack/cosign_retry.sh attest --yes --type "$IMAGE_LIST_PREDICATE_TYPE" \\
            --predicate dist/images.json "$ref"
      - if: env.DRY_RUN == 'true'
        run: |
          hack/cosign_retry.sh attest --yes "${flags[@]}" --type "$IMAGE_LIST_PREDICATE_TYPE" --predicate dist/images.json "$ref"
          cosign verify-attestation "${verify[@]}" --type "$IMAGE_LIST_PREDICATE_TYPE" "$ref"
  dry-run:
    steps: *steps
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

    def test_continued_attest_on_custom(self):
        wf = yaml.safe_load(GOOD.replace('--type "$IMAGE_LIST_PREDICATE_TYPE" \\', '--type custom \\'))
        out = problems(wf, PAGE_OK, SITE)
        self.assertTrue(any("custom" in p for p in out), out)

    def test_publish_attest_missing(self):
        lines = GOOD.splitlines()
        i = next(n for n, line in enumerate(lines) if "attest --yes --type" in line)
        wf = yaml.safe_load("\n".join(lines[:i] + ["          true"] + lines[i + 2:]))
        out = problems(wf, PAGE_OK, SITE)
        self.assertTrue(any("DRY_RUN == 'false'" in p for p in out), out)

    def test_dry_run_attest_missing(self):
        wf = yaml.safe_load(GOOD.replace('hack/cosign_retry.sh attest --yes "${flags[@]}"', 'echo'))
        out = problems(wf, PAGE_OK, SITE)
        self.assertTrue(any("DRY_RUN == 'true'" in p for p in out), out)

    def test_step_override(self):
        wf = yaml.safe_load(GOOD)
        wf["jobs"]["publish"]["steps"][0]["env"] = {ENV: "custom"}
        out = problems(wf, PAGE_OK, SITE)
        self.assertTrue(any("step sets" in p for p in out), out)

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

    def test_dry_run_paths_cover_the_modules_list_images_imports(self):
        """#409: a change to one of them can change the image list, so it needs the dry run."""
        paths = yaml.safe_load(WORKFLOW.read_text())[True]["pull_request"]["paths"]  # YAML reads `on` as True
        imports = re.findall(r"^import (\w+)", (ROOT / "hack/list_images.py").read_text(), re.M)
        needed = {f"hack/{m}.py" for m in imports if (ROOT / f"hack/{m}.py").is_file()}
        self.assertIn("hack/rendered_modules.py", needed)
        self.assertEqual(sorted(needed - set(paths)), [])

    def test_readme_names_the_type(self):
        uri = predicate_type(load()[0])
        self.assertIn(f"--type {uri}", README.read_text())


if __name__ == "__main__":
    unittest.main()
