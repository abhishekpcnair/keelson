"""Offline tests for hack/kustomize_run.py: retry a kustomize build on a remote fetch failure (#272)."""
import ast
import contextlib
import io
import pathlib
import re
import sys
import tempfile
import unittest

HACK = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HACK))
import check_namespaces  # noqa: E402
import kustomize_check  # noqa: E402
import kustomize_run  # noqa: E402

JOBSET = ("Error: accumulating resources: accumulation err='accumulating resources from "
          "'https://github.com/kubernetes-sigs/jobset/releases/download/v0.13.0/manifests.yaml': "
          "URL is a git repository': evalsymlink failure on '/tmp/kustomize-1/releases/download/"
          "v0.13.0/manifests.yaml' : lstat /tmp/kustomize-1: no such file or directory")
ARGO = ("Error: accumulating resources from 'https://github.com/argoproj/argo-workflows/manifests/base"
        "?ref=v4.1.6': failed to run '/usr/bin/git fetch --depth=1 https://github.com/argoproj/"
        "argo-workflows HEAD': exit status 128")
LOCAL = "Error: accumulating resources from 'missing.yaml': evalsymlink failure on '/x/missing.yaml'"
PATCH = "Error: no matches for Id Deployment.v1.apps/foo.[noNs]; failed to find unique target for patch"
CONFIGMAP = "apiVersion: v1\nkind: ConfigMap\nmetadata: {name: ok, namespace: kubeflow}\n"


RUNNERS = {"run", "call", "check_call", "check_output", "Popen", "system", "popen", "getoutput",
           "getstatusoutput"}
KUST = re.compile(r"kustomize", re.I)


def direct_builds(text):
    """Lines of Python source that run `kustomize build` without kustomize_run: a list or tuple
    with a "build" element and an element that names kustomize, directly or through a name
    assigned from one (an alias, an os.environ lookup, a shutil.which), or a string command
    with `build` passed to subprocess or os."""
    tree = ast.parse(text)
    assigns = [(n.targets if isinstance(n, ast.Assign) else [n.target], n.value) for n in ast.walk(tree)
               if isinstance(n, (ast.Assign, ast.AnnAssign)) and n.value is not None]
    names = lambda node: {x.id if isinstance(x, ast.Name) else x.attr for x in ast.walk(node)
                          if isinstance(x, (ast.Name, ast.Attribute))}
    aliases, grew = set(), True
    while grew:
        grew = False
        for targets, value in assigns:
            if KUST.search(ast.unparse(value)) or names(value) & aliases:
                new = set().union(*(names(t) for t in targets)) - aliases
                aliases |= new
                grew |= bool(new)
    kust = lambda node: bool(KUST.search(ast.unparse(node)) or names(node) & aliases)
    is_build = lambda e: isinstance(e, ast.Constant) and e.value == "build"
    hits = set()
    for n in ast.walk(tree):
        if isinstance(n, (ast.List, ast.Tuple)) and any(map(is_build, n.elts)) \
                and any(kust(e) for e in n.elts if not is_build(e)):
            hits.add(n.lineno)
        if isinstance(n, ast.Call) and getattr(n.func, "attr", getattr(n.func, "id", "")) in RUNNERS:
            for a in n.args + [k.value for k in n.keywords]:
                if isinstance(a, (ast.Constant, ast.JoinedStr, ast.BinOp)) and re.search(r"\bbuild\b", ast.unparse(a)) \
                        and kust(a):
                    hits.add(n.lineno)
    return sorted(hits)


class Fake:
    """A kustomize stub that fails `fails` times with `err`, then prints `out`. Counts its calls."""

    def __init__(self, root, err="", fails=0, out=CONFIGMAP, hang=False):
        self.count = root / "count"
        self.path = root / "kustomize"
        (root / "err").write_text(err)
        (root / "out").write_text(out)
        self.path.write_text(f"""#!/bin/sh
[ "$1" = build ] || exit 0
n=$(cat {self.count} 2>/dev/null || echo 0); n=$((n+1)); echo $n > {self.count}
{'sleep 2' if hang else ''}
if [ $n -le {fails} ]; then cat {root}/err >&2; exit 1; fi
cat {root}/out
""")
        self.path.chmod(0o755)

    def calls(self):
        return int(self.count.read_text()) if self.count.exists() else 0


