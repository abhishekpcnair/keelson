#!/usr/bin/env bash
# Offline test for hack/sbom.sh with a stub `syft`. Run: hack/test_sbom.sh
set -euo pipefail
cd "$(dirname "$0")/.."
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
mkdir "$tmp/bin"
cat > "$tmp/bin/syft" <<'STUB'
#!/usr/bin/env bash
# stub: syft registry:<image> --platform P -o cyclonedx-json=<file> -q ; fails for any image named *bad*
# Each scan has its own empty TMPDIR (#266); the stub leaves work files there, as syft would.
[ -z "$(ls -A "$TMPDIR")" ] || { echo "stub: TMPDIR not empty" >&2; exit 2; }
echo layer > "$TMPDIR/layer.tar"
# *silent*: like syft 1.57.0 with -q, which writes no stderr even on a failure (#266); here a SIGKILL.
case "$1" in *silent*) exit 137 ;; *bad*) for i in $(seq 1 25); do echo "err line $i" >&2; done; echo "no space left on device" >&2; exit 1 ;; esac
image=${1#registry:}
echo "$image" >> "$(dirname "$0")/scanned"
for a in "$@"; do case "$a" in cyclonedx-json=*) echo "{\"image\": \"$image\"}" > "${a#cyclonedx-json=}" ;; esac; done
STUB
chmod +x "$tmp/bin/syft"
export PATH="$tmp/bin:$PATH"
mkdir "$tmp/t"; export TMPDIR="$tmp/t"

d1=sha256:1111111111111111111111111111111111111111111111111111111111111111; d2=sha256:2222222222222222222222222222222222222222222222222222222222222222; pin=sha256:9999999999999999999999999999999999999999999999999999999999999999
cat > "$tmp/images.json" <<JSON
{"modules": {"a": ["ghcr.io/x/one:1", "ghcr.io/x/shared:2", "localhost:5000/x/pinned:3@$pin"],
             "b": ["ghcr.io/x/shared:2", "mysql:8.4"]},
 "digests": {"ghcr.io/x/one:1": "$d1", "ghcr.io/x/shared:2": "$d2", "mysql:8.4": "$d1"}}
JSON
hack/sbom.sh "$tmp/images.json" "$tmp/out" 2 > /dev/null 2> "$tmp/log" || { cat "$tmp/log"; exit 1; }
for f in a/ghcr.io_x_one_1 a/ghcr.io_x_shared_2 b/ghcr.io_x_shared_2 b/mysql_8.4 "a/localhost_5000_x_pinned_3_sha256_${pin#sha256:}"; do
  [ -s "$tmp/out/$f.cdx.json" ] || { echo "FAIL: missing $f.cdx.json"; exit 1; }
done
# Scanned by digest (repo@digest, the tag dropped); a pinned image as it is; each image once.
expected=$(printf '%s\n' "ghcr.io/x/one@$d1" "ghcr.io/x/shared@$d2" "localhost:5000/x/pinned:3@$pin" "mysql@$d1" | sort)
[ "$(sort "$tmp/bin/scanned")" = "$expected" ] || { echo "FAIL: scanned refs:"; cat "$tmp/bin/scanned"; exit 1; }

[ "$(wc -l < "$tmp/out/unique.txt" | tr -d ' ')" = 4 ] || { echo "FAIL: unique.txt should list 4 images"; exit 1; }

# #179: images under `unpublished` are not scanned; only `modules` is.
rm -f "$tmp/bin/scanned"
echo '{"modules": {"a": ["ghcr.io/x/ok:1"]}, "digests": {"ghcr.io/x/ok:1": "'"$d1"'"}, "unpublished": {"ghcr.io/x/gone:1": "a DaemonSet/x: not published"}}' > "$tmp/images.json"
hack/sbom.sh "$tmp/images.json" "$tmp/out6" 2 > /dev/null 2> "$tmp/log" || { cat "$tmp/log"; exit 1; }
[ "$(cat "$tmp/bin/scanned")" = "ghcr.io/x/ok@$d1" ] || { echo "FAIL: unpublished image scanned:"; cat "$tmp/bin/scanned"; exit 1; }

# #180: images under `unpinned` are not scanned either.
rm -f "$tmp/bin/scanned"
echo '{"modules": {"a": ["ghcr.io/x/ok:1"]}, "digests": {"ghcr.io/x/ok:1": "'"$d1"'"}, "unpinned": {"ghcr.io/x/art:latest": "a: ConfigMap/c art.image (#180)"}}' > "$tmp/images.json"
hack/sbom.sh "$tmp/images.json" "$tmp/out7" 2 > /dev/null 2> "$tmp/log" || { cat "$tmp/log"; exit 1; }
[ "$(cat "$tmp/bin/scanned")" = "ghcr.io/x/ok@$d1" ] || { echo "FAIL: unpinned image scanned:"; cat "$tmp/bin/scanned"; exit 1; }

