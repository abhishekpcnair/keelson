#!/usr/bin/env python3
"""Weekly check that every pinned image still resolves (#211, #269).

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

Rate limits (#269): every request is retried on HTTP 429 (hack/image_digests.py). If an
image's request still gets 429 after the retries, the manifest request or the token request,
the image is "not checked", not failed. A rate limit says nothing about whether the image
exists. After the first such image on a registry host, later images on that host are not
asked in this run: they are not checked too. This keeps the job inside its timeout and stops
adding pulls on a throttled IP. A 404, a 401, a persistent 5xx and a network error still
fail, as before. A 429 that a retry clears changes nothing.

Output: a Markdown report (--body), one row per failed image with its modules and the
error, and one row per image not checked. With --github-output it writes to $GITHUB_OUTPUT:
`broken=true|false`, `attention=true|false`, `inconclusive=true|false`, `not_checked=<N>`
and `throttled_hosts=<host ...>`. `attention` is true when an image fails or when an
unpublished image is published now; a not-checked image does not set it. The workflow opens
or updates one issue while `attention` is true. It closes the issue only when every image was
checked (`inconclusive=false`). Exit 0 whether or not an image failed; the issue is the
signal. Bad input exits 1.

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
RATE_LIMITED = 429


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


class Recorder:
    """Passes each request to `get` and notes whether a final status (after the retries in
    `get`) was HTTP 429. One per image, so it sees that image's manifest and token requests."""

    def __init__(self, get):
        self.get, self.rate_limited = get, False

    def __call__(self, url: str, headers: dict):
        status, h, body = self.get(url, headers)
        if status == RATE_LIMITED:
            self.rate_limited = True
        return status, h, body


def registry_host(image: str) -> str:
    """The registry API host of an image reference (Docker Hub names: registry-1.docker.io)."""
    name = image_digests.repository_of(image.partition("@")[0])
    return image_digests.parse_name(name)[0]


def check(image: str, get, table, notes: list):
    """The error of one image, or None when it resolves (or is excused as unpublished, #179)."""
    if image_digests.is_pinned(image):
        try:
            image_digests.check_pinned(image, get)
        except (image_digests.ResolveError, *image_digests.TRANSIENT_ERRORS) as e:
            return str(e)
        return None
    _, _, n, errors = list_images.resolve_digests([image], get, table)
    notes += n
    return "; ".join(errors) if errors else None


def failures(images: dict, get=image_digests.http_get, table=unpublished_images.UNPUBLISHED,
             throttled_hosts=None):
    """({image: error} for each image that does not resolve, {image: error} for each image not
    checked, [notes]). One image at a time, so each error belongs to one image. A digest
    reference is checked by its digest.

    An image is not checked (#269) when it ended with an error and one of its requests still
    answered HTTP 429 after the retries. Its registry host then goes into `throttled_hosts`,
    and later images on that host are not asked. Pass the same set to each call of one run."""
    throttled = set() if throttled_hosts is None else throttled_hosts
    failed, inconclusive, notes = {}, {}, []
    for image in sorted(images):
        host = registry_host(image)
        if host in throttled:
            inconclusive[image] = f"not asked: {host} rate limited an earlier request in this run"
            continue
        recorder = Recorder(get)
        error = check(image, recorder, table, notes)
        if error is None:
            continue
        if recorder.rate_limited:
            inconclusive[image] = error
            throttled.add(host)
        else:
            failed[image] = error
    return failed, inconclusive, notes


def table_rows(failed: dict, modules: dict):
    rows = ["| Image | Module | Error |", "|---|---|---|"]
    rows += [f"| `{i}` | {', '.join(modules[i])} | {failed[i].replace('|', '/')} |" for i in sorted(failed)]
    return rows


def not_checked_rows(rel_inc: dict, rel: dict, kind_inc: dict, kind: dict):
    rows = ["| Image | Set | Module | Error |", "|---|---|---|---|"]
    for name, inc, modules in (("release", rel_inc, rel), ("Kind-only", kind_inc, kind)):
        rows += [f"| `{i}` | {name} | {', '.join(modules[i])} | {inc[i].replace('|', '/')} |" for i in sorted(inc)]
    return rows


def section(failed: dict, inconclusive: dict, modules: dict):
    """A set's table of failed images, or a line that never says "All resolve." while an image
    of the set was not checked."""
    if failed:
        return table_rows(failed, modules)
    if inconclusive:
        return [f"No failure. {len(inconclusive)} not checked, see below."]
    return ["All resolve."]


