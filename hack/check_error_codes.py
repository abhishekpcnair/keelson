#!/usr/bin/env python3
"""Check the KSN-NNN error-code catalogue against the scripts that print the codes (#212).

Usage:
  hack/check_error_codes.py [--repo <dir>]

The catalogue is docs/troubleshooting/codes.md. Each code is one section:

  ## KSN-001: <short title>
  **Cause.** ...
  **Check.** ...
  **Fix.** ...

A code is used when a script calls the helper from hack/lib/ksn.sh: `ksn KSN-001 "<message>"`.

Checks:
  E1  Every used code has a section in the catalogue.
  E2  Every section is used, unless it is retired: its first non-empty line starts with **Retired.**
      (codes are never reused or renumbered, so a retired code keeps its section).
  E3  A retired code is not used.
  E4  Codes are used only in USER_FACING files (not in smoke tests).
  E5  Each section has **Cause.**, **Check.** and **Fix.**, unless it is retired.
  E6  Section headings are well formed (KSN- and three digits), unique and in ascending order.
  E7  A KSN- code in a scanned script is either a `ksn` call or in a comment (comment lines are skipped).
  E8  A KSN- code named in a doc (docs/**/*.md, README.md, CONTRIBUTING.md, CHANGELOG.md,
      changes/*.md) has a section. In the catalogue itself, fenced code blocks are skipped, so
      examples may show a code that does not exist yet.
Exit code 1 if any check fails.
"""
import argparse
import pathlib
import re
import sys

CATALOGUE = "docs/troubleshooting/codes.md"
# Scripts that may print a code: the user-facing paths of Advisor decision S12. Add doctor and demo
# here when they exist. A code printed from a non-script entry point (a Makefile recipe, a
# workflow step) must be found too: the Makefile and hack/mk/*.mk are scanned; add other such files to SCAN_FILES.
USER_FACING = frozenset({
    "hack/kind-up.sh",
    "hack/status.sh",
    "tests/e2e/run.sh",
    "tests/e2e/prune_protection.sh",
})
# Where to look for uses. tests/golden holds rendered YAML only.
SCAN_DIRS = ("hack", "tests")
SCAN_FILES = ("Makefile",)
SCAN_SKIP_DIRS = ("tests/golden",)
SCAN_SUFFIXES = {".sh", ".py", ".mk", ""}
# This checker and its tests name codes in examples.
SCAN_SKIP_FILES = frozenset({"hack/check_error_codes.py", "hack/test_check_error_codes.py", "hack/lib/ksn.sh"})

CODE_RE = re.compile(r"^KSN-[0-9]{3}$")
# A digit first, so prose placeholders such as KSN-NNN are not codes.
TOKEN_RE = re.compile(r"\bKSN-[0-9][0-9A-Za-z]*")
CALL_RE = re.compile(r"\bksn\s+[\"']?(KSN-[0-9A-Za-z]*)")
HEADING_RE = re.compile(r"^##\s+(KSN-\S*?):?\s")
RETIRED = "**Retired.**"
REQUIRED = ("**Cause.**", "**Check.**", "**Fix.**")


def parse_catalogue(text):
    """Return ({code: {"line", "retired", "missing"}}, [errors])."""
    sections, errors, current, last = {}, [], None, None
    for n, line in enumerate(text.splitlines(), 1):
        if line.startswith("## "):
            current = None
            m = HEADING_RE.match(line + " ")
            if not m:
                if line.startswith("## KSN"):
                    errors.append(f"E6 {CATALOGUE}:{n}: heading must look like '## KSN-001: <title>': {line}")
                continue
            code = m.group(1)
            if not CODE_RE.match(code):
                errors.append(f"E6 {CATALOGUE}:{n}: {code} is not KSN- and three digits")
                continue
            if code in sections:
                errors.append(f"E6 {CATALOGUE}:{n}: {code} has two sections (codes are never reused)")
                continue
            if last is not None and code < last:
                errors.append(f"E6 {CATALOGUE}:{n}: {code} comes after {last}; keep codes in ascending order")
            last = code
            current = {"line": n, "body": []}
            sections[code] = current
        elif current is not None:
            current["body"].append(line)
    result = {}
    for code, s in sections.items():
        body = "\n".join(s["body"])
        first = next((ln.strip() for ln in s["body"] if ln.strip()), "")
        retired = first.startswith(RETIRED)
        missing = [] if retired else [r for r in REQUIRED if r not in body]
        if missing:
            errors.append(f"E5 {CATALOGUE}:{s['line']}: {code} has no {', '.join(missing)}")
        result[code] = {"line": s["line"], "retired": retired}
    return result, errors


