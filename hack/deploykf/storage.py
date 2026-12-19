# SPDX-License-Identifier: Apache-2.0
"""deployKF external object store: reported only, until #38."""
import re

from .common import HOST_RE, KFP, is_true, valid_secret_name

S3_ISSUE = 38
BUCKET_RE = re.compile(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]")


def convert_object_store(src, rep):
    """Report only. storage.remoteSync (#38) copies the bundled store; it does not replace it."""
    os_path, b_path = f"{KFP}.objectStore", f"{KFP}.bucket"
    if not is_true(src.get(f"{os_path}.useExternal")):
        if src.get(f"{KFP}.enabled", use=False) is not False:
            rep.todo(
                "if deployKF used its embedded MinIO, Keelson starts with an empty bundled SeaweedFS: "
                "Pipelines artifacts are not moved"
            )
        return
    src.use(os_path)
    src.use(b_path)
    src.use("deploykf_opt.deploykf_minio.enabled")
    host = src.get(f"{os_path}.host")
    bucket = src.get(f"{b_path}.name")
    secret = src.get(f"{os_path}.auth.existingSecret")
    parts = []
    if isinstance(host, str) and HOST_RE.fullmatch(host):
        parts.append(f"host {host}")
    if isinstance(bucket, str) and BUCKET_RE.fullmatch(bucket):
        parts.append(f"bucket {bucket}")
    if valid_secret_name(secret):
        parts.append(f"Secret {secret}")
    detail = (": " + ", ".join(parts)) if parts else ""
    rep.explained.add(os_path)
    rep.add(f"not convertible yet (#{S3_ISSUE}): {os_path}{detail}")
    for k in ("accessKey", "secretKey"):
        if src.get(f"{os_path}.auth.{k}", use=False) is not None:
            rep.add(f"not converted: {os_path}.auth.{k}: inline credentials are never copied")
    rep.todo("Keelson keeps Pipelines artifacts in its bundled SeaweedFS until #38")
