"""Images that a module runs but names only in config, env or args, not in a container image (#180, #222).

KServe injects its storage initializer, agent and router into user pods from ConfigMap/inferenceservice-config
and ClusterStorageContainer/default. hack/list_images.py adds the `fields` images to the release image list.
extract() runs on each build of a listed module and fails on a stale `fields` entry; on drift (an unclassified
key named `*image(s)`, or an image-shaped string, in a non-CRD object outside container lists and WorkspaceKind
image options, or in a container's env values, args or command); and on a changed `off` field. A listed ConfigMap
is read per data key (not `_example`), container lists included, as JSON unless `format` says `yaml` or `raw`.
A location may start with a data key that holds dots (the longest key wins); `[]` reads every list item (each
must be an image; an empty list is stale); `containers[<name>].env[<VAR>]` reads a container's env value, and
`containers[<name>].args` lists every image in its args and command, with no drift error for them (#222). A
`fields` pair (image location, version location) lists the joined image; its version must be a vX.Y.Z tag (#223;
kustomize-check also ties it to the controller tag). `copies` names generator ConfigMaps (fnmatch, for the hash)
whose images at the given keys copy the repository of a container image in the build; nothing is listed from them.
Not caught: an image with no slash (`busybox:1.36`) under another key, or one composed in code (kfp-profile-controller
joins kfp-frontend and KFP_VERSION) or built into a binary. A new row needs an issue and Advisor approval.
"""
import fnmatch
import json
import re

import yaml

CONFIG_IMAGES = {
    "kserve": {
        "issue": 180,
        "fields": {
            "ClusterStorageContainer/default": ["spec.container.image"],
            "ConfigMap/inferenceservice-config": [
                "storageInitializer.image", "localModel.defaultJobImage",
                "agent.image", "batcher.image", "logger.image", "router.image",
                ("explainers.art.image", "explainers.art.defaultImageVersion")],  # pinned by #223's patch
        },
        "off": {"ConfigMap/inferenceservice-config": {"kernelcache": {"enabled": False}}},
    },
    "knative-serving": {
        "issue": 222,
        "fields": {"ConfigMap/config-deployment": ["queue-sidecar-image"], "Image/queue-proxy": ["spec.image"]},
        "format": {"ConfigMap/config-deployment": "raw"},
    },
    "katib": {
        "issue": 222,
        "fields": {
            "ConfigMap/katib-config": [f"katib-config.yaml.runtime.{k}[].image"
                                       for k in ("metricsCollectors", "suggestions", "earlyStoppings")],
            "ConfigMap/trial-templates": [f"{k}.template.spec.containers[].image" for k in (
                "defaultTrialTemplate.yaml.spec", "enasCPUTemplate.spec",
                "pytorchJobTemplate.spec.pytorchReplicaSpecs.Master", "pytorchJobTemplate.spec.pytorchReplicaSpecs.Worker")],
        },
        "format": {"ConfigMap/katib-config": "yaml", "ConfigMap/trial-templates": "yaml"},
    },
    "pipelines": {
        "issue": 222,
        "fields": {
            "Deployment/ml-pipeline": [f"spec.template.spec.containers[ml-pipeline-api-server].env[{v}]"
                                       for v in ("V2_DRIVER_IMAGE", "V2_LAUNCHER_IMAGE")],
            "Deployment/workflow-controller": ["spec.template.spec.containers[workflow-controller].args"],
            "ConfigMap/pipeline-install-config": ["cacheImage"],
        },
        "format": {"ConfigMap/pipeline-install-config": "raw"},
        "copies": {"ConfigMap/ml-pipeline-ui-signing-key-init-*": ["image", "job-template"]},
    },
    "cert-manager": {
        "issue": 222,
        "fields": {"Deployment/cert-manager": ["spec.template.spec.containers[cert-manager-controller].args"]},
    },
}

