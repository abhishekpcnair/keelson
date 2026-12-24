#!/usr/bin/env python3
"""Read rendered chart output as module records, one reader for every gate (#380, ADR 0012).

A rendered document is one of three things:
  a delivery object  an object of a GitOps engine that the reader has a handler for
  a plain resource   anything outside the engine API groups (component mode output, ADR 0004)
  an error           any other kind whose API group ends in an ENGINE_GROUPS entry
An engine kind without a handler is never skipped: a gate that can't read a render must fail.
This file reads ArgoCD only. The Flux handlers, the Flux rules and the parity check build on
the same record, so a new field is added here and nowhere else.

The record (Module), one per delivery object that deploys something:
  file       the rendered file it came from
  kind       the delivery kind, e.g. Application
  name       metadata.name
  module     the keelson.io/module label, or None
  instance   the keelson.io/instance label, or None
  engine     argocd
  order      the sync wave as rendered (a string), or None
  edges      names this object waits for; ArgoCD orders by wave, so always empty there
  sources    one Source per source; `source` is the first, or None
  patches    every {patch, target} entry of every source, in render order
  namespace  the namespace it deploys into, or None
  keep       sorted kinds a keep patch stops the engine from pruning
  ignore     (group, kind, name, fields) per ignore rule; fields are the paths as rendered
  doc        the document itself, for a check that is about one engine only
A Source holds repo and revision, then path (a Git path) or chart, release and values (a Helm
chart; `version` is the revision). `raw` is the source as rendered.

Count rule (count_errors): a parent scenario yields at least one delivery object labelled
`app.kubernetes.io/part-of: keelson` with `keelson.io/module`; a scenario whose values set
`component:` yields none. Only top-level delivery objects count. Component resources carry
`keelson.io/module` too, and are not counted.
"""
import dataclasses
import pathlib
import re

import yaml

ENGINE_GROUPS = ("argoproj.io", "toolkit.fluxcd.io")
PART_OF, MODULE_LABEL, INSTANCE_LABEL = "app.kubernetes.io/part-of", "keelson.io/module", "keelson.io/instance"
WAVE = "argocd.argoproj.io/sync-wave"
KEEP_RE = re.compile(r"^\s*argocd\.argoproj\.io/sync-options:.*\bPrune=false\b", re.M)


@dataclasses.dataclass
class Source:
    repo: str
    revision: str
    path: str = None
    chart: str = None
    release: str = None
    values: dict = dataclasses.field(default_factory=dict)
    patches: list = dataclasses.field(default_factory=list)
    raw: dict = dataclasses.field(default_factory=dict)

    @property
    def version(self):
        return self.revision


@dataclasses.dataclass
class Module:
    file: str
    kind: str
    name: str
    engine: str
    module: str = None
    instance: str = None
    order: str = None
    edges: list = dataclasses.field(default_factory=list)
    sources: list = dataclasses.field(default_factory=list)
    namespace: str = None
    keep: list = dataclasses.field(default_factory=list)
    ignore: list = dataclasses.field(default_factory=list)
    doc: dict = dataclasses.field(default_factory=dict)

    @property
    def source(self):
        return self.sources[0] if self.sources else None

    @property
    def patches(self):
        return [p for s in self.sources for p in s.patches]

    @property
    def counted(self) -> bool:
        """A Keelson delivery object, as the count rule counts it."""
        return (self.doc.get("metadata", {}).get("labels") or {}).get(PART_OF) == "keelson" and bool(self.module)


@dataclasses.dataclass
class Render:
    """What read() found. `files` has every file read, also one with no document."""
    files: list = dataclasses.field(default_factory=list)
    modules: list = dataclasses.field(default_factory=list)
    resources: list = dataclasses.field(default_factory=list)  # (file, doc) of each plain resource
    errors: list = dataclasses.field(default_factory=list)


