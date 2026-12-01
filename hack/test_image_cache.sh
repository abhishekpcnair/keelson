#!/usr/bin/env bash
# Offline test for hack/lib/image_cache.sh and hack/image_cache_key.sh (#250), with stub docker
# (exec into a node: uname, crictl, ctr, cat, rm) and stub kind. Also checks the cache steps of
# .github/workflows/e2e.yaml. Run: hack/test_image_cache.sh
set -euo pipefail
cd "$(dirname "$0")/.."
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
mkdir "$tmp/bin" "$tmp/state"
D1="sha256:$(printf '1%.0s' {1..64})"
D2="sha256:$(printf '2%.0s' {1..64})"
# The "registry": image -> digest it serves now. A pull fails for an image named "broken".
printf '%s\n' "example.org/multi:v1 $D1" "example.org/other:v2 $D2" > "$tmp/registry"

# Stub docker. Each node has a store, $tmp/state/store.<node>, of "<image> <digest>" lines, and a
# file system, $tmp/state/fs.<node>.<path>. An export archive is a text file:
# "ARCHIVE <image> <digest> <platform>". An import adds that image with that digest; an archive
# that says "CORRUPT" fails the import. EXPORT_FAIL=1 fails every export. Like Kind
# (discard_unpacked_layers = true), a `crictl pull` leaves no layer blobs, so an export fails until
# `ctr content fetch` has fetched them ($tmp/state/blobs.<node>); FETCH_FAIL=1 fails that fetch.
# CRI_BLIND=1 makes `crictl inspecti` fail. NODE_SNAPSHOTTER sets the CRI snapshotter in `containerd config dump`
# (containerd 2 format); an import must name that snapshotter.
cat > "$tmp/bin/docker" <<STUB
#!/usr/bin/env bash
echo "docker \$*" >> "$tmp/calls"
st="$tmp/state"
[ "\$1" = exec ] || { echo "unexpected call: docker \$*" >&2; exit 2; }
shift
stdin=0; if [ "\$1" = -i ]; then stdin=1; shift; fi
node="\$1"; shift
store="\$st/store.\$node"; touch "\$store"
has() { awk -v r="\$1" '\$1 == r {f=1} END {exit !f}' "\$store"; }
case "\$*" in
  "uname -m") echo "\${NODE_ARCH:-x86_64}" ;;
  "crictl inspecti "*) [ "\${CRI_BLIND:-0}" = 1 ] && exit 1; has "\$3" ;;
  "containerd config dump")
    echo "version = 3"
    echo "[plugins.'io.containerd.cri.v1.runtime'.containerd.runtimes.runc]"
    echo "  snapshotter = ''"
    echo "[plugins.'io.containerd.cri.v1.images']"
    echo "  snapshotter = '\${NODE_SNAPSHOTTER:-overlayfs}'" ;;
  "timeout "*" crictl pull "*)
    image="\$5"
    case "\$image" in *broken*) echo "429" >&2; exit 1 ;; esac
    d=\$(awk -v r="\$image" '\$1 == r {print \$2}' "$tmp/registry")
    grep -v "^\$image " "\$store" > "\$store.n" || true; mv "\$store.n" "\$store"
    echo "\$image \$d" >> "\$store" ;;
  "timeout "*" ctr -n k8s.io content fetch --platform "*)
    [ "\${FETCH_FAIL:-0}" = 1 ] && { echo "429 Too Many Requests" >&2; exit 1; }
    has "\${10}" || { echo "no image \${10}" >&2; exit 1; }
    echo "\${10}" >> "\$st/blobs.\$node" ;;
  "ctr -n k8s.io images ls")
    echo "REF TYPE DIGEST SIZE PLATFORMS LABELS"
    while read -r i d; do echo "\$i application/vnd.oci.image.index.v1+json \$d 10.0 MiB linux/amd64,linux/arm64 io.cri-containerd.image=managed"; done < "\$store" ;;
  "ctr -n k8s.io images export --platform "*)
    [ "\${EXPORT_FAIL:-0}" = 1 ] && { echo "export failed" >&2; exit 1; }
    plat="\$7" out="\$8" image="\$9"
    grep -qx "\$image" "\$st/blobs.\$node" 2>/dev/null || { echo "ctr: content digest sha256:abc: not found" >&2; exit 1; }
    d=\$(awk -v r="\$image" '\$1 == r {print \$2}' "\$store")
    echo "ARCHIVE \$image \$d \$plat" > "\$st/fs.\$node.\$(echo "\$out" | tr / _)" ;;
  "cat "*) cat "\$st/fs.\$node.\$(echo "\$2" | tr / _)" ;;
  "rm -f "*) rm -f "\$st/fs.\$node.\$(echo "\$3" | tr / _)" ;;
  "ctr -n k8s.io images import --platform "*" --snapshotter "*" -")
    [ "\$stdin" = 1 ] || { echo "import without -i" >&2; exit 2; }
    [ "\$9" = "\${NODE_SNAPSHOTTER:-overlayfs}" ] || { echo "wrong snapshotter \$9" >&2; exit 1; }
    read -r kind image d plat || true
    [ "\$kind" = ARCHIVE ] || { echo "ctr: import failed: unexpected EOF" >&2; exit 1; }
    [ "\$plat" = "\$7" ] || { echo "platform mismatch" >&2; exit 1; }
    grep -v "^\$image " "\$store" > "\$store.n" || true; mv "\$store.n" "\$store"
    echo "\$image \$d" >> "\$store" ;;
  "ctr -n k8s.io images rm "*)
    grep -v "^\$6 " "\$store" > "\$store.n" || true; mv "\$store.n" "\$store" ;;
  *) echo "unexpected call: docker exec \$node \$*" >&2; exit 2 ;;
