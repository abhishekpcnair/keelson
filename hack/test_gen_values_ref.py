"""Unit tests for the module stability tables in hack/gen_values_ref.py (#190). Run: python3 -m unittest hack/test_gen_values_ref.py"""
import contextlib
import io
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import gen_values_ref as g  # noqa: E402

REPO = pathlib.Path(__file__).resolve().parent.parent
SCHEMA = {
    "type": "object",
    "properties": {
        "modules": {"type": "object", "description": "Modules."},
        "zeta": {"type": "string", "description": "Last key."},
    },
}
DOCS = f"# Modules\n\nBefore.\n\n{g.BEGIN}\nold table\n{g.END}\n\nAfter.\n"
FLUX = f"\n{g.FLUX_BEGIN}\nold lists\n{g.FLUX_END}\n"
DOCS += FLUX


class Tree:
    """A temporary repo root with module files, a schema and a module docs page."""

    def __init__(self, modules, docs=DOCS):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        (self.root / "modules").mkdir()
        for name, text in modules.items():
            (self.root / "modules" / name).write_text(text)
        (self.root / "schema.json").write_text(g.json.dumps(SCHEMA))
        (self.root / "README.md").write_text(docs)

    def outputs(self):
        r = self.root
        return g.outputs(r / "schema.json", r / "modules", r / "values.md", r / "README.md", r)

    def close(self):
        self.tmp.cleanup()


def run(tree):
    """Return (outputs or None, error message or None)."""
    err = io.StringIO()
    try:
        with contextlib.redirect_stderr(err):
            return tree.outputs(), None
    except SystemExit as e:
        return None, str(e.code)
    finally:
        tree.close()


TWO = {
    "zeta.yaml": "name: zeta\ndefaultEnabled: false\nstability: ga\n",
    "alpha.yaml": "name: alpha\ndefaultEnabled: true\nstability: experimental\n",
}


class ModuleTable(unittest.TestCase):
    def test_rows_sorted_by_name(self):
        out, err = run(Tree(TWO))
        self.assertIsNone(err)
        docs = next(t for p, t in out.items() if p.name == "README.md")
        self.assertIn("| `alpha` | on | `experimental` |\n| `zeta` | off | `ga` |", docs)

    def test_instances_shows_per_profile(self):
        mods = {"m.yaml": "name: m\ndefaultEnabled: true\ninstances: {from: profiles, enabledBy: m.enabled}\nstability: experimental\n"}
        out, err = run(Tree(mods))
        self.assertIsNone(err)
        self.assertIn("| `m` | per profile | `experimental` |", next(iter(out.values())))

    def test_missing_stability_fails_with_m1_message(self):
        out, err = run(Tree({"m.yaml": "name: m\ndefaultEnabled: true\n"}))
        self.assertIsNone(out)
        self.assertIn("M1 modules/m.yaml: missing stability", err)

    def test_bad_stability_fails(self):
        _, err = run(Tree({"m.yaml": "name: m\ndefaultEnabled: true\nstability: GA\n"}))
        self.assertIn("M1 modules/m.yaml: stability must be one of experimental, ga", err)

    def test_missing_markers_fail(self):
        _, err = run(Tree(TWO, docs="# Modules\n"))
        self.assertIn("needs the markers", err)

    def test_markers_in_wrong_order_fail(self):
        _, err = run(Tree(TWO, docs=f"{g.END}\n{g.BEGIN}\n"))
        self.assertIn("needs the markers", err)

    def test_duplicate_markers_fail(self):
        _, err = run(Tree(TWO, docs=DOCS + DOCS))
        self.assertIn("needs the markers", err)

    def test_text_outside_markers_kept(self):
        out, _ = run(Tree(TWO))
        docs = next(t for p, t in out.items() if p.name == "README.md")
        self.assertTrue(docs.startswith("# Modules\n\nBefore.\n\n" + g.BEGIN + "\n| Module |"))
        self.assertIn(g.END + "\n\nAfter.\n\n" + g.FLUX_BEGIN + "\n| Works", docs)
        self.assertTrue(docs.endswith("|\n" + g.FLUX_END + "\n"))
        self.assertNotIn("old table", docs)

    def test_flux_lists_follow_the_flux_key(self):
        # An empty map counts: it says "ported, no Flux-only data".
        out, err = run(Tree({**TWO, "beta.yaml": TWO["alpha.yaml"].replace("alpha", "beta") + "flux: {}\n"}))
        self.assertIsNone(err)
        docs = next(t for p, t in out.items() if p.name == "README.md")
        self.assertIn("| Yes | `beta` |\n| Not yet | `alpha`, `zeta` |\n", docs)
        self.assertNotIn("old lists", docs)
        self.assertIn("| Yes | none |", next(t for p, t in run(Tree(TWO))[0].items() if p.name == "README.md"))

    def test_missing_flux_markers_fail(self):
        _, err = run(Tree(TWO, docs=DOCS.replace(FLUX, "")))
        self.assertIn(f"needs the markers '{g.FLUX_BEGIN}'", err)

    def test_values_section_follows_modules_section(self):
        out, _ = run(Tree(TWO))
        values = next(t for p, t in out.items() if p.name == "values.md")
        self.assertLess(values.index("## `modules`"), values.index("## Module stability"))
        self.assertLess(values.index("## Module stability"), values.index("## `zeta`"))

    def test_two_runs_same_bytes(self):
        first, _ = run(Tree(TWO))
        second, _ = run(Tree(dict(reversed(list(TWO.items())))))
        self.assertEqual([t for _, t in sorted(first.items())], [t for _, t in sorted(second.items())])


    def test_schema_without_modules_fails(self):
        tree = Tree(TWO)
        (tree.root / "schema.json").write_text(g.json.dumps({"type": "object", "properties": {"zeta": SCHEMA["properties"]["zeta"]}}))
        out, err = run(tree)
        self.assertIsNone(out)
        self.assertIn("no top-level `modules`", err)