def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def argocd_application(file, doc) -> Module:
    meta, spec = _dict(doc.get("metadata")), _dict(doc.get("spec"))
    labels, sources = _dict(meta.get("labels")), []
    for s in spec.get("sources") or ([spec["source"]] if "source" in spec else []):
        s, helm = _dict(s), _dict(_dict(s).get("helm"))
        patches = _dict(s.get("kustomize")).get("patches")
        sources.append(Source(
            repo=(s.get("repoURL") or "").rstrip("/"), revision=str(s.get("targetRevision", "")).strip(),
            path=s.get("path"), chart=s.get("chart"), release=helm.get("releaseName"),
            values=helm.get("valuesObject") or {}, patches=patches if isinstance(patches, list) else [], raw=s))
    keep = {_dict(p.get("target")).get("kind") for s in sources for p in s.patches
            if isinstance(p, dict) and KEEP_RE.search(str(p.get("patch", "")))}
    ignore = [(r.get("group", ""), r.get("kind"), r.get("name"), tuple(
               f for key in ("jsonPointers", "jqPathExpressions", "managedFieldsManagers") for f in r.get(key) or []))
              for r in spec.get("ignoreDifferences") or [] if isinstance(r, dict)]
    wave = _dict(meta.get("annotations")).get(WAVE)
    return Module(
        file=str(file), kind="Application", name=meta.get("name", "<unnamed>"), engine="argocd",
        module=labels.get(MODULE_LABEL), instance=labels.get(INSTANCE_LABEL),
        order=None if wave is None else str(wave), sources=sources,
        namespace=_dict(spec.get("destination")).get("namespace"),
        keep=sorted(k for k in keep if k), ignore=ignore, doc=doc)


# (API group, kind) -> handler. None: a known engine object that deploys nothing, so it has no record.
HANDLERS = {
    ("argoproj.io", "Application"): argocd_application,
    ("argoproj.io", "AppProject"): None,
}


def read_docs(file, docs, into: Render = None) -> Render:
    """Sort the documents of one rendered file into records, plain resources and errors."""
    out = into if into is not None else Render()
    out.files.append(str(file))
    for doc in docs:
        if not isinstance(doc, dict):
            continue
        api, kind = str(doc.get("apiVersion", "")), doc.get("kind")
        group = api.rpartition("/")[0]
        if (group, kind) in HANDLERS:
            if HANDLERS[group, kind]:
                out.modules.append(HANDLERS[group, kind](file, doc))
        elif group.endswith(ENGINE_GROUPS):
            out.errors.append(f"{file}: no reader for kind {kind} ({api}); hack/rendered_modules.py must handle it")
        else:
            out.resources.append((file, doc))
    return out


def read_text(file, text: str) -> Render:
    return read_docs(file, yaml.safe_load_all(text))


def read(path: pathlib.Path) -> Render:
    """Every *.yaml file under a folder, or one file."""
    out = Render()
    for f in (sorted(path.rglob("*.yaml")) if path.is_dir() else [path]):
        read_docs(f, yaml.safe_load_all(f.read_text()), out)
    return out


def is_component(values: pathlib.Path) -> bool:
    """True if a scenario's values.yaml sets `component:` (ADR 0004). A missing file is a parent."""
    return values.is_file() and bool(_dict(yaml.safe_load(values.read_text())).get("component"))


def count_errors(render: Render, scenarios: pathlib.Path = None) -> list:
    """The count rule for each file read. A file's scenario is <scenarios>/<file stem>/values.yaml."""
    errors = []
    for f in render.files:
        n = sum(m.counted for m in render.modules if m.file == f)
        if scenarios is not None and is_component(scenarios / pathlib.Path(f).stem / "values.yaml"):
            if n:
                errors.append(f"{f}: {n} delivery object(s), but the scenario sets component: and must yield none")
        elif not n:
            errors.append(f"{f}: no delivery object labelled {PART_OF}: keelson with {MODULE_LABEL}; "
                          "a parent scenario must yield at least one")
    return errors
