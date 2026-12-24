#!/usr/bin/env python3
"""Read rendered chart output as module records, one reader for every gate (#380, ADR 0012).

A rendered document is one of three things:
  a delivery object  an object of a GitOps engine that the reader has a handler for
  a plain resource   anything outside the engine API groups (component mode output, ADR 0004)
  an error           any other kind whose API group ends in an ENGINE_GROUPS entry
An engine kind without a handler is never skipped: a gate that can't read a render must fail.
ArgoCD and Flux (#386) give the same record. The rules and the parity check build on it, so a
new field is added here and nowhere else. A `kind: List` is read as its items; items that are not a list are an error.

The record (Module), one per delivery object that deploys something:
  file       the rendered file it came from
  kind       the delivery kind: Application, or Flux's Kustomization or HelmRelease
  name       metadata.name
  module     the keelson.io/module label, or None
  instance   the keelson.io/instance label, or None
  engine     argocd or flux
  order      the sync wave as rendered (a string), or None; Flux has no wave, so always None there
  edges      names this object waits for (Flux `dependsOn`); ArgoCD orders by wave, so always empty there
  sources    one Source per source; `source` is the first, or None
  patches    every {patch, target} entry of every source, in render order
  namespace  the namespace it deploys into, or None
  keep       sorted kinds a keep patch stops the engine from pruning. Flux: `*` for a keep patch whose
             target names no single kind (no kind, or a pattern such as `.*`)
  ignore     (group, kind, name, fields) per ignore rule; fields are the paths as rendered
  errors     what the reader could not read in this object; read_docs copies them to Render.errors
  doc        the document itself, for a check that is about one engine only
A Source holds repo and revision, then path (a Git path, without a leading `./`) or chart, release
and values (a Helm chart; `version` is the revision). `raw` is the source as rendered (ArgoCD) or
the object's spec (Flux). `kustomize` holds the kustomize settings as rendered: `patches`, `images`.

Flux keeps repo and revision in a source object of its own, so a Flux Source also has:
  ref     (kind, namespace, name) of the `sourceRef` or `chartRef`, or None when the object has none
  origin  the FluxSource it names in the same file, or None when that source is not rendered
With an origin, repo is its URL and revision is its pin: `ref.tag`, or else `ref.digest`. A chart
URL `oci://<repo>/<chart>` is split, so repo and chart read as they do under ArgoCD. Render.origins
holds every GitRepository and OCIRepository, used or not: file, kind, name, namespace, url, ref, doc.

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
KIND_RE = re.compile(r"[A-Za-z][A-Za-z0-9]*")
FLUX_KEEP_RE = re.compile(
    r"""^\s*(kustomize\.toolkit\.fluxcd\.io/prune:\s*["']?disabled|helm\.sh/resource-policy:\s*["']?keep)\b""", re.M)


@dataclasses.dataclass
class FluxSource:
    """A Flux GitRepository or OCIRepository. `ref` is spec.ref as rendered."""
    file: str
    kind: str
    name: str
    namespace: str
    url: str
    ref: dict
    doc: dict

    @property
    def pin(self) -> str:
        return str(self.ref.get("tag") or self.ref.get("digest") or "").strip()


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
    kustomize: dict = dataclasses.field(default_factory=dict)
    ref: tuple = None
    origin: FluxSource = None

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
    errors: list = dataclasses.field(default_factory=list)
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
    origins: list = dataclasses.field(default_factory=list)  # every FluxSource
    errors: list = dataclasses.field(default_factory=list)


def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def _patches(where, value, errors) -> list:
    """A patches list as rendered. A value that is not a list of mappings is an error, never "no patches"."""
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(p, dict) for p in value):
        errors.append(f"{where} is not a list of {{patch, target}} entries; its patches were not checked")
        return []
    return value


def _kustomize(where, value, errors) -> dict:
    """The kustomize settings of a source or a post-renderer. A value that is not a mapping is an error, never "no patches"."""
    if value is not None and not isinstance(value, dict):
        errors.append(f"{where} is not a mapping; its patches were not checked")
    return _dict(value)


def argocd_application(file, doc) -> Module:
    meta, spec, errors = _dict(doc.get("metadata")), _dict(doc.get("spec")), []
    labels, sources = _dict(meta.get("labels")), []
    for s in spec.get("sources") or ([spec["source"]] if "source" in spec else []):
        s, helm = _dict(s), _dict(_dict(s).get("helm"))
        where = f"{file}: Application {meta.get('name', '<unnamed>')}: kustomize"
        kz = _kustomize(where, s.get("kustomize"), errors)
        patches = _patches(f"{where}.patches", kz.get("patches"), errors)
        sources.append(Source(
            repo=(s.get("repoURL") or "").rstrip("/"), revision=str(s.get("targetRevision", "")).strip(),
            path=s.get("path"), chart=s.get("chart"), release=helm.get("releaseName"),
            values=helm.get("valuesObject") or {}, patches=patches, raw=s, kustomize=kz))
    keep = {_dict(p.get("target")).get("kind") for s in sources for p in s.patches
            if KEEP_RE.search(str(p.get("patch", "")))}
    ignore = [(r.get("group", ""), r.get("kind"), r.get("name"), tuple(
               f for key in ("jsonPointers", "jqPathExpressions", "managedFieldsManagers") for f in r.get(key) or []))
              for r in spec.get("ignoreDifferences") or [] if isinstance(r, dict)]
    wave = _dict(meta.get("annotations")).get(WAVE)
    return Module(
        file=str(file), kind="Application", name=meta.get("name", "<unnamed>"), engine="argocd",
        module=labels.get(MODULE_LABEL), instance=labels.get(INSTANCE_LABEL),
        order=None if wave is None else str(wave), sources=sources,
        namespace=_dict(spec.get("destination")).get("namespace"),
        keep=sorted(k for k in keep if k), ignore=ignore, errors=errors, doc=doc)


def _flux_module(file, doc, source, ignore, errors) -> Module:
    meta, spec = _dict(doc.get("metadata")), _dict(doc.get("spec"))
    labels, ref = _dict(meta.get("labels")), _dict(spec.get("chartRef" if doc["kind"] == "HelmRelease" else "sourceRef"))
    if ref:
        source.ref = (ref.get("kind"), ref.get("namespace") or meta.get("namespace"), ref.get("name"))
    deps = spec.get("dependsOn")
    return Module(
        file=str(file), kind=doc["kind"], name=meta.get("name", "<unnamed>"), engine="flux",
        module=labels.get(MODULE_LABEL), instance=labels.get(INSTANCE_LABEL), sources=[source],
        edges=[_dict(d).get("name") for d in deps] if isinstance(deps, list) else [],
        namespace=spec.get("targetNamespace"), ignore=ignore, errors=errors, doc=doc,
        keep=sorted({kind if KIND_RE.fullmatch(kind) else "*" for p in source.patches
                     if FLUX_KEEP_RE.search(str(p.get("patch", "")))
                     for kind in [str(_dict(p.get("target")).get("kind") or "")]}))


def flux_kustomization(file, doc) -> Module:
    meta, spec, errors = _dict(doc.get("metadata")), _dict(doc.get("spec")), []
    patches = _patches(f"{file}: Kustomization {meta.get('name', '<unnamed>')}: spec.patches", spec.get("patches"), errors)
    path = spec.get("path")
    source = Source(repo="", revision="", path=path.removeprefix("./") if isinstance(path, str) else path,
                    patches=patches, raw=spec, kustomize={k: spec[k] for k in ("patches", "images") if k in spec})
    ignore = [(t.get("group", ""), t.get("kind"), t.get("name"), tuple(r.get("paths") or []))
              for r in spec.get("ignore") or [] if isinstance(r, dict) for t in [_dict(r.get("target"))]]
    return _flux_module(file, doc, source, ignore, errors)


def flux_helmrelease(file, doc) -> Module:
    meta, spec, errors = _dict(doc.get("metadata")), _dict(doc.get("spec")), []
    where = f"{file}: HelmRelease {meta.get('name', '<unnamed>')}: spec.postRenderers"
    renderers = spec.get("postRenderers")
    if renderers is not None and not (isinstance(renderers, list) and all(isinstance(r, dict) for r in renderers)):
        errors.append(f"{where} is not a list of post-renderers; its patches were not checked")
        renderers = []
    kzs = [_kustomize(f"{where}[{i}].kustomize", r.get("kustomize"), errors) for i, r in enumerate(renderers or [])]
    patches = [p for i, kz in enumerate(kzs) for p in _patches(f"{where}[{i}].kustomize.patches", kz.get("patches"), errors)]
    images = [kz["images"] for kz in kzs if "images" in kz]
    source = Source(repo="", revision="", release=spec.get("releaseName"), values=_dict(spec.get("values")),
                    patches=patches, raw=spec, kustomize={"patches": patches, **({"images": images} if images else {})})
    return _flux_module(file, doc, source, [], errors)


def flux_source(file, doc) -> FluxSource:
    meta, spec = _dict(doc.get("metadata")), _dict(doc.get("spec"))
    return FluxSource(file=str(file), kind=doc["kind"], name=meta.get("name", "<unnamed>"), namespace=meta.get("namespace"),
                      url=str(spec.get("url") or "").rstrip("/"), ref=_dict(spec.get("ref")), doc=doc)


def _resolve(modules, origins):
    """Give each Flux Source of one file the repo and pin of the source object it names."""
    found = {(o.kind, o.namespace, o.name): o for o in origins}
    for m in (m for m in modules if m.engine == "flux"):
        src = m.source
        src.origin = found.get(src.ref)
        if src.origin:
            src.repo, src.revision = src.origin.url, src.origin.pin
            if m.kind == "HelmRelease" and src.repo.startswith("oci://"):  # a chart: oci://<repo>/<chart>
                src.repo, _, src.chart = src.repo.removeprefix("oci://").rpartition("/")


# (API group, kind) -> handler. None: a known engine object that deploys nothing, so it has no record.
HANDLERS = {
    ("argoproj.io", "Application"): argocd_application,
    ("argoproj.io", "AppProject"): None,
    ("kustomize.toolkit.fluxcd.io", "Kustomization"): flux_kustomization,
    ("helm.toolkit.fluxcd.io", "HelmRelease"): flux_helmrelease,
    ("source.toolkit.fluxcd.io", "GitRepository"): flux_source,
    ("source.toolkit.fluxcd.io", "OCIRepository"): flux_source,
}


def _items(docs):
    """Every document, with a `kind: List` (or any <Kind>List) replaced by its items, at any depth."""
    for doc in docs:
        if isinstance(doc, dict) and str(doc.get("kind", "")).endswith("List") and isinstance(doc.get("items"), list):
            yield from _items(doc["items"])
        else:
            yield doc


def read_docs(file, docs, into: Render = None) -> Render:
    """Sort the documents of one rendered file into records, plain resources and errors."""
    out = into if into is not None else Render()
    out.files.append(str(file))
    first, first_origin = len(out.modules), len(out.origins)
    for doc in _items(docs):
        if not isinstance(doc, dict):
            continue
        api, kind = str(doc.get("apiVersion", "")), doc.get("kind")
        group = api.rpartition("/")[0]
        if (group, kind) in HANDLERS:
            got = HANDLERS[group, kind](file, doc) if HANDLERS[group, kind] else None
            if isinstance(got, Module):
                out.modules.append(got)
                out.errors += got.errors
            elif got:
                out.origins.append(got)
        elif group.endswith(ENGINE_GROUPS):
            out.errors.append(f"{file}: no reader for kind {kind} ({api}); hack/rendered_modules.py must handle it")
        elif kind == "List":  # _items replaces every List whose items are a list
            out.errors.append(f"{file}: a kind: List has items that are not a list; its objects were not checked")
        else:
            out.resources.append((file, doc))
    _resolve(out.modules[first:], out.origins[first_origin:])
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


def is_flux(values: pathlib.Path) -> bool:
    """True if a scenario's values.yaml sets `gitops.engine: flux` (ADR 0012)."""
    return values.is_file() and _dict(_dict(yaml.safe_load(values.read_text())).get("gitops")).get("engine") == "flux"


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