def pinned_count(images) -> int:
    return sum(1 for i in images if image_digests.is_pinned(i))


def published_now(notes) -> bool:
    return any("is published now" in n for n in notes)


def report(rel: dict, rel_failed: dict, kind: dict, kind_failed: dict, notes,
           rel_inc=None, kind_inc=None) -> str:
    rel_inc, kind_inc = rel_inc or {}, kind_inc or {}
    not_checked = len(rel_inc) + len(kind_inc)
    # #269: the counts and the pinned total cover only the images that were checked.
    rel_asked, kind_asked = set(rel) - set(rel_inc), set(kind) - set(kind_inc)
    checked = " checked" if not_checked else ""
    intro = (f"The weekly image check asked each registry for every pinned image (#211). "
             f"{len(rel_failed)} of {len(rel_asked)}{checked} release image(s) and "
             f"{len(kind_failed)} of {len(kind_asked)}{checked} Kind-only image(s) do not resolve now. ")
    if not_checked:
        intro += (f"{not_checked} image(s) could not be checked (rate limited, #269); they are listed "
                  f"under \"Not checked\" and are not counted as failures. ")
    intro += (f"{pinned_count(rel_asked) + pinned_count(kind_asked)} of the checked images are pinned "
              f"by digest and were checked by digest.")
    out = [intro, ""]
    out += ["### Release images (`hack/release-values.yaml`)", ""]
    out += section(rel_failed, rel_inc, rel)
    out += ["", "### Kind-only overlay images (`platform: kind`, not in the release set)", ""]
    out += section(kind_failed, kind_inc, kind)
    if not_checked:
        out += ["", "### Not checked (HTTP 429 after retries)", "",
                "Not checked means the registry kept answering HTTP 429 (rate limit). It is not a failure. "
                "The next weekly run asks again.", ""]
        out += not_checked_rows(rel_inc, rel, kind_inc, kind)
    if notes:
        out += ["", "### Notes", ""] + [f"- {n}" for n in notes]
    out += ["", "A failed image breaks installs that pull it. Check whether upstream moved or removed it, "
            "then plan the fix through the factory (`/triage`, `/plan`). Every request was retried "
            "on 429, 5xx and network errors, so a single blip does not show here. A 429 that outlasts "
            "the retries is listed as not checked, not as failed.",
            "Each weekly run comments here while an image fails. It closes this issue only when every "
            "image was checked and all resolve."]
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
    throttled = set()   # shared, so a host throttled in the release pass is not asked in the Kind pass
    rel_failed, rel_inc, notes = failures(rel, get, throttled_hosts=throttled)
    kind_failed, kind_inc, kind_notes = failures(kind, get, throttled_hosts=throttled)
    broken = bool(rel_failed or kind_failed)
    attention = broken or published_now(notes + kind_notes)
    not_checked = len(rel_inc) + len(kind_inc)
    hosts = " ".join(sorted(throttled))
    a.body.write_text(report(rel, rel_failed, kind, kind_failed, notes + kind_notes, rel_inc, kind_inc))
    for i in sorted(rel_failed):
        print(f"FAIL release image {i} ({', '.join(rel[i])}): {rel_failed[i]}")
    for i in sorted(kind_failed):
        print(f"FAIL kind-only image {i} ({', '.join(kind[i])}): {kind_failed[i]}")
    for inc, modules in ((rel_inc, rel), (kind_inc, kind)):
        for i in sorted(inc):
            print(f"NOT CHECKED {i} ({', '.join(modules[i])}): {inc[i]}")
    for n in notes + kind_notes:
        print(f"NOTE {n}")
    limited = f" (rate limited: {hosts})" if hosts else ""
    print(f"image_watch: {len(rel)} release and {len(kind)} Kind-only image(s), "
          f"{len(rel_failed) + len(kind_failed)} not resolving, {not_checked} not checked{limited}, "
          f"broken={str(broken).lower()}")
    if a.github_output and os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as fh:
            fh.write(f"broken={str(broken).lower()}\nattention={str(attention).lower()}\n"
                     f"inconclusive={str(bool(not_checked)).lower()}\nnot_checked={not_checked}\n"
                     f"throttled_hosts={hosts}\n")
    return broken


if __name__ == "__main__":
    main()
