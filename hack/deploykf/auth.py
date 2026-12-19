# SPDX-License-Identifier: Apache-2.0
"""deployKF Dex static users and connectors -> Keelson auth.dex.connectors."""
import re

from .common import AUTH, DOMAIN_RE, EMAIL_RE, as_list, is_true, key_path, report_extra

ID_RE = re.compile(r"[a-z0-9-]{1,63}")
URL_RE = re.compile(r"https?://\S+")
TENANT_RE = re.compile(r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}|" + DOMAIN_RE.pattern.replace(")*", ")+"))
GHE_HOST_RE = re.compile(DOMAIN_RE.pattern + r"(:[0-9]{1,5})?")

CONNECTOR_KEYS = ("type", "id", "name", "config", "configExistingSecret", "configExistingSecretKey")
# Connector ids whose Secret name dex-<id> is upstream's own Secret (the schema rejects it, #148).
RESERVED_IDS = ("oidc-client", "passwords")
MULTI_TENANT = ("common", "consumers", "organizations")
EXTRA = "Keelson has no field for it (extraConfig is unsupported; docs/configuration/authentication.md)"
is_bool = lambda v: isinstance(v, bool)  # noqa: E731


def convert_auth(src, rep):
    users = src.get(f"{AUTH}.dex.staticPasswords")
    if users is None or users == []:
        return
    path = f"{AUTH}.dex.staticPasswords"
    rep.explained.add(path)
    entries = users if isinstance(users, list) else []
    for u in entries:
        email = u.get("email") if isinstance(u, dict) else None
        if isinstance(email, str) and EMAIL_RE.fullmatch(email):
            rep.add(f"not converted: {path}: static user {email}: Keelson has only upstream's user@example.com (Kind and dev)")
        else:
            rep.add(f"not converted: {path}: an entry without a valid email")
    if not entries:
        rep.add(f"not converted: {path}: Keelson has only upstream's user@example.com (Kind and dev)")


def str_list(v):
    return isinstance(v, list) and v != [] and all(isinstance(x, str) and x != "" for x in v)


def copy_keys(cfg, p, rep, out, rules):
    """rules: (key, check, reason[, Keelson key]). Copy a valid value; report an invalid one."""
    for key, ok, why, *dst in rules:
        if key in cfg:
            if ok(cfg[key]):
                out[dst[0] if dst else key] = cfg[key]
            else:
                rep.not_converted(f"{p}.{key}", why)


def connector_oidc(cfg, p, rep, out, cid):
    if not (isinstance(cfg.get("issuer"), str) and URL_RE.fullmatch(cfg["issuer"])):
        rep.not_converted(f"{p}.issuer", "missing or not an http(s) URL; the connector is not converted")
        return False
    out["issuer"] = cfg["issuer"]
    copy_keys(cfg, p, rep, out, [("scopes", str_list, "not a list of scopes; Keelson uses openid, profile, email, groups")])
    if "scopes" not in cfg:
        out["scopes"] = ["openid", "profile", "email"]  # Dex's default; Keelson's adds groups
    if cfg.get("insecureEnableGroups") is not True:
        rep.not_converted(f"{p}.insecureEnableGroups", "false or not set; Keelson always enables groups from the ID token")
    cm = cfg.get("claimMapping")
    for k in cm if isinstance(cm, dict) else []:
        if k == "groups" and isinstance(cm[k], str) and cm[k]:
            out["groupsClaim"] = cm[k]
        else:
            rep.not_converted(key_path(f"{p}.claimMapping", k), EXTRA)
    if cm is not None and not isinstance(cm, dict):
        rep.not_converted(f"{p}.claimMapping", "not a map")
    return {"issuer", "scopes", "claimMapping", "insecureEnableGroups"}


def connector_microsoft(cfg, p, rep, out, cid):
    tenant = cfg.get("tenant")
    if isinstance(tenant, str) and tenant.lower() in MULTI_TENANT:
        rep.not_converted(f"{p}.tenant", "Keelson rejects multi-tenant values (any account could log in); the connector is not converted")
        return False
    if not (isinstance(tenant, str) and len(tenant) <= 253 and TENANT_RE.fullmatch(tenant)):
        rep.not_converted(f"{p}.tenant", "missing or not a tenant ID or lowercase domain; the connector is not converted")
        return False
    out["tenant"] = tenant
    if "groups" in cfg and not is_true(cfg.get("useGroupsAsWhitelist")):
        rep.not_converted(f"{p}.groups", "Keelson sends groups to Dex only as an allow list (useGroupsAsWhitelist: true)")
    elif "groups" in cfg:
        copy_keys(cfg, p, rep, out, [("groups", str_list, "not a list of group names", "allowedGroups")])
    copy_keys(cfg, p, rep, out, [
        ("onlySecurityGroups", is_bool, "not true or false"),
        ("groupNameFormat", lambda v: v in ("name", "id"), "not name or id"),
        ("emailToLowercase", is_bool, "not true or false"),
    ])
    out.setdefault("emailToLowercase", False)  # Dex's default; Keelson's is true
    return {"tenant", "groups", "useGroupsAsWhitelist", "onlySecurityGroups", "groupNameFormat", "emailToLowercase"}