class Retry(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        self.slept = []

    def tearDown(self):
        self.tmp.cleanup()

    def run_build(self, fake, **kw):
        self.log = io.StringIO()
        with contextlib.redirect_stderr(self.log):
            return kustomize_run.build(str(fake.path), self.root, sleep=self.slept.append, **kw)

    def test_remote_flake_then_success(self):
        f = Fake(self.root, JOBSET, fails=2)
        r = self.run_build(f)
        self.assertEqual((r.returncode, f.calls(), self.slept), (0, 3, [5, 5]))
        self.assertIn("ConfigMap", r.stdout)
        self.assertEqual(self.log.getvalue().splitlines(), [
            f"kustomize build {self.root}: remote resource fetch failed (attempt {n}/6), retrying in 5 s"
            for n in (2, 3)])

    def test_remote_always_fails(self):
        f = Fake(self.root, JOBSET, fails=99)
        r = self.run_build(f)
        self.assertEqual((f.calls(), len(self.slept)), (6, 5))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("URL is a git repository", r.stderr)
        self.assertTrue(r.stderr.rstrip().endswith("(after 6 attempts)"))

    def test_missing_local_file_not_retried(self):
        f = Fake(self.root, LOCAL, fails=99)
        r = self.run_build(f)
        self.assertEqual((r.returncode, f.calls(), self.slept), (1, 1, []))
        self.assertNotIn("attempts", r.stderr)

    def test_git_remote_base_retried(self):
        f = Fake(self.root, ARGO, fails=1)
        r = self.run_build(f)
        self.assertEqual((r.returncode, f.calls(), self.slept), (0, 2, [5]))

    def test_patch_error_not_retried(self):
        f = Fake(self.root, PATCH, fails=99)
        r = self.run_build(f)
        self.assertEqual((r.returncode, f.calls(), self.slept), (1, 1, []))

    def test_timeout_retried(self):
        f = Fake(self.root, hang=True)
        r = self.run_build(f, attempts=2, timeout=0.2)
        self.assertEqual((r.returncode, f.calls(), self.slept), (124, 2, [5]))
        self.assertIn("timed out after 0.2 s", r.stderr)
        self.assertIn("(after 2 attempts)", r.stderr)
        self.assertIn("timed out after 0.2 s (attempt 2/2), retrying in 5 s", self.log.getvalue())

    def test_timeout_keeps_partial_stderr(self):
        f = Fake(self.root, hang=True)
        f.path.write_text("#!/bin/sh\necho partial-warning >&2\nexec sleep 2\n")
        r = self.run_build(f, attempts=1, timeout=0.5)
        self.assertEqual(r.returncode, 124)
        self.assertIn("partial-warning", r.stderr)

    def test_is_remote_failure(self):
        for text, want in [
            (JOBSET, True), (ARGO, True), (LOCAL, False), (PATCH, False),
            ("accumulating resources from 'http://example.com/a.yaml': 404", True),
            ("accumulating resources from 'git@github.com:a/b.git': exit status 128", True),
            ("accumulating resources from 'ssh://git@github.com/a/b': exit status 128", True),
            ("accumulating resources from 'git::https://github.com/a/b': exit status 128", True),
            ("accumulating resources from '../base/deployment.yaml': no such file", False),
            ("something: URL is a git repository", True),
            ("Error: failed to run '/usr/bin/git fetch --depth=1 https://github.com/a/b HEAD': exit status 128", True),
        ]:
            self.assertEqual(kustomize_run.is_remote_failure(text), want, text)


class Wiring(unittest.TestCase):
    """The callers go through the helper, and only the helper runs `kustomize build`."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        self.fake = Fake(self.root, JOBSET, fails=1)
        self._delay = kustomize_run.DELAY
        kustomize_run.DELAY = 0
        self.quiet = contextlib.redirect_stderr(io.StringIO())
        self.quiet.__enter__()

    def tearDown(self):
        self.quiet.__exit__(None, None, None)
        kustomize_run.DELAY = self._delay
        self.tmp.cleanup()

    def test_kustomize_check_build(self):
        d = self.root / "tree/app"
        d.mkdir(parents=True)
        original = "resources: []\n"
        (d / "kustomization.yaml").write_text(original)
        saved = kustomize_check.KUSTOMIZE
        kustomize_check.KUSTOMIZE = str(self.fake.path)
        try:
            rc, out = kustomize_check._build(self.root / "tree", "app", [])
        finally:
            kustomize_check.KUSTOMIZE = saved
        self.assertEqual((rc, self.fake.calls()), (0, 2))
        self.assertIn("ConfigMap", out)
        self.assertEqual((d / "kustomization.yaml").read_text(), original)

    def test_check_namespaces(self):
        saved = check_namespaces.KUSTOMIZE
        check_namespaces.KUSTOMIZE = str(self.fake.path)
        try:
            found = check_namespaces.found_namespaces(self.root)
        finally:
            check_namespaces.KUSTOMIZE = saved
        self.assertEqual((found, self.fake.calls()), ({"kubeflow"}, 2))

    def test_no_direct_kustomize_build(self):
        sh = re.compile(r"""^[^#]*\b(kustomize|KUSTOMIZE)\b["'}]*\s+build\b""", re.M)
        offenders = []
        for p in sorted(HACK.rglob("*")):
            if not p.is_file() or p.suffix not in (".py", ".sh") or p == HACK / "kustomize_run.py":
                continue
            text = p.read_text()
            lines = direct_builds(text) if p.suffix == ".py" else \
                [text.count("\n", 0, m.start()) + 1 for m in sh.finditer(text)]
            offenders += [f"{p.relative_to(HACK)}:{n}" for n in lines]
        self.assertEqual(offenders, [], "run kustomize build through hack/kustomize_run.py")

    def test_guard_fires(self):
        for src in [
            'subprocess.run([KUSTOMIZE, "build", p])',
            'subprocess.run(["kustomize", "build", p])',
            'K = os.environ.get("KUSTOMIZE", "kustomize")\nsubprocess.run([K, "build", p])',
            'K = os.environ["KUSTOMIZE"]\nbin = K\ncmd = (bin, "build", str(p))\nsubprocess.run(cmd)',
            'tool = shutil.which("kustomize")\nsubprocess.check_output([tool, "build", p])',
            'os.system(f"kustomize build {p}")',
            'K = KUSTOMIZE\nsubprocess.run(f"{K} build {p}", shell=True)',
        ]:
            self.assertTrue(direct_builds(src), src)
        for src in [
            'r = kustomize_run.build(KUSTOMIZE, p)',
            'fails.append(f"kustomize build {p} failed")',
            'subprocess.run([KUSTOMIZE, "version"])',
            'subprocess.run(["docker", "build", "."])',
        ]:
            self.assertEqual(direct_builds(src), [], src)

if __name__ == "__main__":
    unittest.main()
