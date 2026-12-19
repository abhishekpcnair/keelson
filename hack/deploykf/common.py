# SPDX-License-Identifier: Apache-2.0
"""Constants and helpers that two or more parts use, and the input loader."""
import pathlib
import re

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
CHART = ROOT / "charts" / "keelson"

GW = "deploykf_core.deploykf_istio_gateway"
AUTH = "deploykf_core.deploykf_auth"
PROFILES = "deploykf_core.deploykf_profiles_generator"
KFP = "kubeflow_tools.pipelines"
KATIB = "kubeflow_tools.katib"

# Always use fullmatch: in Python, "$" also matches before a trailing newline.
DOMAIN_RE = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*")
HOST_RE = re.compile(r"[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?")
SECRET_RE = re.compile(r"[a-z0-9]([-a-z0-9.]*[a-z0-9])?")
EMAIL_RE = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")


class InputError(Exception):
    pass


def one_line(text):
    """Escape control characters, so a report item stays on one comment line."""
    return "".join(c if c.isprintable() else repr(c)[1:-1] for c in str(text))


def valid_secret_name(v):
    return isinstance(v, str) and len(v) <= 253 and SECRET_RE.fullmatch(v) is not None


class Report:
    """Report items in a fixed order. Each path is reported once."""

    def __init__(self):
        self.items = []
        self.explained = set()

    def add(self, line):
        line = one_line(line)
        if line not in self.items:
            self.items.append(line)

    def not_converted(self, path, reason):
        self.explained.add(path)
        self.add(f"not converted: {path}: {reason}")

    def todo(self, text):
        self.add(f"todo: {text}")


class Source:
    """The merged deployKF values. Records which paths the converter read."""

    def __init__(self, data):
        self.data = data
        self.used = set()

    def get(self, path, default=None, use=True):
        node = self.data
        for part in path.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        if use:
            self.used.add(path)
        return node

    def has(self, path):
        return self.get(path, use=False) is not None

    def use(self, path):
        self.used.add(path)


def deep_merge(base, over):
    out = dict(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_and_merge(paths):
    merged = {}
    for p in paths:
        try:
            text = pathlib.Path(p).read_text()
        except OSError as e:
            raise InputError(f"cannot read {p}: {e.strerror}")
        try:
            data = yaml.safe_load(text)
        except yaml.YAMLError as e:
            raise InputError(f"{p} is not valid YAML: {e}")
        if data is None:
            continue
        if not isinstance(data, dict):
            raise InputError(f"{p} is not a YAML map")
        merged = deep_merge(merged, data)
    return merged


def is_true(v):
    return v is True or (isinstance(v, str) and v.lower() == "true")


def as_port(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, str) and v.isdigit():
        v = int(v)
    if isinstance(v, int) and 1 <= v <= 65535:
        return v
    return None


def report_extra(rep, path, node, known):
    """`not read` for each key of a list item that the converter does not know."""
    for k in node:
        if k not in known:
            rep.add(f"not read: {key_path(path, k)}")


def as_list(v, path, rep):
    if v is not None and not isinstance(v, list):
        rep.not_converted(path, "not a list")
    return v if isinstance(v, list) else []


def key_path(path, k):
    return f"{path}.{k}" if str(k).isprintable() else f"{path}.<key with control characters>"
