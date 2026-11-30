"""Unit tests for hack/schema_compat.py. Run: python3 -m unittest hack/test_schema_compat.py"""
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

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


    def test_new_required_entry_fails(self):
        h = copy(BASE)
        h["properties"]["a"]["required"] = ["b"]
        self.assertEqual(self.check(h), ["a.b: now required"])

    def test_additional_properties_closed_fails(self):
        h = copy(BASE)
        h["properties"]["a"]["additionalProperties"] = False
        self.assertEqual(self.check(h), ["a: additionalProperties changed to false"])
        h = copy(BASE)
        h["additionalProperties"] = False
        self.assertEqual(self.check(h), ["(root): additionalProperties changed to false"])

    def test_integer_to_number_is_widening(self):
        h = copy(BASE)
        h["properties"]["list"]["items"]["properties"]["id"]["type"] = "number"
        self.assertEqual(self.check(h), [])
        b = copy(BASE)
        b["properties"]["list"]["items"]["properties"]["id"]["type"] = "number"
        self.assertEqual(sc.compare(b, copy(BASE), VALUES, VALUES, set()),
                         ["list[].id: type narrowed from number to integer"])

    def test_leaf_that_became_a_map_is_a_change(self):
        v = copy(VALUES)
        v["a"]["b"] = {"inner": 1}
        self.assertEqual(self.check(copy(BASE), values=v), ["a.b: default changed from 'x' to a map"])

    def test_map_that_became_empty_removes_its_defaults(self):
        v = copy(VALUES)
        v["a"] = {}
        self.assertEqual(sorted(self.check(copy(BASE), values=v)),
                         ["a.b: default removed (was 'x')", "a.c: default removed (was None)"])

    def test_manifests_ref_change_passes(self):
        b = {"upstream": {"manifestsRef": "26.10.0"}}
        h = {"upstream": {"manifestsRef": "27.04.0"}}
        self.assertEqual(sc.compare(BASE, copy(BASE), b, h, set()), [])


class Deprecations(unittest.TestCase):
    TEXT = ("# Deprecations\n\nProse with `policy` and `values.yaml` is ignored.\n\n"
            "| Key | Changed in | What | Do |\n|---|---|---|---|\n"
            "| `a.c` | v0.4.0 | Removed. See `not.a.key`. | Nothing. |\n"
            "| `old` | v0.1.0 | Removed. | Nothing. |\n")

    def test_reads_only_the_key_column_of_table_rows(self):
        self.assertEqual(sc.parse_deprecations(self.TEXT), {"a.c": "v0.4.0", "old": "v0.1.0"})

    def test_row_counts_only_while_newer_than_the_base(self):
        rows = sc.parse_deprecations(self.TEXT)
        self.assertEqual(sc.active(rows, "v0.1.0-alpha.1", "0.4.0"), {"a.c", "old"})
        self.assertEqual(sc.active(rows, "v0.1.0", "0.4.0"), {"a.c"})
        # Equal to the chart version being built: still counts.
        self.assertEqual(sc.active(rows, "v0.4.0", "0.4.0"), {"a.c"})
        self.assertEqual(sc.active(rows, "v0.5.0", "0.6.0"), set())
        # A base that is not a version (--base main): every row counts.
        self.assertEqual(sc.active(rows, "main", "0.4.0"), {"a.c", "old"})

    def test_old_row_no_longer_covers_a_later_narrowing(self):
        h = copy(BASE)
        h["properties"]["a"]["properties"]["b"]["enum"] = ["x"]
        rows = {"a": "v0.1.0"}
        self.assertEqual(sc.compare(BASE, h, VALUES, VALUES, sc.active(rows, "v0.1.0", "0.2.0")),
                         ["a.b: enum narrowed, removed 'y'"])


class Versions(unittest.TestCase):
    def test_order(self):
        order = ["v0.1.0-alpha.1", "v0.1.0-alpha.2", "v0.1.0-rc.1", "v0.1.0", "v0.2.0", "v0.10.0"]
        self.assertEqual(sorted(reversed(order), key=sc.version_key), order)
        self.assertIsNone(sc.version_key("main"))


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
        (chart / "Chart.yaml").write_text("name: keelson\nversion: 0.0.2\n")
        git(self.root, "init", "-q", "-b", "main")
        git(self.root, "add", ".")
        git(self.root, "commit", "-qm", "base")
        git(self.root, "tag", "v0.0.1")

    def tearDown(self):
        self.tmp.cleanup()

    def run_main(self, *extra, ci=False):
        env = {k: v for k, v in os.environ.items() if k != "CI"}
        if ci:
            env["CI"] = "true"
        with mock.patch.dict(os.environ, env, clear=True):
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
        (docs / "deprecations.md").write_text("| Key | Changed in | What | Do |\n|---|---|---|---|\n"
                                              "| `loose` | v0.0.2 | Removed. | Nothing. |\n")
        self.assertEqual(self.run_main("--base", "v0.0.1"), 0)

    def test_skips_without_a_tag(self):
        git(self.root, "tag", "-d", "v0.0.1")
        self.assertEqual(self.run_main(), 0)

    def test_fails_without_a_tag_in_ci_unless_base_is_given(self):
        git(self.root, "tag", "-d", "v0.0.1")
        self.assertEqual(self.run_main(ci=True), 1)
        self.assertEqual(self.run_main("--base", "HEAD", ci=True), 0)

    def test_base_is_the_highest_tag_even_on_a_sibling_branch(self):
        # Releases are tagged on main after the integration branch is merged, so they are
        # not reachable from the next integration branch.
        git(self.root, "checkout", "-qb", "integration")
        git(self.root, "checkout", "-q", "main")
        (self.root / "README").write_text("release\n")
        git(self.root, "add", ".")
        git(self.root, "commit", "-qm", "release")
        git(self.root, "tag", "v0.0.2")
        git(self.root, "tag", "v0.0.3")  # newer than Chart.yaml version 0.0.2: skipped
        git(self.root, "checkout", "-q", "integration")
        self.assertEqual(sc.last_release(self.root, "0.0.2"), "v0.0.2")
        self.assertEqual(sc.last_release(self.root, ""), "v0.0.3")

    def test_skips_when_base_has_no_schema(self):
        git(self.root, "rm", "-q", "charts/keelson/values.schema.json")
        git(self.root, "commit", "-qm", "rm")
        git(self.root, "tag", "v0.0.2")
        self.schema.write_text(json.dumps(BASE))
        self.assertEqual(self.run_main(), 0)


if __name__ == "__main__":
    unittest.main()
