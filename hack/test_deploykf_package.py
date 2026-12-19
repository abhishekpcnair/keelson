"""Structure tests for hack/deploykf/ (#176). Run: python3 -m unittest hack/test_deploykf_package.py"""
import ast
import pathlib
import subprocess
import sys
import unittest

HERE = pathlib.Path(__file__).resolve().parent
PKG = HERE / "deploykf"
SCRIPT = HERE / "deploykf-convert"
PARTS = ("domain", "auth", "profiles", "database", "storage")
MAX_LINES = 250


class Package(unittest.TestCase):
    def test_header_and_size(self):
        files = sorted(PKG.glob("*.py"))
        self.assertTrue(files)
        for f in files:
            with self.subTest(file=f.name):
                lines = f.read_text().splitlines()
                self.assertEqual(lines[0], "# SPDX-License-Identifier: Apache-2.0")
                self.assertLessEqual(len(lines), MAX_LINES)

    def test_parts_import_only_common(self):
        for part in PARTS:
            tree = ast.parse((PKG / f"{part}.py").read_text())
            for node in ast.walk(tree):
                with self.subTest(part=part, line=getattr(node, "lineno", 0)):
                    if isinstance(node, ast.ImportFrom):
                        name = ("." * node.level) + (node.module or "")
                        self.assertNotIn(name.lstrip("."), PARTS + ("convert", "cli"))
                        if node.level:
                            self.assertEqual(name, ".common")
                        else:  # an absolute import of a sibling, `from deploykf.auth import x`
                            self.assertNotEqual((node.module or "").split(".")[0], "deploykf")
                    elif isinstance(node, ast.Import):
                        for a in node.names:
                            self.assertNotIn(a.name.split(".")[0], ("deploykf",))

    def test_runs_from_another_directory(self):
        r = subprocess.run([sys.executable, str(SCRIPT)], capture_output=True, text=True, cwd="/")
        self.assertEqual(r.returncode, 1)
        self.assertIn("deploykf-convert: error:", r.stderr)
        self.assertNotIn("Traceback", r.stderr)


if __name__ == "__main__":
    unittest.main()