def connector_github(cfg, p, rep, out, cid):
    orgs = []
    for j, o in enumerate(cfg.get("orgs") if isinstance(cfg.get("orgs"), list) else []):
        if not (isinstance(o, dict) and isinstance(o.get("name"), str) and o["name"]):
            rep.not_converted(f"{p}.orgs[{j}]", "an entry without a name")
            continue
        report_extra(rep, f"{p}.orgs[{j}]", o, ("name", "teams"))
        org = {"name": o["name"]}
        copy_keys(o, f"{p}.orgs[{j}]", rep, org, [("teams", str_list, "not a list of team names; the org has no team limit")])
        orgs.append(org)
    if not orgs:
        rep.not_converted(f"{p}.orgs", "missing or empty. Keelson requires orgs, so that any GitHub user can't log in; "
                          "the connector is not converted")
        return False
    out["orgs"] = orgs
    copy_keys(cfg, p, rep, out, [
        ("teamNameField", lambda v: v in ("name", "slug", "both"), "not name, slug or both"),
        ("useLoginAsID", is_bool, "not true or false"),
    ])
    out.setdefault("teamNameField", "name")  # Dex's default; Keelson's is slug
    ent = {}
    copy_keys(cfg, p, rep, ent, [("hostName", lambda v: isinstance(v, str) and len(v) <= 259 and GHE_HOST_RE.fullmatch(v),
                                  "not a lowercase host name without scheme or path")])
    if ent:
        out["enterprise"] = ent
    if "rootCA" in cfg and ent:
        rep.todo(f"connector {cid}: make a Secret in namespace auth with the CA certificate (key ca.crt) "
                 "and set its name in enterprise.rootCASecretRef.name")
    elif "rootCA" in cfg:
        rep.not_converted(f"{p}.rootCA", "used only with a converted hostName")
    if "loadAllGroups" in cfg:
        rep.not_converted(f"{p}.loadAllGroups", "Keelson does not support it: groups come from orgs")
    return {"orgs", "teamNameField", "useLoginAsID", "hostName", "rootCA", "loadAllGroups"}


TYPE_CONVERTERS = {"oidc": connector_oidc, "microsoft": connector_microsoft, "github": connector_github}
DROPPED = {"clientID": "inline credentials are never copied", "clientSecret": "inline credentials are never copied",
           "redirectURI": "Keelson sets it from domain"}


def convert_connector(c, p, rep):
    """One deployKF connector -> one Keelson connector, or None. Copies allowlisted keys only."""
    if not isinstance(c, dict):
        rep.not_converted(p, "not a map")
        return None
    report_extra(rep, p, c, CONNECTOR_KEYS)
    ctype, cid, cfg = c.get("type"), c.get("id"), c.get("config")
    if not (isinstance(ctype, str) and ctype in TYPE_CONVERTERS):
        rep.not_converted(f"{p}.type", "Keelson has oidc, microsoft and github connectors only; write this one by hand")
        return None
    if not (isinstance(cid, str) and ID_RE.fullmatch(cid)):
        rep.not_converted(f"{p}.id", "not a valid Keelson id (lowercase letters, digits and -, at most 63); it is not renamed")
        return None
    if c.get("configExistingSecret") is not None:
        rep.not_converted(f"{p}.configExistingSecret", "the config is in a Secret the converter can't read; write the connector by hand")
        return None
    if not isinstance(cfg, dict):
        rep.not_converted(f"{p}.config", "missing or not a map")
        return None
    conv = {"type": ctype, "id": cid}
    copy_keys(c, p, rep, conv, [("name", lambda v: isinstance(v, str) and v.strip() != "" and v.isprintable(),
                                 "not a one-line text; the login button shows the id")])
    cp = f"{p}.config"
    known = TYPE_CONVERTERS[ctype](cfg, cp, rep, conv, cid)
    for k in cfg:
        if k in DROPPED:
            rep.not_converted(f"{cp}.{k}", DROPPED[k])
        elif known is not False and k not in known:
            rep.not_converted(key_path(cp, k), EXTRA)
    if known is False:
        return None
    secret = f"dex-connector-{cid}" if cid in RESERVED_IDS else f"dex-{cid}"
    conv["secretRef"] = {"name": secret}
    if cid in RESERVED_IDS:
        rep.todo(f"connector {cid}: dex-{cid} is upstream's own Secret, so the Secret is named {secret}")
    rep.todo(f"kubectl -n auth create secret generic {secret} "
             "--from-literal=clientID=<client id> --from-literal=clientSecret=<client secret>")
    return conv


def convert_connectors(src, rep, out):
    path = f"{AUTH}.dex.connectors"
    items = src.get(path)
    if items is None or items == []:
        return
    rep.explained.add(path)
    result, seen = [], set()
    for i, c in enumerate(as_list(items, path, rep)):
        conv = convert_connector(c, f"{path}[{i}]", rep)
        if conv is None:
            continue
        if conv["id"] in seen:
            rep.not_converted(f"{path}[{i}].id", f"{conv['id']} is already used by another connector")
            continue
        seen.add(conv["id"])
        result.append(conv)
    if not result:
        return
    out["auth"] = {"dex": {"connectors": result}}
    if "domain" not in out:
        rep.todo("set domain: the output does not render until it is set, because connectors need it")
    rep.todo("for production set environment: production, auth.oidcClient.secretRef and auth.cookie.secretRef, "
             "and auth.staticUsers.enabled: false (docs/configuration/authentication.md)")