_DIGEST = r"@sha256:[0-9a-f]{64}"
_TAG = rf":\w[\w.-]{{0,127}}(?:{_DIGEST})?"
_REF = rf"(?:[a-z0-9.-]+(?::[0-9]+)?/)?[a-z0-9._-]+(?:/[a-z0-9._-]+)+(?:{_TAG}|{_DIGEST})"
IMAGE = re.compile(rf"(?<![\w.:/@-])({_REF})(?![\w.:/@-])")
PINNED = re.compile(r"v[0-9]+\.[0-9]+\.[0-9]+")
CONTAINER_LISTS = ("containers", "initContainers", "ephemeralContainers")
FORMATS = {"json": json.loads, "yaml": yaml.safe_load, "raw": str}
WSK_OPTION = re.compile(r"spec\.podTemplate\.options\.imageConfig\.values\[\d+\]\.spec\.image")


def is_image(s) -> bool:
    return isinstance(s, str) and IMAGE.fullmatch(s) is not None


def _hits(node, path="", out=None, key_hit=False, skip=CONTAINER_LISTS):
    """(path, string) of each image key or image-shaped string under node, skipping `skip` lists."""
    out = [] if out is None else out
    if isinstance(node, dict):
        for k, v in node.items():
            if not (k in skip and isinstance(v, list)):
                _hits(v, f"{path}.{k}" if path else str(k), out, key_hit or str(k).lower().endswith(("image", "images")), skip)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            _hits(v, f"{path}[{i}]", out, key_hit, skip)
    elif isinstance(node, str):
        out += [(path, node)] if key_hit else [(path, m.group(1)) for m in IMAGE.finditer(node)]
    return out


def _bare(base) -> bool:
    """An image name with no tag or digest, which KServe joins to a version with ':'."""
    return isinstance(base, str) and bool(base) and "@" not in base and ":" not in base.rsplit("/", 1)[-1]


def _get(tree, path):
    """The values at path. A dict key may hold dots (the longest key wins); `[]` is every list item (#222)."""
    if not path:
        return [tree]
    if path.startswith("[]"):
        return [v for item in (tree if isinstance(tree, list) and tree else [None]) for v in _get(item, path[2:].lstrip("."))]
    keys = [k for k in tree if isinstance(k, str) and (path == k or path.startswith((f"{k}.", f"{k}[")))] if isinstance(tree, dict) else []
    if not keys:
        return [None]
    k = max(keys, key=len)
    return _get(tree[k], path[len(k):].lstrip("."))


def _repo(image):
    return re.sub(rf"(?:{_TAG}|{_DIGEST})$", "", image)


def _containers(node, path=""):
    """(path, container) of each container under node; the path names it `containers[<name>]`."""
    if isinstance(node, dict):
        for k, v in node.items():
            p = f"{path}.{k}" if path else str(k)
            listed = k in CONTAINER_LISTS and isinstance(v, list)
            yield from ((f"{p}[{c.get('name')}]", c) for c in v if isinstance(c, dict)) if listed else _containers(v, p)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from _containers(v, f"{path}[{i}]")


def _container_hits(d):
    """(path, string) of each image in a container's env values (key and value net), args and command (#222)."""
    out = []
    for at, c in _containers(d):
        for e in c.get("env") or []:
            if isinstance(e, dict):
                _hits(e.get("value"), f"{at}.env[{e.get('name')}]", out, str(e.get("name")).lower().endswith(("image", "images")))
        for a in (c.get("args") or []) + (c.get("command") or []):
            _hits(a, f"{at}.args", out)
    return out


def _view(obj, d, listed, fmt, errors, fix):
    """(tree, hits) of one object. A listed ConfigMap's tree is its data, read per key as `fmt`."""
    if d.get("kind") != "ConfigMap":
        return d, _hits(d)
    rest, data = {k: v for k, v in d.items() if k != "data"}, (d.get("data") or {})
    data = {k: v for k, v in data.items() if k != "_example"}
    if obj not in listed:
        return d, _hits(rest) + _hits(data, "data")
    tree, parse = {}, FORMATS[fmt]
    for key, raw in data.items():
        try:
            tree[key] = parse(raw)
        except (TypeError, ValueError, yaml.YAMLError):
            errors.append(f"{obj} data.{key} is not {fmt.upper()} {fix}")
    return tree, _hits(rest) + _hits(tree, skip=())  # images_in_docs never reads this data


