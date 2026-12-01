#!/usr/bin/env bash
# Offline test for hack/lib/prepull.sh (#228) with stub docker, podman and kind.
# Run: hack/test_kind_up_prepull.sh
set -euo pipefail
cd "$(dirname "$0")/.."
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
mkdir "$tmp/bin"
# stub docker/podman: records each call. Only `exec <node> crictl inspecti|pull <image>` is
# expected. "inspecti" finds an image whose name contains "cached", or a "<node> <image>" line in
# $tmp/present. "pull" fails the first $FAIL_PULLS times per node for an image whose name
# contains "flaky" (counted in $tmp/count.<node>), always fails for "broken" and hangs for "hang".
for p in docker podman; do
  cat > "$tmp/bin/$p" <<STUB
#!/usr/bin/env bash
# A pull must run as \`exec <node> timeout <secs> crictl pull <image>\`; it is recorded without the
# timeout words, and the seconds go to \$tmp/timeouts.
if [ "\$1 \$3 \$5 \$6" = "exec timeout crictl pull" ]; then
  echo "\$4" >> "$tmp/timeouts"; secs="\$4"; set -- "\$1" "\$2" "\$5" "\$6" "\$7"
fi
echo "$p \$*" >> "$tmp/calls"
[ "\$1 \$3" = "exec crictl" ] || { echo "unexpected call: $p \$*" >&2; exit 2; }
node="\$2" verb="\$4" image="\$5"
[ "\$verb" != pull ] || [ -n "\${secs:-}" ] || { echo "pull without an in-node timeout: $p \$*" >&2; exit 2; }
if [ "\$verb" = inspecti ]; then
  case "\$image" in *cached*) exit 0 ;; esac
  grep -qx "\$node \$image" "$tmp/present" 2>/dev/null && exit 0
  echo "no such image" >&2; exit 1
fi
if [ "\$verb" = pull ]; then
  case "\$image" in
    *broken*) echo "failed to pull: 429 Too Many Requests" >&2; exit 1 ;;
    *hang*) /bin/sleep "\$secs"; exit 124 ;;
    *flaky*) c="$tmp/count.\$node"; n=\$(cat "\$c" 2>/dev/null || echo 0); n=\$((n+1)); echo \$n > "\$c"
             if [ "\$n" -le "\${FAIL_PULLS:-0}" ]; then echo "429" >&2; exit 1; fi ;;
  esac
  exit 0
fi
exit 2
STUB
  chmod +x "$tmp/bin/$p"
done
# stub kind: `kind get nodes --name <cluster>` prints $KIND_NODES (default: three nodes).
cat > "$tmp/bin/kind" <<STUB
#!/usr/bin/env bash
echo "kind \$*" >> "$tmp/calls"
if [ "\$1 \$2 \$3" = "get nodes --name" ]; then
  printf '%s\n' \${KIND_NODES-\$4-control-plane \$4-worker \$4-worker2}
  exit 0
fi
exit 2
STUB
cat > "$tmp/bin/sleep" <<STUB
#!/usr/bin/env bash
echo "sleep \$*" >> "$tmp/calls"
STUB
chmod +x "$tmp/bin/kind" "$tmp/bin/sleep"
export PATH="$tmp/bin:$PATH"
unset GITHUB_STEP_SUMMARY IMAGE_CACHE_DIR   # the CI job running this test has its own
log() { printf '==> %s\n' "$*"; }
die() { printf 'error: %s\n' "$*" >&2; exit 1; }
# shellcheck source=hack/lib/prepull.sh
source hack/lib/prepull.sh
fail() { echo "FAIL: $*"; exit 1; }
nodes="test-control-plane test-worker test-worker2"

# A manifest shaped like the ArgoCD install: repeated images, a list item, quotes, a comment,
# an initContainer, and an "image:" that is not a field (inside a string).
m="$tmp/install.yaml"
cat > "$m" <<'YAML'
spec:
  template:
    spec:
      containers:
      - image: quay.io/argoproj/argocd:v3.6.2
        imagePullPolicy: Always
      - name: redis
        image: "public.ecr.aws/docker/library/redis:8.10.1-alpine"
        imagePullPolicy: Always
      initContainers:
      - command: [cp, /usr/local/bin/argocd]
        image: 'quay.io/argoproj/argocd:v3.6.2'   # same image, quoted
        imagePullPolicy: IfNotPresent
      - name: dex
        image: ghcr.io/dexidp/dex:v2.46.0@sha256:0123456789abcdef
    description: "the image: field is not parsed from strings"
YAML

# The image list: distinct, sorted, unquoted, comments dropped, digests kept.
want=$'ghcr.io/dexidp/dex:v2.46.0@sha256:0123456789abcdef\npublic.ecr.aws/docker/library/redis:8.10.1-alpine\nquay.io/argoproj/argocd:v3.6.2'
got="$(manifest_images "$m")"
[ "$got" = "$want" ] || fail "manifest_images: got
$got"