echo '{"modules": {}, "digests": {}}' > "$tmp/empty.json"
if err=$(hack/sbom.sh "$tmp/empty.json" "$tmp/out3" 2>&1 >/dev/null); then echo "FAIL: an empty list should fail"; exit 1; fi
echo "$err" | grep -q 'lists no images' || { echo "FAIL: empty list error text"; exit 1; }

# A tag with no digest fails before any scan, and names the image.
rm -f "$tmp/bin/scanned"
echo '{"modules": {"a": ["ghcr.io/x/ok:1", "ghcr.io/x/nodigest:1"]}, "digests": {"ghcr.io/x/ok:1": "'"$d1"'"}}' > "$tmp/images.json"
if err=$(hack/sbom.sh "$tmp/images.json" "$tmp/out4" 2 2>&1 >/dev/null); then echo "FAIL: a tag without a digest should fail"; exit 1; fi
echo "$err" | grep -q 'no digest .*ghcr.io/x/nodigest:1' || { echo "FAIL: missing-digest error text: $err"; exit 1; }
[ ! -e "$tmp/bin/scanned" ] || { echo "FAIL: scanned before the digest check"; exit 1; }

# A damaged digest value fails before any scan, and names the image.
echo '{"modules": {"a": ["ghcr.io/x/ok:1", "ghcr.io/x/broken:1"]}, "digests": {"ghcr.io/x/ok:1": "'"$d1"'", "ghcr.io/x/broken:1": "sha256:xyz"}}' > "$tmp/images.json"
if err=$(hack/sbom.sh "$tmp/images.json" "$tmp/out5" 2 2>&1 >/dev/null); then echo "FAIL: a bad digest should fail"; exit 1; fi
echo "$err" | grep -q 'not sha256:<64 hex> for: ghcr.io/x/broken:1' || { echo "FAIL: bad-digest error text: $err"; exit 1; }
[ ! -e "$tmp/bin/scanned" ] || { echo "FAIL: scanned before the digest check"; exit 1; }

echo '{"modules": {"a": ["ghcr.io/x/ok:1", "ghcr.io/x/bad:1"]}, "digests": {"ghcr.io/x/ok:1": "'"$d1"'", "ghcr.io/x/bad:1": "'"$d2"'"}}' > "$tmp/images.json"
if err=$(hack/sbom.sh "$tmp/images.json" "$tmp/out2" 2 2>&1 >/dev/null); then echo "FAIL: a bad image should fail"; exit 1; fi
echo "$err" | grep -q "FAIL sbom: ghcr.io/x/bad:1 (ghcr.io/x/bad@$d2)" || { echo "FAIL: error does not name the image"; exit 1; }
# #266: the last 20 lines of syft's stderr follow, each naming the image; then the disk.
echo "$err" | grep -A1 "^FAIL sbom: ghcr.io/x/bad:1" | grep -qx "  ghcr.io/x/bad:1: syft exited 1" || { echo "FAIL: exit code line: $err"; exit 1; }
echo "$err" | grep -A2 "^FAIL sbom: ghcr.io/x/bad:1" | grep -qx "  ghcr.io/x/bad:1: err line 7" || { echo "FAIL: stderr tail: $err"; exit 1; }
[ "$(echo "$err" | grep -c '^  ghcr.io/x/bad:1: err line')" = 19 ] || { echo "FAIL: stderr tail is not 20 lines: $err"; exit 1; }
echo "$err" | grep -q 'ghcr.io/x/bad:1: no space left on device' || { echo "FAIL: last stderr line missing"; exit 1; }
echo "$err" | grep -q "^  ghcr.io/x/bad:1: sbom: disk of $TMPDIR" || { echo "FAIL: no df on failure: $err"; exit 1; }
# An empty stderr says so, with the exit code (137: killed, maybe out of memory).
echo '{"modules": {"a": ["ghcr.io/x/silent:1"]}, "digests": {"ghcr.io/x/silent:1": "'"$d2"'"}}' > "$tmp/images.json"
if err=$(hack/sbom.sh "$tmp/images.json" "$tmp/out7" 2 2>&1 >/dev/null); then echo "FAIL: a silent failure should fail"; exit 1; fi
echo "$err" | grep -qx "  ghcr.io/x/silent:1: syft exited 137" || { echo "FAIL: exit code 137: $err"; exit 1; }
echo "$err" | grep -qx "  ghcr.io/x/silent:1: (syft wrote no stderr)" || { echo "FAIL: empty stderr note: $err"; exit 1; }
# The df table goes to stderr (the job log), not stdout (the step summary).
out=$(hack/sbom.sh <(echo '{"modules": {"a": ["ghcr.io/x/ok:1"]}, "digests": {"ghcr.io/x/ok:1": "'"$d1"'"}}') "$tmp/out8" 2 2>/dev/null)
! echo "$out" | grep -q 'disk of' || { echo "FAIL: df on stdout: $out"; exit 1; }
# No per-scan work directory is left, after a pass or a failure.
[ -z "$(ls -A "$TMPDIR")" ] || { echo "FAIL: work files left in TMPDIR:"; ls -A "$TMPDIR"; exit 1; }
echo "test_sbom: ok"
