# SPDX-License-Identifier: Apache-2.0
"""Command line: read the files, convert, validate against the schema, write the output."""
import argparse
import pathlib
import sys

import yaml

from .common import CHART, EMAIL_RE, InputError, deep_merge, load_and_merge, one_line
from .convert import convert


def jsonschema_validator():
    """Return a function values -> list of errors, or None when jsonschema is not installed."""
    try:
        import json
        import jsonschema
    except ImportError:
        return None
    schema = json.loads((CHART / "values.schema.json").read_text())
    defaults = yaml.safe_load((CHART / "values.yaml").read_text()) or {}
    cls = jsonschema.validators.validator_for(schema)
    v = cls(schema)

    def check(values):
        merged = deep_merge(defaults, values)
        return sorted(f"{'.'.join(map(str, e.absolute_path)) or '<root>'}: {e.message}" for e in v.iter_errors(merged))

    return check


def render(values, items, names, invalid):
    lines = []
    if invalid:
        lines.append("# INVALID: these values fail charts/keelson/values.schema.json. See the report.")
    lines.append(f"# Keelson values converted by hack/deploykf-convert from: {one_line(', '.join(names))}")
    lines.append("# Review before use. Each TODO is a report item: something to do by hand or not converted.")
    lines += [f"# TODO: {one_line(i[len('todo: '):] if i.startswith('todo: ') else i)}" for i in items]
    body = yaml.safe_dump(values, sort_keys=False, default_flow_style=False) if values else "{}\n"
    return "\n".join(lines) + "\n" + body


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        print(f"deploykf-convert: error: {message}", file=sys.stderr)
        sys.exit(1)


def main(argv=None, validator="auto", stderr=None):
    stderr = stderr or sys.stderr
    ap = Parser(prog="deploykf-convert", description="Convert deployKF values into Keelson values.")
    ap.add_argument("-f", "--values", action="append", required=True, metavar="FILE", help="deployKF values file (repeatable)")
    ap.add_argument("--owner", metavar="EMAIL", help="owner of every converted profile (required when profiles convert)")
    ap.add_argument("-o", "--output", metavar="FILE", help="write Keelson values here (default: stdout)")
    args = ap.parse_args(argv)
    try:
        if args.owner is not None and not EMAIL_RE.fullmatch(args.owner):
            raise InputError("--owner is not a valid email")
        data = load_and_merge(args.values)
        values, items = convert(data, args.owner)
    except InputError as e:
        print(f"deploykf-convert: {e}", file=stderr)
        return 1
    if validator == "auto":
        validator = jsonschema_validator()
    errors = validator(values) if validator else None
    text = render(values, items, [pathlib.Path(p).name for p in args.values], bool(errors))
    if args.output:
        try:
            pathlib.Path(args.output).write_text(text)
        except OSError as e:
            print(f"deploykf-convert: cannot write {args.output}: {e.strerror}", file=stderr)
            return 1
    else:
        sys.stdout.write(text)
    for i in items:
        print(i, file=stderr)
    if errors is None:
        target = args.output or "<output>"
        print(f"not validated: jsonschema is not installed; run: helm template keelson charts/keelson -f {target}", file=stderr)
    elif errors:
        for e in errors:
            print(f"invalid: {e}", file=stderr)
        return 2
    else:
        print("validated: values.schema.json", file=stderr)
    return 0