# Every image is pulled once on every node of the named cluster, by its upstream name, with no
# retries, no host pull and no kind load.
rm -f "$tmp/calls"
prepull_images "$m" test >/dev/null
grep -qx 'kind get nodes --name test' "$tmp/calls" || fail "nodes not listed for cluster test: $(cat "$tmp/calls")"
[ "$(grep -c '^docker exec [^ ]* crictl pull ' "$tmp/calls")" = 9 ] || fail "want 3 images x 3 nodes = 9 pulls: $(cat "$tmp/calls")"
for n in $nodes; do
  while IFS= read -r i; do
    grep -qx "docker exec $n crictl inspecti $i" "$tmp/calls" || fail "$i not checked on $n"
    grep -qx "docker exec $n crictl pull $i" "$tmp/calls" || fail "$i not pulled on $n"
  done <<<"$want"
done
! grep -q '^docker pull\|^docker save\|^kind load' "$tmp/calls" || fail "no host pull or kind load expected: $(cat "$tmp/calls")"
! grep -q '^sleep' "$tmp/calls" || fail "no sleep expected when every pull works"

# A flaky pull is retried with doubling waits, on each node.
f="$tmp/flaky.yaml"; printf '        image: example.org/flaky:v1\n' > "$f"
rm -f "$tmp/calls" "$tmp"/count.*
out=$(FAIL_PULLS=3 KIND_NODES=test-worker prepull_images "$f" test 2>&1)
[ "$(grep -c '^docker exec test-worker crictl pull example.org/flaky:v1$' "$tmp/calls")" = 4 ] || fail "want 4 pulls: $(cat "$tmp/calls")"
[ "$(grep '^sleep' "$tmp/calls" | tr '\n' ' ')" = "sleep 8 sleep 16 sleep 32 " ] || fail "backoff wrong: $(grep '^sleep' "$tmp/calls")"
echo "$out" | grep -q 'pull of example.org/flaky:v1 on test-worker failed or timed out (try 1 of 5); retrying in 8s' || fail "retry not logged: $out"
rm -f "$tmp/calls" "$tmp"/count.*
FAIL_PULLS=1 prepull_images "$f" test >/dev/null 2>&1 || fail "flaky pull on three nodes should succeed"
for n in $nodes; do
  [ "$(grep -c "^docker exec $n crictl pull example.org/flaky:v1\$" "$tmp/calls")" = 2 ] || fail "want 2 pulls on $n: $(cat "$tmp/calls")"
done

# A pull that always fails: 5 tries (8+16+32+64 = 120s of waits), then stop at the first node.
# prepull_images returns non-zero and names the image and node; kind-up.sh prints the error.
b="$tmp/broken.yaml"; printf '  - image: example.org/broken:v1\n' > "$b"
rm -f "$tmp/calls"
rc=0; prepull_images "$b" test >/dev/null 2>&1 || rc=$?
(( rc != 0 )) || fail "a pull that never works should return non-zero"
[ "$PREPULL_FAILED_IMAGE" = example.org/broken:v1 ] || fail "PREPULL_FAILED_IMAGE: $PREPULL_FAILED_IMAGE"
[ "$PREPULL_FAILED_NODE" = test-control-plane ] || fail "PREPULL_FAILED_NODE: $PREPULL_FAILED_NODE"
[ "$(grep -c '^docker exec test-control-plane crictl pull example.org/broken:v1$' "$tmp/calls")" = 5 ] || fail "want 5 tries"
! grep -q '^docker exec test-worker' "$tmp/calls" || fail "should stop after the first node fails"
[ "$(grep '^sleep' "$tmp/calls" | tr '\n' ' ')" = "sleep 8 sleep 16 sleep 32 sleep 64 " ] || fail "backoff wrong for 5 tries"
# KSN[-]002 keeps the code out of this file for make error-codes (E4: codes only in user-facing scripts).
grep -q 'die "\$(ksn KSN[-]002 "could not pull \$PREPULL_FAILED_IMAGE after \$PREPULL_TRIES tries' hack/kind-up.sh \
  || fail "kind-up.sh should stop with its error code and a clear message when prepull_images fails"

# A hung pull is stopped by the timeout inside the node and counts as a failed try.
h="$tmp/hang.yaml"; printf '  - image: example.org/hang:v1\n' > "$h"
rm -f "$tmp/calls" "$tmp/timeouts"
start=$SECONDS
rc=0; PREPULL_TRIES=2 PREPULL_PULL_TIMEOUT=1 prepull_images "$h" test >/dev/null 2>&1 || rc=$?
(( rc != 0 )) || fail "a hung pull should fail"
(( SECONDS - start < 20 )) || fail "a hung pull was not stopped by the timeout"
[ "$(grep -c '^docker exec test-control-plane crictl pull example.org/hang:v1$' "$tmp/calls")" = 2 ] || fail "want 2 timed-out tries: $(cat "$tmp/calls")"
[ "$(sort -u "$tmp/timeouts")" = 1 ] || fail "the timeout should run in the node with PREPULL_PULL_TIMEOUT: $(cat "$tmp/timeouts")"

