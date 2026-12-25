#!/usr/bin/env python3
"""Check that every tool download retries and is checked against a pinned sha256 (#208).

Scans .github/workflows/*.yaml, hack/*.sh, hack/lib/*.sh, the Makefile and hack/mk/*.mk. Test
scripts (hack/test_*) and comment lines are skipped, and so are local probes (a curl whose URL is
localhost or 127.0.0.1, or one that writes to /dev/null): they download nothing. Lines that end
in a backslash are joined first. Only the curl command itself is checked: the text after the
first unquoted |, ||, && or ; belongs to another command. Any curl followed by an argument is a
call, except curl --help, curl --version, a "for bin in ... curl" word list and text inside single
quotes. For each line that runs curl or wget:
  D1 FAIL  wget is used. Use curl, so every download has the same retry flags.
  D2 FAIL  the curl call lacks one of: -f (or --fail), --retry 5, --retry-all-errors,
           --retry-delay, --connect-timeout, --max-time. Without -f an HTTP error is not an error, so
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
# A curl call: "curl" then any argument (a flag, a URL or a quoted variable such as "$URL").
# "curl --help" and "curl --version" are not calls. "@" is a Makefile recipe prefix ("\t@curl ...").
CURL = re.compile(r"(^|[\s;&|(`$@])curl\s+(?!--(help|version)\b)\S")
# "for bin in kind curl ...": curl is a word in a list, not a call.
FOR_LIST = re.compile(r"\bfor\s+\w+\s+in\s[^;]*$")
WGET = re.compile(r"(^|[\s;&|(`$@])wget\s")
SHA = re.compile(r"sha256sum|shasum|\bsha256 ")
FAIL_FLAG = re.compile(r"\s-[a-zA-Z]*f[a-zA-Z]*\s|--fail\b")
PROBE = re.compile(r"[\"']?https?://(localhost|127\.0\.0\.1)[:/\"']|-o /dev/null")
REQUIRED = ["--retry 5", "--retry-all-errors", "--retry-delay", "--connect-timeout", "--max-time"]


def files(repo: pathlib.Path):
    out = sorted(repo.glob(".github/workflows/*.yaml"))
    out += sorted(p for p in repo.glob("hack/*.sh") if not p.name.startswith("test_"))
    out += sorted(repo.glob("hack/lib/*.sh"))
    mk = repo / "Makefile"
    if mk.exists():
        out.append(mk)
    out += sorted(repo.glob("hack/mk/*.mk"))
    return out


def logical_lines(lines):
    """Yield (first index, last index, text) with backslash-continued lines joined."""
    i = 0
    while i < len(lines):
        first, parts = i, []
        while True:
            line = lines[i].rstrip()
            if line.endswith("\\") and i + 1 < len(lines):
                parts.append(line[:-1])
                i += 1
                continue
            parts.append(line)
            break
        yield first, i, " ".join(p.strip() for p in parts)
        i += 1


def command_only(text: str) -> str:
    """Cut text at the first |, ||, && or ; outside quotes."""
    quote = None
    for j, c in enumerate(text):
        if quote:
            if c == quote:
                quote = None
        elif c in "'\"":
            quote = c
        elif c in "|;" or text.startswith("&&", j):
            return text[:j]
    return text


def in_single_quotes(text: str, pos: int) -> bool:
    """True if text[pos] is inside a single-quoted string (the shell runs nothing there)."""
    quote = None
    for c in text[:pos]:
        if quote:
            if c == quote:
                quote = None
        elif c in "'\"":
            quote = c
    return quote == "'"


def find_curl(code: str):
    """Return the first curl call in code, or None."""
    for m in CURL.finditer(code):
        if FOR_LIST.search(code[:m.start()]) or in_single_quotes(code, m.start() + len(m.group(1))):
            continue
        return m
    return None


def check_text(name: str, text: str):
    errors = []
    lines = text.splitlines()
    for first, last, code in logical_lines(lines):
        if code.startswith("#"):
            continue
        where = f"{name}:{first + 1}"
        if WGET.search(code):
            errors.append(f"D1 {where}: wget is used; use curl with the retry flags")
            continue
        m = find_curl(code)
        if not m:
            continue
        cmd = command_only(code[m.start():].lstrip(";&|(`$@ \t"))
        if PROBE.search(cmd):
            continue
        missing = [f for f in REQUIRED if f not in cmd]
        if not FAIL_FLAG.search(cmd + " "):
            missing.insert(0, "-f")
        if missing:
            errors.append(f"D2 {where}: curl is missing {', '.join(missing)}")
        if not any(SHA.search(l) for l in lines[first:last + 1 + WINDOW]):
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
