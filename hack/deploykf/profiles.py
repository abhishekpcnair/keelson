# SPDX-License-Identifier: Apache-2.0
"""deployKF users, groups and profiles -> Keelson profiles."""
import re

from .common import EMAIL_RE, PROFILES, as_list, key_path, report_extra

LABEL_RE = re.compile(r"[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?")
ROLES = {"owner": 3, "edit": 2, "view": 1}
# Namespaces the chart rejects as profile names (_translate_profiles.tpl), with the defaults of argocd.namespace
# and gitops.flux.namespace (reserved under engine flux, ADR 0012).
SYSTEM_NAMESPACES = ("kubeflow", "istio-system", "auth", "oauth2-proxy", "cert-manager", "argocd", "flux-system")


def profile_users(src, rep):
    """users[] -> {id: email}, groups[] -> {id: [user ids]}. Ids are never printed."""
    found = {"users": {}, "groups": {}}
    for key, field in (("users", "email"), ("groups", "users")):
        path = f"{PROFILES}.{key}"
        for i, u in enumerate(as_list(src.get(path), path, rep)):
            p = f"{path}[{i}]"
            if not (isinstance(u, dict) and isinstance(u.get("id"), str) and u["id"]):
                rep.not_converted(p, "an entry without an id")
                continue
            report_extra(rep, p, u, ("id", field))
            if u["id"] in found[key]:
                rep.not_converted(f"{p}.id", "already used by an earlier entry; this entry is skipped")
                continue
            v = u.get(field)
            if key == "users" and isinstance(v, str) and EMAIL_RE.fullmatch(v):
                found[key][u["id"]] = v
            elif key == "groups" and isinstance(v, list):
                for j, x in enumerate(v):
                    if not isinstance(x, str):
                        rep.not_converted(f"{p}.users[{j}]", "not a user id; skipped")
                found[key][u["id"]] = [x for x in v if isinstance(x, str)]
            else:
                rep.not_converted(f"{p}.{field}", f"missing or not a valid {'email' if key == 'users' else 'list'}; skipped")
    return found["users"], found["groups"]


def member_emails(m, mp, users, groups, rep):
    if isinstance(m.get("user"), str) and m.get("group") is None:
        if m["user"] in users:
            return [users[m["user"]]]
        rep.not_converted(f"{mp}.user", "no user with this id and a valid email; the member is skipped")
        return []
    if not (isinstance(m.get("group"), str) and m.get("user") is None):
        rep.not_converted(mp, "a member needs exactly one of user or group; it is skipped")
        return []
    ids = groups.get(m["group"], [])
    if any(u not in users for u in ids):
        rep.not_converted(f"{mp}.group", "the group lists a user id that is not in users with a valid email; that user is skipped")
    emails = [users[u] for u in ids if u in users]
    if not emails:
        rep.not_converted(f"{mp}.group", "no group with this id, or it has no users; the member is skipped")
    return emails


def binding_key(email):
    """The email part of KFAM's binding name (keelson.profiles.bindingName): runs of non-alphanumerics -> -, lowercased."""
    return re.sub(r"[^a-zA-Z0-9]+", "-", email).lower().strip("-")


def convert_profile(pr, pp, owner, users, groups, rep, taken):
    if not isinstance(pr, dict):
        rep.not_converted(pp, "not a map")
        return None
    report_extra(rep, pp, pr, ("name", "members", "owner", "plugins", "tools", "resourceQuota"))
    name = pr.get("name")
    if not (isinstance(name, str) and LABEL_RE.fullmatch(name)):
        rep.not_converted(f"{pp}.name", "not a valid Keelson profile name (DNS label, at most 63); the profile is skipped")
        return None
    if name in SYSTEM_NAMESPACES or name.startswith("kube-"):
        rep.not_converted(f"{pp}.name", f"{name} is a system namespace; the profile is skipped")
        return None
    if name in taken:
        rep.not_converted(f"{pp}.name", f"{name} is already used by another profile; the profile is skipped")
        return None
    taken.add(name)
    if "owner" in pr:
        rep.not_converted(f"{pp}.owner", "Keelson takes the owner from --owner")
    for k in ("plugins", "tools", "resourceQuota"):
        if k in pr:
            rep.not_converted(f"{pp}.{k}", "Keelson has no equivalent")
    people = {owner.lower(): [owner, "owner"]}  # lowercased email -> [email as first seen, role]
    for j, m in enumerate(as_list(pr.get("members"), f"{pp}.members", rep)):
        mp = f"{pp}.members[{j}]"
        if not isinstance(m, dict):
            rep.not_converted(mp, "not a map")
            continue
        report_extra(rep, mp, m, ("user", "group", "access"))
        if m.get("access") is not None and not isinstance(m["access"], dict):
            rep.not_converted(f"{mp}.access", "not a map; the member is skipped")
            continue
        access = m.get("access") or {}
        report_extra(rep, f"{mp}.access", access, ("role", "notebooksAccess"))
        role = access.get("role")
        if role is None:
            role = "view"
            rep.add(f"not converted: {mp}.access.role: not set, so the member gets view")
        elif role not in ("edit", "view"):
            rep.not_converted(f"{mp}.access.role", "not edit or view; the member is skipped")
            continue
        if access.get("notebooksAccess") is False:
            rep.not_converted(f"{mp}.access.notebooksAccess", "Keelson has no equivalent; the member gets the role's full access")
        for email in member_emails(m, mp, users, groups, rep):
            had = people.setdefault(email.lower(), [email, None])
            if had[1] is not None:
                rep.add(f"not converted: {mp}: {had[0]} is listed more than once; kept {max(had[1], role, key=ROLES.get)}")
            had[1] = max(had[1] or role, role, key=ROLES.get)
    bindings = {}  # (binding key, role) -> email; the chart rejects two emails with one KFAM binding name
    for key in list(people):
        email, role = people[key]
        if role != "owner" and (binding_key(email), role) in bindings:
            rep.not_converted(pp, f"{email} gives the same KFAM binding name as {bindings[binding_key(email), role]}; "
                              "it is skipped")
            del people[key]
        elif role != "owner":
            bindings[binding_key(email), role] = email
    prof = {"name": name, "owner": owner}
    for role, key in (("edit", "contributors"), ("view", "viewers")):
        if any(r == role for _, r in people.values()):
            prof[key] = [e for e, r in people.values() if r == role]
    return prof


def convert_profiles(src, rep, out, owner):
    """deployKF users, groups and profiles -> Keelson profiles[]. Returns True when --owner is missing."""
    if not src.has(PROFILES):
        return False
    users, groups = profile_users(src, rep)
    pd, pdp = src.get(f"{PROFILES}.profileDefaults"), f"{PROFILES}.profileDefaults"
    for k in pd if isinstance(pd, dict) else []:
        rep.not_converted(key_path(pdp, k), "Keelson has no profile defaults")
    if pd is not None and not isinstance(pd, dict):
        rep.not_converted(pdp, "Keelson has no profile defaults")
    path = f"{PROFILES}.profiles"
    items = as_list(src.get(path), path, rep)
    stand_in = owner or "owner@example.com"  # without --owner, find out whether a profile converts
    taken = set()
    result = [x for i, pr in enumerate(items)
              if (x := convert_profile(pr, f"{path}[{i}]", stand_in, users, groups, rep, taken))]
    if result and owner is None:
        return True
    if result:
        out["profiles"] = result
        rep.todo(f"the owner of every profile is {owner} (from --owner), with admin access to the profile")
    return False