# Pulls are sequential and in a fixed order: each image on every node, then the next image.
rm -f "$tmp/calls"
prepull_images "$m" test >/dev/null
got_order="$(grep ' crictl pull ' "$tmp/calls" | awk '{print $6" "$3}' | tr '\n' ';')"
want_order=""
while IFS= read -r i; do for n in $nodes; do want_order+="$i $n;"; done; done <<<"$want"
[ "$got_order" = "$want_order" ] || fail "pull order: $got_order"

# PREPULL_TRIES must be a whole number of 1 or more.
rc=0; err=$( (PREPULL_TRIES=0; source hack/lib/prepull.sh) 2>&1) || rc=$?
(( rc != 0 )) && grep -q 'PREPULL_TRIES must be' <<<"$err" || fail "PREPULL_TRIES=0 should be refused: $err"

# An image already on a node (a rerun) is not pulled again there; other nodes still pull it.
c="$tmp/cached.yaml"; printf '  - image: example.org/cached:v1\n' > "$c"
rm -f "$tmp/calls"
out=$(prepull_images "$c" test)
! grep -q 'crictl pull' "$tmp/calls" || fail "an image on every node must not be pulled again: $(cat "$tmp/calls")"
[ "$(echo "$out" | grep -c 'already on test-')" = 3 ] || fail "skip not logged per node: $out"
p="$tmp/partial.yaml"; printf '  - image: example.org/partial:v1\n' > "$p"
echo "test-worker example.org/partial:v1" > "$tmp/present"
rm -f "$tmp/calls"
prepull_images "$p" test >/dev/null
! grep -q '^docker exec test-worker crictl pull' "$tmp/calls" || fail "test-worker has the image; no pull there"
grep -qx 'docker exec test-control-plane crictl pull example.org/partial:v1' "$tmp/calls" \
  && grep -qx 'docker exec test-worker2 crictl pull example.org/partial:v1' "$tmp/calls" \
  || fail "nodes without the image must pull it: $(cat "$tmp/calls")"

# A manifest with no images, or a cluster with no nodes, stops with a clear message.
printf 'kind: ConfigMap\n' > "$tmp/empty.yaml"
rc=0; err=$( (prepull_images "$tmp/empty.yaml" test) 2>&1 >/dev/null) || rc=$?
(( rc != 0 )) && echo "$err" | grep -q 'no image: fields found' || fail "empty manifest: $err"
rc=0; err=$( (KIND_NODES="" prepull_images "$f" test) 2>&1 >/dev/null) || rc=$?
(( rc != 0 )) && echo "$err" | grep -q 'has no nodes' || fail "no nodes: $err"

# Podman runs the same exec into the node; nothing goes through docker or an archive.
rm -f "$tmp/calls"
PREPULL_PROVIDER=podman prepull_images "$f" test >/dev/null
[ "$(grep -c '^podman exec [^ ]* crictl pull example.org/flaky:v1$' "$tmp/calls")" = 3 ] || fail "podman should pull on 3 nodes: $(cat "$tmp/calls")"
! grep -q '^docker\|^podman save\|^kind load' "$tmp/calls" || fail "podman run should only exec into the nodes: $(cat "$tmp/calls")"

# prefer_local_images: Always becomes IfNotPresent; nothing else changes.
cp "$m" "$tmp/before.yaml"
prefer_local_images "$m"
! grep -q 'imagePullPolicy: Always' "$m" || fail "Always left in the manifest"
[ "$(grep -c '^        imagePullPolicy: IfNotPresent$' "$m")" = 3 ] || fail "indentation or count wrong: $(cat "$m")"
[ "$(diff "$tmp/before.yaml" "$m" | grep -c '^[<>]')" = 4 ] || fail "only the two Always lines should change"
# Advisor condition 2 (#228): the image list is identical before and after the rewrite.
[ "$(manifest_images "$tmp/before.yaml")" = "$(manifest_images "$m")" ] || fail "prefer_local_images changed the image list"

# A form the sed cannot rewrite stops kind-up instead of leaving Always in place.
printf '        imagePullPolicy: "Always"\n' > "$tmp/quoted.yaml"
rc=0; err=$( (prefer_local_images "$tmp/quoted.yaml") 2>&1) || rc=$?
(( rc != 0 )) && echo "$err" | grep -q 'still sets imagePullPolicy: Always' || fail "quoted Always not caught: $err"

echo "test_kind_up_prepull: ok"
