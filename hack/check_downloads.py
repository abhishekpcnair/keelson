#!/usr/bin/env python3
"""Check that every tool download retries and is checked against a pinned sha256 (#208).

Scans .github/workflows/*.yaml, hack/*.sh, hack/lib/*.sh and the Makefile. Test scripts
(hack/test_*) and comment lines are skipped, and so are local probes (a curl to localhost or
127.0.0.1, or one that writes to /dev/null): they download nothing. For each other line that
runs curl or wget:
  D1 FAIL  wget is used. Use curl, so every download has the same retry flags.
  D2 FAIL  the curl call lacks one of: -f (or --fail), --retry 5, --retry-all-errors,
           --retry-delay, --connect-timeout. Without -f an HTTP error is not an error, so
           curl would neither retry it nor stop.
  D3 FAIL  no sha256 check (sha256sum, shasum or a sha256 helper) within the next
           WINDOW lines, so the download could be used unverified.
Exit 1 on any FAIL.

Usage:
  hack/check_downloads.py [--repo .]
"""
import argparse
import pathlib
import re
import sys

WINDOW = 4
# A curl call: "curl" then a flag or a URL. "for bin in kind curl ..." is not a call.
CURL = re.compile(r"(^|[\s;&|(`$])curl\s+(-|[\"']?https?://)")
WGET = re.compile(r"(^|[\s;&|(`$])wget\s")
SHA = re.compile(r"sha256sum|shasum|\bsha256 ")
FAIL_FLAG = re.compile(r"\s-[a-zA-Z]*f[a-zA-Z]*\s|--fail\b")
PROBE = re.compile(r"localhost|127\.0\.0\.1|-o /dev/null")
REQUIRED = ["--retry 5", "--retry-all-errors", "--retry-delay", "--connect-timeout"]


def files(repo: pathlib.Path):
    out = sorted(repo.glob(".github/workflows/*.yaml"))
    out += sorted(p for p in repo.glob("hack/*.sh") if not p.name.startswith("test_"))
    out += sorted(repo.glob("hack/lib/*.sh"))
    mk = repo / "Makefile"
    if mk.exists():
        out.append(mk)
    return out


def check_text(name: str, text: str):
    errors = []
    lines = text.splitlines()
    for i, line in enumerate(lines):
        code = line.strip()
        if code.startswith("#"):
            continue
        where = f"{name}:{i + 1}"
        if PROBE.search(code):
            continue
        if WGET.search(code):
            errors.append(f"D1 {where}: wget is used; use curl with the retry flags")
            continue
        if not CURL.search(code):
            continue
        missing = [f for f in REQUIRED if f not in code]
        if not FAIL_FLAG.search(code + " "):
            missing.insert(0, "-f")
        if missing:
            errors.append(f"D2 {where}: curl is missing {', '.join(missing)}")
        if not any(SHA.search(l) for l in lines[i:i + 1 + WINDOW]):
            errors.append(f"D3 {where}: no sha256 check within {WINDOW} lines of the download")
    return errors


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo", default=".")
    args = ap.parse_args(argv)
    repo = pathlib.Path(args.repo)
    errors = []
    for f in files(repo):
        errors += check_text(str(f.relative_to(repo)), f.read_text())
    for e in errors:
        print(f"FAIL {e}")
    if errors:
        return 1
    print("downloads: every curl retries and is sha256-checked")
    return 0


if __name__ == "__main__":
    sys.exit(main())
