# SPDX-License-Identifier: Apache-2.0
"""Run each part on the merged values, then report the keys nothing read."""
from .auth import convert_auth, convert_connectors
from .common import InputError, Report, Source
from .database import convert_database, convert_katib
from .domain import convert_domain
from .profiles import convert_profiles
from .storage import convert_object_store


def report_unread(node, src, rep, prefix=""):
    """Report each input key that was not read, at the first level where it leaves the read paths."""
    if not isinstance(node, dict):
        return
    for k in node:
        path = f"{prefix}{k}"
        if not str(k).isprintable():
            rep.add(f"not read: {prefix}<key with control characters>")
            continue
        if path in src.used or path in rep.explained:
            continue
        if any(u.startswith(path + ".") for u in src.used | rep.explained):
            report_unread(node[k], src, rep, path + ".")
        else:
            rep.add(f"not read: {path}")


def lower_case_todo(rep, out):
    """Dex lowercases microsoft emails when emailToLowercase is true; Kubeflow compares emails case-sensitively."""
    if not any(c["type"] == "microsoft" and c.get("emailToLowercase") for c in out.get("auth", {}).get("dex", {}).get("connectors", [])):
        return
    emails = [e for p in out.get("profiles", []) for e in [p["owner"]] + p.get("contributors", []) + p.get("viewers", [])]
    if any(e != e.lower() for e in emails):
        rep.todo("a microsoft connector sets emailToLowercase: true, but some profile emails have capital letters. "
                 "Write them in lowercase, or those people lose access")


def convert(data, owner=None):
    src, rep, out = Source(data), Report(), {}
    convert_domain(src, rep, out)
    convert_connectors(src, rep, out)
    convert_auth(src, rep)
    if convert_profiles(src, rep, out, owner):
        raise InputError("--owner is required: the input has profiles. Pass the email of a real admin")
    lower_case_todo(rep, out)
    convert_database(src, rep, out)
    convert_katib(src, rep)
    convert_object_store(src, rep)
    report_unread(data, src, rep)
    return out, rep.items
