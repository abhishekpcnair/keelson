"""Unit tests for hack/schema_compat.py. Run: python3 -m unittest hack/test_schema_compat.py"""
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import schema_compat as sc  # noqa: E402

BASE = {
    "type": "object",
    "$defs": {"ref": {"type": "object", "properties": {"name": {"type": "string"}}}},
    "properties": {
        "a": {"type": "object", "properties": {
            "b": {"type": "string", "enum": ["x", "y"]},
            "c": {"type": ["string", "null"]},
            "d": {"$ref": "#/$defs/ref"},
        }},
        "list": {"type": "array", "items": {"type": "object", "properties": {"id": {"type": "integer"}}}},
        "map": {"type": "object", "additionalProperties": {"type": "object", "properties": {"on": {"type": "boolean"}}}},
        "loose": {},
    },
}
VALUES = {"a": {"b": "x", "c": None}, "list": [], "map": {}}


def copy(o):
    return json.loads(json.dumps(o))


class Compare(unittest.TestCase):
    def check(self, head, values=None, deprecated=()):
        return sc.compare(BASE, head, VALUES, VALUES if values is None else values, set(deprecated))

    def test_same_schema_passes(self):
        self.assertEqual(self.check(copy(BASE)), [])

    def test_widening_passes(self):
        h = copy(BASE)
        h["properties"]["a"]["properties"]["b"]["enum"].append("z")
        h["properties"]["a"]["properties"]["c"]["type"] = ["string", "null", "integer"]
        h["properties"]["new"] = {"type": "string"}
        self.assertEqual(self.check(h), [])

    def test_removed_key_fails_then_deprecation_passes(self):
        h = copy(BASE)
        del h["properties"]["a"]["properties"]["c"]
        self.assertEqual(self.check(h), ["a.c: property removed"])
        self.assertEqual(self.check(h, deprecated={"a.c"}), [])

    def test_removed_parent_reports_once_and_parent_entry_covers_children(self):
        h = copy(BASE)
        del h["properties"]["a"]
        self.assertEqual(self.check(h, values={"list": [], "map": {}}),
                         ["a: property removed", "a.b: default removed (was 'x')", "a.c: default removed (was None)"])
        self.assertEqual(self.check(h, values={"list": [], "map": {}}, deprecated={"a"}), [])

    def test_removed_through_ref_items_and_map(self):
        h = copy(BASE)
        h["$defs"]["ref"]["properties"] = {}
        h["properties"]["list"]["items"]["properties"] = {}
        h["properties"]["map"]["additionalProperties"]["properties"] = {}
        self.assertEqual(sorted(self.check(h)), ["a.d.name: property removed", "list[].id: property removed",
                                                 "map.*.on: property removed"])

    def test_narrowed_type(self):
        h = copy(BASE)
        h["properties"]["a"]["properties"]["c"]["type"] = "string"
        h["properties"]["loose"] = {"type": "string"}
        self.assertEqual(sorted(self.check(h)), ["a.c: type narrowed from null, string to string",
                                                 "loose: type narrowed from any to string"])

    def test_narrowed_enum_and_new_const(self):
        h = copy(BASE)
        h["properties"]["a"]["properties"]["b"]["enum"] = ["x"]
        h["properties"]["list"]["items"]["properties"]["id"]["const"] = 1
        self.assertEqual(sorted(self.check(h)), ["a.b: enum narrowed, removed 'y'",
                                                 "list[].id: enum narrowed, removed any value"])

    def test_changed_and_removed_default(self):
        v = copy(VALUES)
        v["a"]["b"] = "y"
        del v["a"]["c"]
        self.assertEqual(sorted(self.check(copy(BASE), values=v)),
                         ["a.b: default changed from 'x' to 'y'", "a.c: default removed (was None)"])
        self.assertEqual(self.check(copy(BASE), values=v, deprecated={"a.b", "a.c"}), [])

    def test_new_default_passes(self):
        v = copy(VALUES)
        v["map"] = {"k": {"on": True}}
        self.assertEqual(self.check(copy(BASE), values=v), [])


class Deprecations(unittest.TestCase):
    def test_reads_backticked_keys(self):
        text = "# Deprecations\n\n| Key | Since |\n|---|---|\n| `a.c` | v0.4.0 |\n- `policy`: removed. Not `a b`.\n"
        self.assertEqual(sc.parse_deprecations(text), {"a.c", "policy"})


GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
           "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "PATH": os.environ.get("PATH", "")}


def git(root, *args):
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, env=GIT_ENV)


class EndToEnd(unittest.TestCase):
    """The acceptance test of #186: removing a key fails; a deprecation entry makes it pass."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        chart = self.root / "charts/keelson"
        chart.mkdir(parents=True)
        self.schema = chart / "values.schema.json"
        self.schema.write_text(json.dumps(BASE))
        (chart / "values.yaml").write_text("a:\n  b: x\n  c: null\nlist: []\nmap: {}\n")
        git(self.root, "init", "-q")
        git(self.root, "add", ".")
        git(self.root, "commit", "-qm", "base")
        git(self.root, "tag", "v0.0.1")

    def tearDown(self):
        self.tmp.cleanup()

    def run_main(self, *extra):
        return sc.main(["--root", str(self.root), *extra])

    def test_no_change_passes_against_latest_tag(self):
        self.assertEqual(self.run_main(), 0)

    def test_removed_key_then_deprecation(self):
        h = copy(BASE)
        del h["properties"]["loose"]
        self.schema.write_text(json.dumps(h))
        self.assertEqual(self.run_main("--base", "v0.0.1"), 1)
        docs = self.root / "docs"
        docs.mkdir()
        (docs / "deprecations.md").write_text("# Deprecations\n\n- `loose`: removed in v0.0.2.\n")
        self.assertEqual(self.run_main("--base", "v0.0.1"), 0)

    def test_skips_without_a_tag(self):
        git(self.root, "tag", "-d", "v0.0.1")
        self.assertEqual(self.run_main(), 0)

    def test_skips_when_base_has_no_schema(self):
        git(self.root, "rm", "-q", "charts/keelson/values.schema.json")
        git(self.root, "commit", "-qm", "rm")
        git(self.root, "tag", "v0.0.2")
        self.schema.write_text(json.dumps(BASE))
        self.assertEqual(self.run_main(), 0)


if __name__ == "__main__":
    unittest.main()