def scan_file(rel, text):
    """Return ([(code, line)] used through ksn calls, [errors]) for one script."""
    uses, errors = [], []
    for n, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith("#"):
            continue   # comments may name codes and show the helper
        called = set()
        for m in CALL_RE.finditer(line):
            code = m.group(1)
            called.add(m.start(1))
            if not CODE_RE.match(code):
                errors.append(f"E6 {rel}:{n}: {code} is not KSN- and three digits")
            else:
                uses.append((code, n))
        for m in TOKEN_RE.finditer(line):
            if m.start() not in called:
                errors.append(f"E7 {rel}:{n}: {m.group(0)} outside a ksn call; print codes with "
                              "ksn from hack/lib/ksn.sh")
    return uses, errors


def script_files(repo):
    for d in SCAN_DIRS:
        base = repo / d
        if not base.is_dir():
            continue
        for p in sorted(base.rglob("*")):
            rel = p.relative_to(repo).as_posix()
            if not p.is_file() or p.suffix not in SCAN_SUFFIXES or rel in SCAN_SKIP_FILES:
                continue
            if any(rel.startswith(s + "/") for s in SCAN_SKIP_DIRS):
                continue
            yield rel, p
    for rel in SCAN_FILES:
        if (repo / rel).is_file():
            yield rel, repo / rel


DOC_FILES = ("README.md", "CONTRIBUTING.md", "CHANGELOG.md")


def doc_files(repo):
    for d, pattern in (("docs", "**/*.md"), ("changes", "*.md")):
        if (repo / d).is_dir():
            yield from ((p.relative_to(repo).as_posix(), p) for p in sorted((repo / d).glob(pattern)))
    for rel in DOC_FILES:
        if (repo / rel).is_file():
            yield rel, repo / rel


def prose_lines(rel, text):
    """Yield (line number, line), skipping fenced code blocks in the catalogue only."""
    fenced = False
    for n, line in enumerate(text.splitlines(), 1):
        if rel == CATALOGUE and line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
            continue
        if not fenced:
            yield n, line


def check(repo):
    repo = pathlib.Path(repo)
    cat = repo / CATALOGUE
    if not cat.is_file():
        return [f"E1 {CATALOGUE} not found"]
    sections, errors = parse_catalogue(cat.read_text())

    used = {}
    for rel, p in script_files(repo):
        try:
            text = p.read_text()
        except UnicodeDecodeError:
            continue
        uses, errs = scan_file(rel, text)
        errors += errs
        for code, n in uses:
            used.setdefault(code, []).append(f"{rel}:{n}")
            if rel not in USER_FACING:
                errors.append(f"E4 {rel}:{n}: {code} used outside a user-facing script "
                              f"(USER_FACING in hack/check_error_codes.py)")

    for code, where in sorted(used.items()):
        if code not in sections:
            errors.append(f"E1 {code} is used ({', '.join(where)}) but has no section in {CATALOGUE}")
        elif sections[code]["retired"]:
            errors.append(f"E3 {code} is retired but used ({', '.join(where)})")
    for code, s in sorted(sections.items()):
        if code not in used and not s["retired"]:
            errors.append(f"E2 {CATALOGUE}:{s['line']}: {code} is documented but no script prints it "
                          "(mark it **Retired.** if it is no longer used)")

    for rel, p in doc_files(repo):
        for n, line in prose_lines(rel, p.read_text()):
            for m in TOKEN_RE.finditer(line):
                if m.group(0) not in sections:
                    errors.append(f"E8 {rel}:{n}: {m.group(0)} has no section in {CATALOGUE}")
    return errors


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo", default=".", help="repository root (default: .)")
    args = ap.parse_args()
    errors = check(args.repo)
    for e in errors:
        print(e)
    if errors:
        print(f"check_error_codes: {len(errors)} problem(s)")
        sys.exit(1)
    print("check_error_codes: ok")


if __name__ == "__main__":
    main()