esac
STUB
cat > "$tmp/bin/kind" <<STUB
#!/usr/bin/env bash
[ "\$1 \$2 \$3" = "get nodes --name" ] || exit 2
printf '%s\n' \${KIND_NODES-\$4-control-plane \$4-worker \$4-worker2}
STUB
printf '#!/usr/bin/env bash\necho "sleep $*" >> "%s/calls"\n' "$tmp" > "$tmp/bin/sleep"
chmod +x "$tmp/bin/"*
export PATH="$tmp/bin:$PATH"
unset GITHUB_STEP_SUMMARY IMAGE_CACHE_DIR   # the CI job running this test has its own
log() { printf '==> %s\n' "$*"; }
die() { printf 'error: %s\n' "$*" >&2; exit 1; }
# shellcheck source=hack/lib/prepull.sh
source hack/lib/prepull.sh
fail() { echo "FAIL: $*"; exit 1; }
nodes="test-control-plane test-worker test-worker2"
fresh() { rm -f "$tmp/calls" "$tmp/state/"*; }   # a new cluster; the cache dir is kept
pulls() { grep -c ' crictl pull ' "$tmp/calls" || true; }
imports() { grep -c ' images import ' "$tmp/calls" || true; }
exports() { grep -c ' images export ' "$tmp/calls" || true; }

m="$tmp/install.yaml"
printf '  - image: example.org/multi:v1\n  - image: example.org/other:v2\n' > "$m"
cache="$tmp/cache"
export IMAGE_CACHE_DIR="$cache"
summary="$tmp/summary.md"

# 1. Miss: the first node pulls each image and exports it for its own platform only; the other
# nodes import that archive (proving export and import in the same run) and pull nothing.
fresh
out=$(GITHUB_STEP_SUMMARY="$summary" prepull_images "$m" test)
[ "$(pulls)" = 2 ] || fail "miss: want 1 pull per image, on the first node: $(cat "$tmp/calls")"
grep -q '^docker exec test-control-plane timeout [0-9]* crictl pull example.org/multi:v1$' "$tmp/calls" || fail "miss: first node should pull"
[ "$(exports)" = 2 ] || fail "miss: want 2 exports: $(cat "$tmp/calls")"
grep -q '^docker exec test-control-plane timeout [0-9]* ctr -n k8s.io content fetch --platform linux/amd64 example.org/multi:v1$' "$tmp/calls" \
  || fail "the layer blobs must be fetched again before the export: $(cat "$tmp/calls")"
[ "$(grep -c ' content fetch ' "$tmp/calls")" = 2 ] || fail "miss: one fetch per image, on the exporting node only: $(cat "$tmp/calls")"
grep -q '^docker exec test-control-plane ctr -n k8s.io images export --platform linux/amd64 /tmp/keelson-image-cache.tar example.org/multi:v1$' "$tmp/calls" \
  || fail "export must name the node platform: $(cat "$tmp/calls")"
