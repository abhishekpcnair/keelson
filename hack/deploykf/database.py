# SPDX-License-Identifier: Apache-2.0
"""deployKF external MySQL for Pipelines and Katib -> Keelson database."""
import re

from .common import HOST_RE, KATIB, KFP, as_port, is_true, valid_secret_name

KATIB_DB_ISSUE = 167
KEY_RE = re.compile(r"[-._a-zA-Z0-9]+")
DBNAME_RE = re.compile(r"[A-Za-z0-9_]+")

DEFAULT_SECRET = "kfp-db"
# upstream-fact: deployKF key -> (Keelson key, upstream name at 26.10.0)
DATABASES = [
    ("pipelinesDatabase", "pipeline", "mlpipeline"),
    ("cacheDatabase", "cache", "cachedb"),
    ("metadataDatabase", "metadata", "metadb"),
]


def convert_database(src, rep, out):
    m = f"{KFP}.mysql"
    if not is_true(src.get(f"{m}.useExternal")):
        if src.get(f"{KFP}.enabled", use=False) is not False:
            rep.todo(
                "if deployKF used its embedded MySQL, Keelson starts with an empty bundled database: "
                "Pipelines runs and experiments are not moved"
            )
        return
    src.use("deploykf_opt.deploykf_mysql.enabled")
    host = src.get(f"{m}.host")
    if not (isinstance(host, str) and HOST_RE.fullmatch(host) and len(host) <= 253):
        rep.not_converted(f"{m}.host", "missing or not a valid host name; database.mode stays bundled")
        rep.todo("set database.mode: external and database.external.host by hand")
        return
    ext = {"host": host}
    port = src.get(f"{m}.port")
    if port is not None and port != "":
        p = as_port(port)
        if p is None:
            rep.not_converted(f"{m}.port", "not a valid port; Keelson uses 3306")
        elif p != 3306:
            ext["port"] = p

    a = f"{m}.auth"
    for k in ("username", "password"):
        if src.get(f"{a}.{k}") is not None:
            rep.not_converted(f"{a}.{k}", "inline credentials are never copied")
    secret = src.get(f"{a}.existingSecret")
    ref = {}
    if isinstance(secret, str) and secret == "mysql-secret":
        rep.not_converted(f"{a}.existingSecret", "the name mysql-secret is upstream's Secret with public literals")
        ref["name"] = DEFAULT_SECRET
        rep.todo(f"copy your Secret mysql-secret to a Secret named {DEFAULT_SECRET} in namespace kubeflow")
    elif valid_secret_name(secret):
        ref["name"] = secret
        rep.todo(f"create Secret {secret} in namespace kubeflow on the new cluster, with the MySQL user name and password")
    else:
        if secret is not None:
            rep.not_converted(f"{a}.existingSecret", "not a valid Secret name")
        ref["name"] = DEFAULT_SECRET
        rep.todo(
            f"kubectl -n kubeflow create secret generic {DEFAULT_SECRET} "
            "--from-literal=username=<user> --from-literal=password=<password>"
        )
    keep_keys = valid_secret_name(secret)
    for dk, kk, std in (("existingSecretUsernameKey", "usernameKey", "username"),
                        ("existingSecretPasswordKey", "passwordKey", "password")):
        v = src.get(f"{a}.{dk}")
        if v is None or v == std or not keep_keys:
            continue
        if isinstance(v, str) and KEY_RE.fullmatch(v):
            ref[kk] = v
        else:
            rep.not_converted(f"{a}.{dk}", f"not a valid Secret key; Keelson uses {std}")
    ext["secretRef"] = ref

    dbs = {}
    for dk, kk, std in DATABASES:
        path = f"{KFP}.mysqlDatabases.{dk}"
        v = src.get(path)
        if isinstance(v, int) and not isinstance(v, bool):
            v = str(v)
        if v is None:
            rep.todo(f"{path} is not set, so deployKF used its own default name. Set database.external.databases.{kk} to the real name")
        elif not (isinstance(v, str) and DBNAME_RE.fullmatch(v)):
            rep.not_converted(path, "not a valid database name")
        elif v != std:
            dbs[kk] = v
    if dbs:
        ext["databases"] = dbs
    out["database"] = {"mode": "external", "external": ext}
    rep.todo(
        "copy the Pipelines databases into new databases (mysqldump) before you install Keelson. "
        "Never share them between installs (docs/guides/from-deploykf.md)"
    )


def convert_katib(src, rep):
    if not is_true(src.get(f"{KATIB}.mysql.useExternal")):
        return
    for k in ("mysql", "mysqlDatabase"):
        path = f"{KATIB}.{k}"
        if src.has(path):
            src.use(path)
            rep.not_converted(path, f"set database.external.katib.enabled yourself; see docs/modules/katib.md#external-mysql (#{KATIB_DB_ISSUE})")