def extract(module, docs, table=CONFIG_IMAGES):
    """({image: [locations]}, [errors]) for one module's build."""
    row = table.get(module)
    if row is None:
        return {}, []
    fix = f"(#{row['issue']}; classify it in hack/config_images.py)"
    offs, fmt, copies = row.get("off") or {}, row.get("format") or {}, row.get("copies") or {}
    listed = set(row["fields"]) | set(offs)
    bad = [f"format names {o}, which is not in fields or off {fix}" for o in sorted(set(fmt) - listed)]
    bad += [f"format of {o} is {f!r}, not json, yaml or raw {fix}" for o, f in sorted(fmt.items()) if f not in FORMATS]
    if bad:
        return {}, bad
    repos = {_repo(c["image"]) for d in docs for _, c in _containers(d) if isinstance(c.get("image"), str)}
    images, errors, seen, copied = {}, [], set(), set()
    for d in docs:
        if not isinstance(d, dict) or d.get("kind") == "CustomResourceDefinition":
            continue
        obj = f"{d.get('kind')}/{(d.get('metadata') or {}).get('name')}"
        pattern = next((p for p in copies if fnmatch.fnmatchcase(obj, p)), None)
        tree, hits = _view(obj, d, listed | {obj} if pattern else listed, "raw" if pattern else fmt.get(obj, "json"), errors, fix)
        hits += (chits := _container_hits(d))
        known = {p for loc in row["fields"].get(obj, []) for p in ((loc,) if isinstance(loc, str) else loc)}
        if d.get("kind") == "WorkspaceKind":
            known |= {p for p, _ in hits if WSK_OPTION.fullmatch(p)}
        if pattern:  # a generator input: its images copy a container image of this build, so none is listed
            copied.add(pattern)
            known |= set(copies[pattern])
            errors += [f"{obj} {p}: {v!r} is not a copy of a container image in the {module} build {fix}"
                       for p, v in hits if p in copies[pattern] and _repo(v) not in repos]
        if obj in seen:  # listed objects are keyed Kind/name, so one name in two namespaces is ambiguous
            errors.append(f"{obj} is in the {module} build more than once {fix}")
            continue
        seen |= {obj} & listed
        for loc in row["fields"].get(obj, []):
            if not isinstance(loc, str):  # a pair: KServe joins image + ":" + version
                base, ver = _get(tree, loc[0])[0], _get(tree, loc[1])[0]
                v, loc = (f"{base}:{ver}" if _bare(base) and isinstance(ver, str) else (base, ver)), " + ".join(loc)
                if is_image(v) and not PINNED.fullmatch(ver):  # still listed: list_images compares the repository
                    errors.append(f"{obj} {loc} tag {ver!r} is not a pinned tag (is the #223 patch in "
                                  f"keelson.translate.kserve missing?) {fix}")
                values = [v]
            else:
                values = [v for p, v in chits if p == loc] or _get(tree, loc)
            for v in values:
                if not is_image(v):
                    errors.append(f"{obj} {loc} is {v!r}, not an image reference; the entry is stale {fix}")
                elif f"{obj} {loc}" not in images.setdefault(v, []):
                    images[v].append(f"{obj} {loc}")
        for key, want in offs.get(obj, {}).items():
            have = tree.get(key) if isinstance(tree, dict) else None
            for f, value in want.items():
                if not isinstance(have, dict) or f not in have or (type(have[f]), have[f]) != (type(value), value):
                    errors.append(f"{obj} {key}.{f} is not {value!r}: the feature may be on, so its images must be classified {fix}")
            known |= {p for p, _ in hits if p == key or p.startswith(key + ".")}
        errors += [f"{obj} {p}: new image key or value {v!r} outside a container image {fix}"
                   for p, v in hits if p not in known and re.sub(r"\[\d+\]", "[]", p) not in known]
    errors += [f"{obj} is not in the {module} build; the entry is stale {fix}" for obj in sorted(listed - seen)]
    errors += [f"no object matches {p} in the {module} build; the entry is stale {fix}" for p in sorted(set(copies) - copied)]
    return images, errors


def describe(module, locations, table=CONFIG_IMAGES):
    """The images.json `config` value: where the module names the image."""
    return f"{module}: {'; '.join(locations)} (#{table[module]['issue']})"
