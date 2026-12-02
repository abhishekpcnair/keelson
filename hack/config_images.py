"""Images that a module runs but names only in config, not in a container list (#180).

KServe injects its storage initializer, agent and router into user pods from ConfigMap/inferenceservice-config
and ClusterStorageContainer/default. hack/list_images.py adds the `fields` images to the release image list.
extract() runs on each build of a listed module and fails on a stale `fields` entry; on drift (an unclassified
key named `*image(s)`, or an image-shaped string, in a non-CRD object outside container lists and WorkspaceKind
image options); and on a changed `off` field. A listed ConfigMap is read as JSON per data key (not `_example`),
container lists included. A `fields` pair (image location, version location) lists the joined image; its version
must be a vX.Y.Z tag (#223; kustomize-check also ties it to the controller tag). Not caught: an image with no
slash (`busybox:1.36`) under another key, or one built into a binary. A new row needs an issue and Advisor approval.
"""
import json
import re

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
}

_DIGEST = r"@sha256:[0-9a-f]{64}"
_TAG = rf":\w[\w.-]{{0,127}}(?:{_DIGEST})?"
_REF = rf"(?:[a-z0-9.-]+(?::[0-9]+)?/)?[a-z0-9._-]+(?:/[a-z0-9._-]+)+(?:{_TAG}|{_DIGEST})"
IMAGE = re.compile(rf"(?<![\w.:/@-])({_REF})(?![\w.:/@-])")
PINNED = re.compile(r"v[0-9]+\.[0-9]+\.[0-9]+")
CONTAINER_LISTS = ("containers", "initContainers", "ephemeralContainers")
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
    for part in path.split("."):
        if not isinstance(tree, dict) or part not in tree:
            return None
        tree = tree[part]
    return tree


def _view(obj, d, listed, errors, fix):
    """(tree, hits) of one object. A listed ConfigMap's tree is its data, read as JSON per key."""
    if d.get("kind") != "ConfigMap":
        return d, _hits(d)
    rest, data = {k: v for k, v in d.items() if k != "data"}, (d.get("data") or {})
    data = {k: v for k, v in data.items() if k != "_example"}
    if obj not in listed:
        return d, _hits(rest) + _hits(data, "data")
    tree = {}
    for key, raw in data.items():
        try:
            tree[key] = json.loads(raw)
        except (TypeError, ValueError):
            errors.append(f"{obj} data.{key} is not JSON {fix}")
    return tree, _hits(rest) + _hits(tree, skip=())  # images_in_docs never reads this JSON


def extract(module, docs, table=CONFIG_IMAGES):
    """({image: [locations]}, [errors]) for one module's build."""
    row = table.get(module)
    if row is None:
        return {}, []
    fix = f"(#{row['issue']}; classify it in hack/config_images.py)"
    offs = row.get("off") or {}
    listed = set(row["fields"]) | set(offs)
    images, errors, seen = {}, [], set()
    for d in docs:
        if not isinstance(d, dict) or d.get("kind") == "CustomResourceDefinition":
            continue
        obj = f"{d.get('kind')}/{(d.get('metadata') or {}).get('name')}"
        tree, hits = _view(obj, d, listed, errors, fix)
        known = {p for loc in row["fields"].get(obj, []) for p in ((loc,) if isinstance(loc, str) else loc)}
        if d.get("kind") == "WorkspaceKind":
            known |= {p for p, _ in hits if WSK_OPTION.fullmatch(p)}
        if obj in seen:  # listed objects are keyed Kind/name, so one name in two namespaces is ambiguous
            errors.append(f"{obj} is in the {module} build more than once {fix}")
            continue
        seen |= {obj} & listed
        for loc in row["fields"].get(obj, []):
            if not isinstance(loc, str):  # a pair: KServe joins image + ":" + version
                base, ver = _get(tree, loc[0]), _get(tree, loc[1])
                v, loc = (f"{base}:{ver}" if _bare(base) and isinstance(ver, str) else (base, ver)), " + ".join(loc)
                if is_image(v) and not PINNED.fullmatch(ver):  # still listed: list_images compares the repository
                    errors.append(f"{obj} {loc} tag {ver!r} is not a pinned tag (is the #223 patch in "
                                  f"keelson.translate.kserve missing?) {fix}")
            else:
                v = _get(tree, loc)
            if is_image(v):
                images.setdefault(v, []).append(f"{obj} {loc}")
            else:
                errors.append(f"{obj} {loc} is {v!r}, not an image reference; the entry is stale {fix}")
        for key, want in offs.get(obj, {}).items():
            have = tree.get(key) if isinstance(tree, dict) else None
            for f, value in want.items():
                if not isinstance(have, dict) or f not in have or (type(have[f]), have[f]) != (type(value), value):
                    errors.append(f"{obj} {key}.{f} is not {value!r}: the feature may be on, so its images must be classified {fix}")
            known |= {p for p, _ in hits if p == key or p.startswith(key + ".")}
        errors += [f"{obj} {p}: new image key or value {v!r} outside a container list {fix}" for p, v in hits if p not in known]
    errors += [f"{obj} is not in the {module} build; the entry is stale {fix}" for obj in sorted(listed - seen)]
    return images, errors


def describe(module, locations, table=CONFIG_IMAGES):
    """The images.json `config` value: where the module names the image."""
    return f"{module}: {'; '.join(locations)} (#{table[module]['issue']})"