! grep -q 'all-platforms' "$tmp/calls" || fail "never --all-platforms"
[ "$(imports)" = 4 ] || fail "miss: want 2 images x 2 other nodes = 4 imports: $(cat "$tmp/calls")"
grep -q '^docker exec -i test-worker ctr -n k8s.io images import --platform linux/amd64 --snapshotter overlayfs -$' "$tmp/calls" \
  || fail "import must name the node platform and snapshotter: $(cat "$tmp/calls")"
[ "$(grep -c ' containerd config dump$' "$tmp/calls")" = 2 ] || fail "the snapshotter is read once per importing node: $(cat "$tmp/calls")"
for n in $nodes; do grep -qx "example.org/multi:v1 $D1" "$tmp/state/store.$n" || fail "multi not on $n"; done
[ "$(ls "$cache"/*.tar | wc -l)" = 2 ] && [ "$(ls "$cache"/*.digest | wc -l)" = 2 ] || fail "want 2 entries: $(ls "$cache")"
grep -qx "example.org/multi:v1 linux/amd64 $D1" "$cache"/*.digest || fail "digest file: $(cat "$cache"/*.digest)"
[ -f "$cache/complete" ] || fail "complete not written"
! ls "$cache"/*.part >/dev/null 2>&1 || fail "partial file left"
[ ! -e "$tmp/state/fs.test-control-plane._tmp_keelson-image-cache.tar" ] || fail "archive left in the node"
echo "$out" | grep -q 'image cache: on; 4 restored from the cache, 2 pulled, 2 exported' || fail "summary line: $out"
grep -q '^- ArgoCD images, image cache: on; 4 restored' "$summary" || fail "step summary: $(cat "$summary")"

# 2. Hit, digest matches: every node imports, nothing is pulled or exported again.
fresh
out=$(prepull_images "$m" test)
[ "$(pulls)" = 0 ] && [ "$(exports)" = 0 ] && [ "$(imports)" = 6 ] || fail "hit: $(cat "$tmp/calls")"
echo "$out" | grep -q 'image cache: on; 6 restored from the cache, 0 pulled, 0 exported' || fail "hit summary: $out"
[ -f "$cache/complete" ] || fail "complete lost on a hit"
cp -r "$cache" "$tmp/good"

# 3. Hit, digest mismatch: the entry says D1, the archive holds an image with D2 (a changed
# archive). The node deletes the imported image and pulls; the bad entry is replaced by a new export.
fresh
multi_entry=$(grep -l '^example.org/multi:v1 ' "$cache"/*.digest); multi_entry=${multi_entry%.digest}
echo "ARCHIVE example.org/multi:v1 $D2 linux/amd64" > "$multi_entry.tar"
out=$(prepull_images "$m" test)
grep -q "example.org/multi:v1 on test-control-plane has digest '$D2' after the import, expected $D1; deleting it and pulling" <<<"$out" || fail "mismatch not logged: $out"
grep -qx 'docker exec test-control-plane ctr -n k8s.io images rm example.org/multi:v1' "$tmp/calls" || fail "mismatch: image not deleted"
grep -q '^docker exec test-control-plane timeout [0-9]* crictl pull example.org/multi:v1$' "$tmp/calls" || fail "mismatch: no pull"
grep -qx "example.org/multi:v1 $D1" "$tmp/state/store.test-control-plane" || fail "mismatch: node should end with the registry's image"
grep -qx "ARCHIVE example.org/multi:v1 $D1 linux/amd64" "$multi_entry.tar" || fail "mismatch: entry not re-exported"
[ "$(pulls)" = 1 ] || fail "mismatch: only the first node pulls; the others import the new export: $(cat "$tmp/calls")"

# 4. Failed import (a truncated archive): pull, then a new export.
fresh
echo CORRUPT > "$multi_entry.tar"
out=$(prepull_images "$m" test)
grep -q 'import of example.org/multi:v1 into test-control-plane failed; removing the entry and pulling' <<<"$out" || fail "failed import not logged: $out"
grep -q '^docker exec test-control-plane timeout [0-9]* crictl pull example.org/multi:v1$' "$tmp/calls" || fail "failed import: no pull"
grep -qx "ARCHIVE example.org/multi:v1 $D1 linux/amd64" "$multi_entry.tar" || fail "failed import: entry not re-exported"
for n in $nodes; do grep -qx "example.org/multi:v1 $D1" "$tmp/state/store.$n" || fail "multi not on $n after a failed import"; done

# 5. An entry for another image or platform, or a bad digest line, is not used.
fresh; rm -rf "$cache"; cp -r "$tmp/good" "$cache"
echo "example.org/multi:v1 linux/amd64 not-a-digest" > "$multi_entry.digest"
out=$(KIND_NODES=test-worker prepull_images "$m" test)
grep -q 'the entry for example.org/multi:v1 (linux/amd64) is not valid' <<<"$out" || fail "bad digest line: $out"
grep -q 'crictl pull example.org/multi:v1$' "$tmp/calls" || fail "bad digest line: no pull"

# 6. A failed export never fails kind-up and leaves no partial entry; complete is not written.
fresh; rm -rf "$cache"
out=$(EXPORT_FAIL=1 prepull_images "$m" test) || fail "a failed export must not fail prepull_images"
grep -q 'warning: export of example.org/multi:v1 from test-control-plane failed; not caching it (export: export failed)' <<<"$out" || fail "export failure not logged with its error: $out"
[ -z "$(ls -A "$cache" 2>/dev/null)" ] || fail "failed export left files: $(ls -A "$cache")"
[ "$(pulls)" = 6 ] || fail "failed export: every node pulls: $(cat "$tmp/calls")"

# 6b. A failed content fetch (a 429): same, with the error in the log.
fresh; rm -rf "$cache"
out=$(FETCH_FAIL=1 prepull_images "$m" test) || fail "a failed fetch must not fail prepull_images"
grep -q 'export of example.org/multi:v1 from test-control-plane failed; not caching it (content fetch: 429 Too Many Requests)' <<<"$out" || fail "fetch failure: $out"
[ -z "$(ls -A "$cache" 2>/dev/null)" ] && [ "$(exports)" = 0 ] || fail "failed fetch: no export, no entry"

# 7. A pull that never works still fails as before (the cache is not a way around it).
fresh; rm -rf "$cache"
printf '  - image: example.org/broken:v1\n' > "$tmp/broken.yaml"
rc=0; PREPULL_TRIES=2 prepull_images "$tmp/broken.yaml" test >/dev/null 2>&1 || rc=$?
(( rc != 0 )) && [ "$PREPULL_FAILED_IMAGE" = example.org/broken:v1 ] || fail "broken pull should fail"

# 8. arm64 nodes: entries and imports use linux/arm64; an amd64 entry is not used on arm64.
fresh; rm -rf "$cache"; cp -r "$tmp/good" "$cache"
NODE_ARCH=aarch64 prepull_images "$m" test >/dev/null
grep -q 'images export --platform linux/arm64 ' "$tmp/calls" || fail "arm64 export: $(cat "$tmp/calls")"
[ "$(pulls)" = 2 ] || fail "arm64: the amd64 entries must not be used: $(cat "$tmp/calls")"
grep -q ' linux/arm64 ' "$cache"/*.digest || fail "no arm64 entry"
# Another arch: no cache, plain pulls, no export.
fresh; rm -rf "$cache"
NODE_ARCH=riscv64 prepull_images "$m" test >/dev/null
[ "$(pulls)" = 6 ] && [ "$(exports)" = 0 ] || fail "unknown arch: $(cat "$tmp/calls")"

# 9. Off (IMAGE_CACHE_DIR empty): no ctr, no uname; the summary says cold.
fresh
out=$(IMAGE_CACHE_DIR="" GITHUB_STEP_SUMMARY="$tmp/cold.md" prepull_images "$m" test)
! grep -q ' ctr \| uname ' "$tmp/calls" || fail "cache off must not touch ctr: $(cat "$tmp/calls")"
echo "$out" | grep -q 'image cache: off (cold run); 6 pulled from the upstream registries' || fail "cold summary: $out"
grep -q 'image cache: off (cold run)' "$tmp/cold.md" || fail "cold step summary"

# 10. A digest-pinned reference: the entry must carry that digest.
img="example.org/multi:v1@$D1"
printf '  - image: %s\n' "$img" > "$tmp/pinned.yaml"
echo "$img $D1" >> "$tmp/registry"
fresh; rm -rf "$cache"
prepull_images "$tmp/pinned.yaml" test >/dev/null
e=$(grep -l "^$img " "$cache"/*.digest); e=${e%.digest}
echo "$img linux/amd64 $D2" > "$e.digest"
fresh
out=$(KIND_NODES=test-worker prepull_images "$tmp/pinned.yaml" test)
grep -q 'is not valid' <<<"$out" || fail "a pinned digest must match the entry: $out"

# 11. Another snapshotter (for example on rootless Podman): the import names it.
fresh; rm -rf "$cache"; cp -r "$tmp/good" "$cache"
out=$(NODE_SNAPSHOTTER=fuse-overlayfs prepull_images "$m" test)
grep -q ' images import --platform linux/amd64 --snapshotter fuse-overlayfs -$' "$tmp/calls" || fail "snapshotter: $(cat "$tmp/calls")"
echo "$out" | grep -q '6 restored from the cache, 0 pulled' || fail "snapshotter summary: $out"
# The parser: containerd 1.x (config version 2) and 2.x (version 3) formats; default overlayfs.
v2=$'version = 2\n[plugins."io.containerd.grpc.v1.cri".containerd.runtimes.runc]\n  snapshotter = ""\n[plugins."io.containerd.grpc.v1.cri".containerd]\n  snapshotter = "native"'
[ "$(_image_cache_parse_snapshotter <<<"$v2")" = native ] || fail "parse v2 config"
[ "$(_image_cache_parse_snapshotter <<<"version = 3")" = overlayfs ] || fail "parse default"

# 12. The CRI does not see an imported image: pull, keep the entry, skip the cache for the rest of the run.
fresh; rm -rf "$cache"; cp -r "$tmp/good" "$cache"
out=$(CRI_BLIND=1 prepull_images "$m" test)
grep -q 'the CRI on test-control-plane does not see the imported example.org/multi:v1; pulling, and not using the cache for the rest of this run' <<<"$out" \
  || fail "CRI blind not logged: $out"
[ "$(imports)" = 1 ] && [ "$(pulls)" = 6 ] || fail "CRI blind: one import, then pulls: $(cat "$tmp/calls")"
[ "$(ls "$cache"/*.tar | wc -l)" = 2 ] || fail "CRI blind: entries must be kept"
# The flag lasts one run only.
fresh
out=$(prepull_images "$m" test)
echo "$out" | grep -q '6 restored from the cache, 0 pulled' || fail "the broken flag must reset: $out"

# 13. A relative IMAGE_CACHE_DIR is refused.
rc=0; err=$(IMAGE_CACHE_DIR=rel/cache prepull_images "$m" test 2>&1) || rc=$?
(( rc != 0 )) && grep -q 'IMAGE_CACHE_DIR must be an absolute path' <<<"$err" || fail "relative dir: $err"

# The cache key: month, platform, manifest sha256 and image references; refused on a wrong manifest.
unset IMAGE_CACHE_DIR
sha="$(sed -n 's/^ARGOCD_INSTALL_SHA256="\([0-9a-f]*\)".*/\1/p' hack/kind-up.sh)"
rc=0; err=$(hack/image_cache_key.sh "$m" 2>&1) || rc=$?
(( rc != 0 )) && grep -q 'sha256 is' <<<"$err" || fail "key: a manifest that does not match the pin must be refused: $err"
cp "$m" "$tmp/fake-pin.yaml"
fake_root="$tmp/root"; mkdir -p "$fake_root/hack/lib"
cp hack/image_cache_key.sh "$fake_root/hack/"; cp hack/lib/prepull.sh hack/lib/image_cache.sh "$fake_root/hack/lib/"
msha="$(sha256sum "$m" | cut -d' ' -f1)"
printf 'ARGOCD_VERSION="v9.9.9"\nARGOCD_INSTALL_SHA256="%s"\n' "$msha" > "$fake_root/hack/kind-up.sh"
export IMAGE_CACHE_MONTH=2026-12
k1=$(IMAGE_CACHE_HOST_ARCH=x86_64 "$fake_root/hack/image_cache_key.sh" "$m")
k2=$(IMAGE_CACHE_HOST_ARCH=aarch64 "$fake_root/hack/image_cache_key.sh" "$m")
[[ "$k1" =~ ^kind-up-argocd-images-v1-2026-12-linux-amd64-${msha}-[0-9a-f]{64}$ ]] || fail "key format: $k1"
k4=$(IMAGE_CACHE_MONTH=2027-01 IMAGE_CACHE_HOST_ARCH=x86_64 "$fake_root/hack/image_cache_key.sh" "$m")
[[ "$k4" == kind-up-argocd-images-v1-2027-01-linux-amd64-* && "${k4#*-2027-01-}" == "${k1#*-2026-12-}" ]] || fail "a new month must give a new key: $k4"
k5=$(unset IMAGE_CACHE_MONTH; IMAGE_CACHE_HOST_ARCH=x86_64 "$fake_root/hack/image_cache_key.sh" "$m")
[[ "$k5" == "kind-up-argocd-images-v1-$(date -u +%Y-%m)-linux-amd64-"* ]] || fail "default month: $k5"
rc=0; IMAGE_CACHE_MONTH=12-2026 "$fake_root/hack/image_cache_key.sh" "$m" >/dev/null 2>&1 || rc=$?
(( rc != 0 )) || fail "key: a bad month must fail"
[[ "$k2" == kind-up-argocd-images-v1-2026-12-linux-arm64-* && "${k1##*-}" == "${k2##*-}" ]] || fail "arm64 key: $k2"
printf '  - image: example.org/multi:v1\n  - image: example.org/other:v3\n' > "$tmp/m2.yaml"
msha2="$(sha256sum "$tmp/m2.yaml" | cut -d' ' -f1)"
sed -i "s/$msha/$msha2/" "$fake_root/hack/kind-up.sh"
k3=$(IMAGE_CACHE_HOST_ARCH=x86_64 "$fake_root/hack/image_cache_key.sh" "$tmp/m2.yaml")
[ "${k1##*-}" != "${k3##*-}" ] || fail "another image list must give another key"
rc=0; IMAGE_CACHE_HOST_ARCH=riscv64 "$fake_root/hack/image_cache_key.sh" "$m" >/dev/null 2>&1 || rc=$?
(( rc != 0 )) || fail "key: an arch without a cache must fail"
[[ -n "$sha" ]] || fail "kind-up.sh has no ARGOCD_INSTALL_SHA256"

