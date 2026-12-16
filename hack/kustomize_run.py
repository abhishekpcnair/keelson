"""Run `kustomize build`, and run it again when a remote resource fetch fails (#272).

Some upstream kustomizations pull remote resources (JobSet's release asset, Argo's git bases).
One failed fetch used to fail the whole tool. A build whose error names a remote resource
(`accumulating resources from '<URL>'`, `URL is a git repository`, or a failed `git fetch`) or
that times out is retried: ATTEMPTS attempts, DELAY seconds apart, TIMEOUT seconds each (as #208
does for curl). Every other build error is returned at once. Every `kustomize build` in hack/
goes through here.
"""
import re
import subprocess
import sys
import time

ATTEMPTS, DELAY, TIMEOUT = 6, 5, 300
REMOTE = re.compile(r"accumulating resources from '(https?://|git::|git@|ssh://)"
                    r"|URL is a git repository|failed to run '[^']*git fetch")


def is_remote_failure(stderr: str) -> bool:
    return bool(REMOTE.search(stderr or ""))


def build(kustomize, path, attempts=None, delay=None, timeout=None, sleep=time.sleep):
    """`kustomize build path` as a CompletedProcess. FileNotFoundError and OSError reach the caller.
    attempts, delay and timeout default to the module's ATTEMPTS, DELAY and TIMEOUT at call time."""
    attempts = ATTEMPTS if attempts is None else attempts
    delay = DELAY if delay is None else delay
    timeout = TIMEOUT if timeout is None else timeout
    cmd = [kustomize, "build", str(path)]
    for n in range(1, attempts + 1):
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
            retry, cause = r.returncode != 0 and is_remote_failure(r.stderr), "remote resource fetch failed"
        except subprocess.TimeoutExpired as e:
            partial = e.stderr.decode(errors="replace") if isinstance(e.stderr, bytes) else (e.stderr or "")
            msg = f"kustomize build {path}: timed out after {timeout} s"
            r = subprocess.CompletedProcess(cmd, 124, "", f"{partial.rstrip()}\n{msg}" if partial.strip() else msg)
            retry, cause = True, f"timed out after {timeout} s"
        if not retry:
            return r
        if n == attempts:
            r.stderr = f"{r.stderr.rstrip()} (after {attempts} attempts)"
            return r
        print(f"kustomize build {path}: {cause} (attempt {n + 1}/{attempts}), retrying in {delay} s",
              file=sys.stderr)
        sleep(delay)
