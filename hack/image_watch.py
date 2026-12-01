#!/usr/bin/env python3
"""Weekly check that every pinned image still resolves (#211).

Registries do remove images. deployKF users broke when Bitnami removed its kubectl image
(deployKF #256, #237). This script finds such a removal before a user does.

Input: two images.json files from hack/list_images.py, both rendered from
hack/release-values.yaml (every module, #141):
  --release  the release set (`platform: generic`), the images the release scans;
  --kind     the same values plus hack/watch-kind-values.yaml (`platform: kind`).
Images in --kind but not in --release are the Kind-only overlay images. They are not in
the release set, so they are reported in their own section.

A tag reference is asked for its linux/amd64 digest with list_images.resolve_digests, the
same code (and retries, hack/image_digests.py) the release uses. So the #179 rule holds
here too: an image in hack/unpublished_images.py may answer 401 or 404 and is not a
failure. A reference pinned by digest is asked whether the registry still serves that
digest (image_digests.check_pinned), with the same auth and retries.

The check is stateless: it reports what does not resolve now. The input is rendered from
the checked-out branch, not from the last release tag, so a failing image may never have
resolved (a new image on main, or a Kind-only image).

Output: a Markdown report (--body), one row per failed image with its modules and the
error. With --github-output it writes `broken=true|false` and `attention=true|false` to
$GITHUB_OUTPUT. `attention` is true when an image fails or when an unpublished image is
published now. The workflow opens or updates one issue while `attention` is true and closes
it when it is false. Exit 0 whether or not an image failed; the issue is the signal. Bad
input exits 1.

Usage:
  hack/image_watch.py --release watch/release/images.json --kind watch/kind/images.json \\
      [--body image-watch.md] [--github-output]
"""
import argparse
import json
import os
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import image_digests  # noqa: E402
import list_images  # noqa: E402
import unpublished_images  # noqa: E402

TITLE = "upstream-watch: pinned images do not resolve"


def modules_by_image(doc: dict) -> dict:
    """{image: [modules]} from an images.json document, unpublished images included."""
    found = {}
    for module, images in (doc.get("modules") or {}).items():
        for image in images:
            found.setdefault(image, set()).add(module)
    for image in doc.get("unpublished") or {}:
        module = unpublished_images.UNPUBLISHED.get(image, {}).get("module", "?")
        found.setdefault(image, set()).add(module)
    return {i: sorted(m) for i, m in found.items()}


def split(release: dict, kind: dict):
    """({image: modules} of the release set, {image: modules} of the Kind-only images)."""
    rel = modules_by_image(release)
    only_kind = {i: m for i, m in modules_by_image(kind).items() if i not in rel}
    return rel, only_kind


def failures(images: dict, get=image_digests.http_get, table=unpublished_images.UNPUBLISHED):
    """({image: error} for each image that does not resolve, [notes]). One image at a time,
    so each error belongs to one image. A digest reference is checked by its digest."""
    failed, notes = {}, []
    for image in sorted(images):
        if image_digests.is_pinned(image):
            try:
                image_digests.check_pinned(image, get)
            except (image_digests.ResolveError, *image_digests.TRANSIENT_ERRORS) as e:
                failed[image] = str(e)
            continue
        _, _, n, errors = list_images.resolve_digests([image], get, table)
        notes += n
        if errors:
            failed[image] = "; ".join(errors)
    return failed, notes


def table_rows(failed: dict, modules: dict):
    rows = ["| Image | Module | Error |", "|---|---|---|"]
    rows += [f"| `{i}` | {', '.join(modules[i])} | {failed[i].replace('|', '/')} |" for i in sorted(failed)]
    return rows


def pinned_count(images) -> int:
    return sum(1 for i in images if image_digests.is_pinned(i))


def published_now(notes) -> bool:
    return any("is published now" in n for n in notes)


def report(rel: dict, rel_failed: dict, kind: dict, kind_failed: dict, notes) -> str:
    out = [f"The weekly image check asked each registry for every pinned image (#211). "
           f"{len(rel_failed)} of {len(rel)} release image(s) and "
           f"{len(kind_failed)} of {len(kind)} Kind-only image(s) do not resolve now. "
           f"{pinned_count(rel) + pinned_count(kind)} of them are pinned by digest and were "
           f"checked by digest.", ""]
    out += ["### Release images (`hack/release-values.yaml`)", ""]
    out += table_rows(rel_failed, rel) if rel_failed else ["All resolve."]
    out += ["", "### Kind-only overlay images (`platform: kind`, not in the release set)", ""]
    out += table_rows(kind_failed, kind) if kind_failed else ["All resolve."]
    if notes:
        out += ["", "### Notes", ""] + [f"- {n}" for n in notes]
    out += ["", "A failed image breaks installs that pull it. Check whether upstream moved or removed it, "
            "then plan the fix through the factory (`/triage`, `/plan`). Every request was retried "
            "on 429, 5xx and network errors, so a single blip does not show here.",
            "Each weekly run comments here while an image fails, and closes this issue when all resolve."]
    return "\n".join(out) + "\n"


def main(argv=None, get=image_digests.http_get):
    ap = argparse.ArgumentParser()
    ap.add_argument("--release", type=pathlib.Path, required=True)
    ap.add_argument("--kind", type=pathlib.Path, required=True)
    ap.add_argument("--body", type=pathlib.Path, default=pathlib.Path("image-watch.md"))
    ap.add_argument("--github-output", action="store_true")
    a = ap.parse_args(argv)
    try:
        rel, kind = split(json.loads(a.release.read_text()), json.loads(a.kind.read_text()))
    except (OSError, ValueError, AttributeError, TypeError) as e:
        sys.exit(f"image_watch: bad input: {e}")
    rel_failed, notes = failures(rel, get)
    kind_failed, kind_notes = failures(kind, get)
    broken = bool(rel_failed or kind_failed)
    attention = broken or published_now(notes + kind_notes)
    a.body.write_text(report(rel, rel_failed, kind, kind_failed, notes + kind_notes))
    for i in sorted(rel_failed):
        print(f"FAIL release image {i} ({', '.join(rel[i])}): {rel_failed[i]}")
    for i in sorted(kind_failed):
        print(f"FAIL kind-only image {i} ({', '.join(kind[i])}): {kind_failed[i]}")
    for n in notes + kind_notes:
        print(f"NOTE {n}")
    print(f"image_watch: {len(rel)} release and {len(kind)} Kind-only image(s), "
          f"{len(rel_failed) + len(kind_failed)} not resolving, broken={str(broken).lower()}")
    if a.github_output and os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as fh:
            fh.write(f"broken={str(broken).lower()}\nattention={str(attention).lower()}\n")
    return broken


if __name__ == "__main__":
    main()