# The workflow: the kind job restores on every run and saves only on a push to main; the release
# job (do-not-tag proof) is cold; actions/cache is pinned by commit SHA.
python3 - .github/workflows/e2e.yaml <<'PY' || fail "workflow cache steps"
import re, sys, yaml
wf = yaml.safe_load(open(sys.argv[1]))
jobs = wf["jobs"]
def steps(job): return jobs[job]["steps"]
def uses(job, action): return [s for s in steps(job) if s.get("uses", "").startswith(action + "@")]
restore, save = uses("kind", "actions/cache/restore"), uses("kind", "actions/cache/save")
assert len(restore) == 1 and len(save) == 1, "one restore and one save step in the kind job"
for s in restore + save:
    assert re.fullmatch(r"actions/cache/(restore|save)@[0-9a-f]{40}", s["uses"]), s["uses"]
    assert s.get("continue-on-error") is True, "a cache problem must not fail the job"
    assert s["with"]["path"] == ".cache/e2e/image-cache"
    assert "restore-keys" not in s["with"], "exact key only"
assert "event_name == 'push'" not in str(restore[0].get("if", "")), "restore runs on every event"
cond = save[0]["if"]
for part in ("github.event_name == 'push'", "github.ref == 'refs/heads/main'",
             "cache-hit != 'true'", "hashFiles('.cache/e2e/image-cache/complete')"):
    assert part in cond, "save condition lacks " + part
names = [s.get("name") or s.get("run") for s in steps("kind")]
assert names.index("Save the ArgoCD image cache") == names.index("make kind-up") + 1, "save right after kind-up"
kindup = [s for s in steps("kind") if s.get("run") == "make kind-up"][0]
assert kindup["env"]["IMAGE_CACHE_DIR"].endswith("/.cache/e2e/image-cache")
rel = jobs["release"]
assert not any("actions/cache" in s.get("uses", "") for s in rel["steps"]), "release job must be cold"
relup = [s for s in rel["steps"] if s.get("run") == "make kind-up"][0]
assert relup["env"]["IMAGE_CACHE_DIR"] == "", "release job sets IMAGE_CACHE_DIR to empty"
src = open(sys.argv[1]).read()
for line in src.splitlines():
    if "actions/cache/" in line and "uses:" in line:
        assert re.search(r"@[0-9a-f]{40} # v\d+\.\d+\.\d+$", line), line
PY

echo "test_image_cache: ok"