class Check(unittest.TestCase):
    def main(self, tree, *args):
        r = tree.root
        paths = {"ROOT": r, "SCHEMA": r / "schema.json", "MODULES": r / "modules", "OUT": r / "values.md", "MODULE_DOCS": r / "README.md"}
        out = io.StringIO()
        with mock.patch.multiple(g, **paths), mock.patch.object(sys, "argv", ["gen_values_ref.py", *args]), \
                contextlib.redirect_stdout(out):
            try:
                g.main()
                code = 0
            except SystemExit as e:
                code = e.code
        return code, out.getvalue()

    def test_check_names_stale_file_and_prints_diff(self):
        tree = Tree(TWO)
        try:
            self.assertEqual(self.main(tree, "--write")[0], 0)
            (tree.root / "README.md").write_text(DOCS)  # the old table is back
            code, out = self.main(tree, "--check")
            self.assertIn("stale: README.md", str(code))
            self.assertNotIn("values.md", str(code))
            self.assertIn("-old table", out)
            self.assertIn("+| `alpha` | on | `experimental` |", out)
        finally:
            tree.close()

    def test_check_fails_when_a_module_is_ported_and_the_list_is_old(self):
        tree = Tree(TWO)
        try:
            self.main(tree, "--write")
            (tree.root / "modules/zeta.yaml").write_text(TWO["zeta.yaml"] + "flux: {}\n")
            code, out = self.main(tree, "--check")
            self.assertIn("stale: README.md", str(code))
            self.assertIn("+| Yes | `zeta` |", out)
        finally:
            tree.close()

    def test_check_after_write_passes(self):
        tree = Tree(TWO)
        try:
            self.main(tree, "--write")
            code, out = self.main(tree, "--check")
            self.assertEqual(code, 0)
            self.assertIn("up to date", out)
        finally:
            tree.close()


class Repo(unittest.TestCase):
    def test_check_passes_on_repo(self):
        r = subprocess.run([sys.executable, str(REPO / "hack/gen_values_ref.py"), "--check"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


class MaxItems(unittest.TestCase):
    def test_allowed_and_fact(self):   # #216: maxItems in a property and in an if/then rule
        self.assertEqual(g.allowed({"type": "array", "maxItems": 20}), "max 20 items")
        acc = {}
        g.facts({}, {"properties": {"a": {"maxItems": 0}, "b": {"maxItems": 1}}}, "", acc)
        self.assertEqual(acc, {"a": ["is empty"], "b": ["has at most 1 item"]})


if __name__ == "__main__":
    unittest.main()
