#!/usr/bin/env bash
# Offline test for hack/sbom.sh with a stub `syft`. Run: hack/test_sbom.sh
set -euo pipefail
cd "$(dirname "$0")/.."
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
mkdir "$tmp/bin"
cat > "$tmp/bin/syft" <<'STUB'
#!/usr/bin/env bash
# stub: syft registry:<image> --platform P -o cyclonedx-json=<file>
# Fails for any image named *bad*; fails the first scan of any image named *flaky* (#221).
# Kills the shell that runs the scan for any image named *killed*, after one second.
# Writes a file into $TMPDIR and records the directory. Before that, it notes any earlier
# scan's directory that still exists in $here/leaked (run with parallel 1 to test cleanup).
here=$(dirname "$0"); image=${1#registry:}
for a in "$@"; do [ "$a" = -q ] && { echo "stub: -q hides syft's error" >&2; exit 3; }; done
if [ -f "$here/tmpdirs" ]; then
  while read -r d; do [ ! -e "$d" ] || echo "$d" >> "$here/leaked"; done < "$here/tmpdirs"
fi
echo "$TMPDIR" >> "$here/tmpdirs"; echo layer > "$TMPDIR/layer"
case "$1" in
  *killed*) sleep 1; kill -KILL "$PPID"; exit 1 ;;  # after the other scan has failed
  *bad*) echo "stub: no space left on device" >&2; exit 1 ;;
  *flaky*) [ -e "$here/flaky-seen" ] || { touch "$here/flaky-seen"; echo "stub: flaky first try" >&2; exit 1; } ;;
esac
echo "$image" >> "$here/scanned"
for a in "$@"; do case "$a" in cyclonedx-json=*) echo "{\"image\": \"$image\"}" > "${a#cyclonedx-json=}" ;; esac; done
STUB
chmod +x "$tmp/bin/syft"
export PATH="$tmp/bin:$PATH"

d1=sha256:1111111111111111111111111111111111111111111111111111111111111111; d2=sha256:2222222222222222222222222222222222222222222222222222222222222222; pin=sha256:9999999999999999999999999999999999999999999999999999999999999999
cat > "$tmp/images.json" <<JSON
{"modules": {"a": ["ghcr.io/x/one:1", "ghcr.io/x/shared:2", "localhost:5000/x/pinned:3@$pin"],
             "b": ["ghcr.io/x/shared:2", "mysql:8.4"]},
 "digests": {"ghcr.io/x/one:1": "$d1", "ghcr.io/x/shared:2": "$d2", "mysql:8.4": "$d1"}}
JSON
hack/sbom.sh "$tmp/images.json" "$tmp/out" 2 > /dev/null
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
hack/sbom.sh "$tmp/images.json" "$tmp/out6" 2 > /dev/null
[ "$(cat "$tmp/bin/scanned")" = "ghcr.io/x/ok@$d1" ] || { echo "FAIL: unpublished image scanned:"; cat "$tmp/bin/scanned"; exit 1; }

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
# #221: the FAIL line carries syft's error; a failed image is retried once, then the run fails.
echo "$err" | grep -q "FAIL sbom: ghcr.io/x/bad:1 .*stub: no space left on device" || { echo "FAIL: syft's error not in the FAIL line: $err"; exit 1; }
[ "$(echo "$err" | grep -c 'FAIL sbom: ghcr.io/x/bad:1')" = 2 ] || { echo "FAIL: a bad image should be tried twice: $err"; exit 1; }
echo "$err" | grep -q 'failed after a retry: ghcr.io/x/bad:1' || { echo "FAIL: final error text: $err"; exit 1; }

# #221: an image that fails in the parallel pass and passes alone gives a green run.
# Parallel 1, so each scan's temp directory must be gone before the next scan starts.
rm -f "$tmp/bin/scanned" "$tmp/bin/tmpdirs" "$tmp/bin/leaked"; mkdir "$tmp/scratch"
echo '{"modules": {"a": ["ghcr.io/x/ok:1", "ghcr.io/x/flaky:1"], "b": ["ghcr.io/x/flaky:1"]}, "digests": {"ghcr.io/x/ok:1": "'"$d1"'", "ghcr.io/x/flaky:1": "'"$d2"'"}}' > "$tmp/images.json"
err=$(TMPDIR="$tmp/scratch" hack/sbom.sh "$tmp/images.json" "$tmp/out7" 1 2>&1 >/dev/null) || { echo "FAIL: a retry that passes should pass: $err"; exit 1; }
echo "$err" | grep -q "FAIL sbom: ghcr.io/x/flaky:1 (.*): exit 1, [^ ]* free in TMPDIR: .*stub: flaky first try" || { echo "FAIL: first-try error text: $err"; exit 1; }
echo "$err" | grep -q 'retrying 1 image(s) one at a time' || { echo "FAIL: retry not logged: $err"; exit 1; }
for f in a/ghcr.io_x_ok_1 a/ghcr.io_x_flaky_1 b/ghcr.io_x_flaky_1; do
  [ -s "$tmp/out7/$f.cdx.json" ] || { echo "FAIL: missing $f.cdx.json after a retry"; exit 1; }
done
[ "$(wc -l < "$tmp/out7/unique.txt" | tr -d ' ')" = 2 ] || { echo "FAIL: unique.txt should list 2 images"; exit 1; }
# Three scans, each in its own directory under TMPDIR, and all of them deleted.
[ "$(sort -u "$tmp/bin/tmpdirs" | wc -l | tr -d ' ')" = 3 ] || { echo "FAIL: each scan needs its own TMPDIR:"; cat "$tmp/bin/tmpdirs"; exit 1; }
while read -r d; do
  case "$d" in "$tmp/scratch/"*) ;; *) echo "FAIL: scan TMPDIR $d is not under TMPDIR"; exit 1 ;; esac
done < "$tmp/bin/tmpdirs"
[ ! -e "$tmp/bin/leaked" ] || { echo "FAIL: a scan's temp output was still there at the next scan:"; cat "$tmp/bin/leaked"; exit 1; }

# A scan killed by a signal is not in the retry list: the run fails at once, with the exit code.
rm -f "$tmp/bin/scanned" "$tmp/bin/flaky-seen"
echo '{"modules": {"a": ["ghcr.io/x/killed:1", "ghcr.io/x/flaky:1"]}, "digests": {"ghcr.io/x/killed:1": "'"$d1"'", "ghcr.io/x/flaky:1": "'"$d2"'"}}' > "$tmp/images.json"
if err=$(hack/sbom.sh "$tmp/images.json" "$tmp/out8" 2 2>&1 >/dev/null); then echo "FAIL: a killed scan should fail"; exit 1; fi
echo "$err" | grep -q 'the parallel pass failed (exit 125)' || { echo "FAIL: killed-scan error text: $err"; exit 1; }
if echo "$err" | grep -q 'cannot stat'; then echo "FAIL: a killed scan reached the copy loop: $err"; exit 1; fi
echo "test_sbom: ok"
