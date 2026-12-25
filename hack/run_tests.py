#!/usr/bin/env python3
"""Find and run the unit tests, so a new test runs without a Makefile edit (#379).

Runs every hack/test_* and tests/e2e/test_* file ending in .py (with python3 -m unittest) or .sh
(directly), from the repo root. hack/tests_run_elsewhere.txt lists the files that another make target
runs, one "<file> <target>" per line; those are skipped here. Every test runs, also after a failure.
Exit 1 when a test fails, when no test is found, or when a listed file does not exist, its target does
not name it in the Makefile or hack/mk/*.mk, or `make verify` does not reach that target (#409). Also exit 1 when a hack/mk/*.mk file does
anything but `VERIFY_EXTRA +=` with that variable: a plain `=` drops the gates of earlier files (#389).

Usage:
  hack/run_tests.py [--repo .]
"""
import argparse
import pathlib
import re
import subprocess
import sys

PATTERNS = ("hack/test_*.py", "tests/e2e/test_*.py", "hack/test_*.sh", "tests/e2e/test_*.sh")
ELSEWHERE = "hack/tests_run_elsewhere.txt"


def discover(repo: pathlib.Path) -> list[str]:
    return [p.relative_to(repo).as_posix() for pattern in PATTERNS for p in sorted(repo.glob(pattern))]


def recipes(repo: pathlib.Path) -> dict[str, set[str]]:
    """Map each make target to the words of its recipe lines."""
    out: dict[str, set[str]] = {}
    for mk in [repo / "Makefile", *sorted(repo.glob("hack/mk/*.mk"))]:
        target = None
        for line in mk.read_text().splitlines():
            if line.startswith("\t"):
                if target and not line.lstrip("\t @-").startswith("#"):
                    out.setdefault(target, set()).update(line.lstrip("\t @-").split())
            elif m := re.match(r"([\w-]+):(?!=)", line):
                target = m.group(1)
            elif line.strip() and not line.startswith("#"):
                target = None
    return out


def verify_targets(repo: pathlib.Path) -> set[str]:
    """The targets `make verify` runs: its prerequisites, theirs, and those in VERIFY_EXTRA."""
    needs: dict[str, set[str]] = {}
    extra: set[str] = set()
    for mk in [repo / "Makefile", *sorted(repo.glob("hack/mk/*.mk"))]:
        for line in mk.read_text().replace("\\\n", " ").splitlines():
            line = line.split("#", 1)[0]
            if m := re.match(r"VERIFY_EXTRA\s*[+:]?=(.*)", line):
                extra.update(m.group(1).split())
            elif m := re.match(r"([\w-]+):(?!=)(.*)", line):
                needs.setdefault(m.group(1), set()).update(m.group(2).split())
    reached, todo = set(), ["verify"]
    while todo:
        name = todo.pop()
        if name not in reached:
            reached.add(name)
            todo += extra if name == "$(VERIFY_EXTRA)" else needs.get(name, ())
    return reached


def reset_errors(repo: pathlib.Path) -> list[str]:
    """An error per hack/mk/*.mk line that names VERIFY_EXTRA and is not `VERIFY_EXTRA += ...` (#389)."""
    errors = []
    for mk in sorted(repo.glob("hack/mk/*.mk")):
        for n, line in enumerate(mk.read_text().splitlines(), 1):
            code = line.split("#", 1)[0]
            if (not line.startswith("\t") and re.search(r"(?<![$][({])\bVERIFY_EXTRA\b", code)
                    and not re.match(r"VERIFY_EXTRA\s*\+=", code)):
                errors.append(f"{mk.relative_to(repo).as_posix()}:{n}: want 'VERIFY_EXTRA += <target>', got '{line}'; "
                              "anything else can drop the gates of earlier files from make verify")
    return errors


def elsewhere(repo: pathlib.Path) -> tuple[set[str], list[str]]:
    """Return the listed files and the errors in the list."""
    listed, errors, by_target, reached = set(), [], recipes(repo), verify_targets(repo)
    for n, line in enumerate((repo / ELSEWHERE).read_text().splitlines(), 1):
        fields = line.split("#", 1)[0].split()
        if not fields:
            continue
        if len(fields) != 2:
            errors.append(f"{ELSEWHERE}:{n}: want '<file> <target>', got '{line}'")
            continue
        name, target = fields
        listed.add(name)
        if not (repo / name).is_file():
            errors.append(f"{ELSEWHERE}:{n}: {name} does not exist")
        elif name not in by_target.get(target, ()):
            errors.append(f"{ELSEWHERE}:{n}: make target '{target}' does not run {name}")
        elif target not in reached:
            errors.append(f"{ELSEWHERE}:{n}: make verify does not reach target '{target}', so {name} never runs")
    return listed, errors


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", type=pathlib.Path, default=pathlib.Path("."))
    repo = ap.parse_args(argv).repo.resolve()
    skip, errors = elsewhere(repo)
    errors += reset_errors(repo)
    found = discover(repo)
    run = [f for f in found if f not in skip]
    if not run:
        errors.append("no test files found")
    if errors:
        print("\n".join(f"run_tests: {e}" for e in errors), file=sys.stderr)
        return 1
    failed = []
    for name in run:
        print(f"== {name}", flush=True)
        cmd = ["python3", "-m", "unittest", name] if name.endswith(".py") else [str(repo / name)]
        try:
            code = subprocess.run(cmd, cwd=repo).returncode
        except OSError as e:  # for example a .sh file without the executable bit
            print(f"run_tests: {e}", file=sys.stderr)
            code = 1
        if code:
            failed.append(name)
    print(f"ran {len(run)} test files, {len(found) - len(run)} run by other targets", flush=True)
    for name in failed:
        print(f"run_tests: FAILED {name}", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
