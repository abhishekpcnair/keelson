#!/usr/bin/env bash
# Offline test for hack/sbom.sh with a stub `syft`. Run: hack/test_sbom.sh
set -euo pipefail
cd "$(dirname "$0")/.."
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
mkdir "$tmp/bin"
cat > "$tmp/bin/syft" <<'STUB'
#!/usr/bin/env bash
# stub: syft registry:<image> --platform P -o cyclonedx-json=<file> -q ; fails for any image named *bad*
case "$1" in *bad*) exit 1 ;; esac
image=${1#registry:}
echo "$image" >> "$(dirname "$0")/scanned"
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

# #180: images under `unpinned` are not scanned either.
rm -f "$tmp/bin/scanned"
echo '{"modules": {"a": ["ghcr.io/x/ok:1"]}, "digests": {"ghcr.io/x/ok:1": "'"$d1"'"}, "unpinned": {"ghcr.io/x/art:latest": "a: ConfigMap/c art.image (#180)"}}' > "$tmp/images.json"
hack/sbom.sh "$tmp/images.json" "$tmp/out7" 2 > /dev/null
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
echo "test_sbom: ok"
