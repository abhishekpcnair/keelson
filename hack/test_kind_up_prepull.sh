#!/usr/bin/env bash
# Offline test for hack/lib/prepull.sh (#228) with stub docker, podman and kind.
# Run: hack/test_kind_up_prepull.sh
set -euo pipefail
cd "$(dirname "$0")/.."
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
mkdir "$tmp/bin"
# stub docker/podman: records each call; "pull" fails the first $FAIL_PULLS times for an image whose
# name contains "flaky" (counted in $tmp/count) and always fails for "broken".
for p in docker podman; do
  cat > "$tmp/bin/$p" <<STUB
#!/usr/bin/env bash
echo "$p \$*" >> "$tmp/calls"
if [ "\$1" = pull ]; then
  case "\$2" in
    *broken*) echo "Error response from daemon: toomanyrequests: 429" >&2; exit 1 ;;
    *flaky*) n=\$(cat "$tmp/count" 2>/dev/null || echo 0); n=\$((n+1)); echo \$n > "$tmp/count"
             if [ "\$n" -le "\${FAIL_PULLS:-0}" ]; then echo "429" >&2; exit 1; fi ;;
  esac
fi
exit 0
STUB
  chmod +x "$tmp/bin/$p"
done
cat > "$tmp/bin/kind" <<STUB
#!/usr/bin/env bash
echo "kind \$*" >> "$tmp/calls"
STUB
cat > "$tmp/bin/sleep" <<STUB
#!/usr/bin/env bash
echo "sleep \$*" >> "$tmp/calls"
STUB
chmod +x "$tmp/bin/kind" "$tmp/bin/sleep"
export PATH="$tmp/bin:$PATH"
log() { printf '==> %s\n' "$*"; }
die() { printf 'error: %s\n' "$*" >&2; exit 1; }
# shellcheck source=hack/lib/prepull.sh
source hack/lib/prepull.sh
fail() { echo "FAIL: $*"; exit 1; }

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

# Every image is pulled once and loaded into the named cluster, with no retries.
rm -f "$tmp/calls"
prepull_images "$m" test >/dev/null
[ "$(grep -c '^docker pull ' "$tmp/calls")" = 3 ] || fail "want 3 pulls: $(cat "$tmp/calls")"
grep -qx 'docker pull public.ecr.aws/docker/library/redis:8.10.1-alpine' "$tmp/calls" || fail "redis not pulled by its upstream name"
grep -qx 'kind load docker-image --name test public.ecr.aws/docker/library/redis:8.10.1-alpine' "$tmp/calls" || fail "redis not loaded"
[ "$(grep -c '^kind load docker-image --name test ' "$tmp/calls")" = 3 ] || fail "want 3 loads"
! grep -q '^sleep' "$tmp/calls" || fail "no sleep expected when every pull works"

# A flaky pull is retried with doubling waits, then loaded.
f="$tmp/flaky.yaml"; printf '        image: example.org/flaky:v1\n' > "$f"
rm -f "$tmp/calls" "$tmp/count"
out=$(FAIL_PULLS=3 prepull_images "$f" test 2>&1)
[ "$(grep -c '^docker pull example.org/flaky:v1' "$tmp/calls")" = 4 ] || fail "want 4 pulls: $(cat "$tmp/calls")"
[ "$(grep '^sleep' "$tmp/calls" | tr '\n' ' ')" = "sleep 8 sleep 16 sleep 32 " ] || fail "backoff wrong: $(grep '^sleep' "$tmp/calls")"
grep -qx 'kind load docker-image --name test example.org/flaky:v1' "$tmp/calls" || fail "flaky image not loaded after retries"
echo "$out" | grep -q 'failed (try 1 of 5); retrying in 8s' || fail "retry not logged: $out"

# A pull that always fails: 5 tries (8+16+32+64 = 120s of waits), no load, kind-up stops.
b="$tmp/broken.yaml"; printf '  - image: example.org/broken:v1\n' > "$b"
rm -f "$tmp/calls"
rc=0; err=$( (prepull_images "$b" test) 2>&1 >/dev/null) || rc=$?
(( rc != 0 )) || fail "a pull that never works should stop kind-up"
[ "$(grep -c '^docker pull example.org/broken:v1' "$tmp/calls")" = 5 ] || fail "want 5 tries"
[ "$(grep '^sleep' "$tmp/calls" | tr '\n' ' ')" = "sleep 8 sleep 16 sleep 32 sleep 64 " ] || fail "backoff wrong for 5 tries"
! grep -q '^kind load' "$tmp/calls" || fail "a failed image must not be loaded"
echo "$err" | grep -q 'error: could not pull example.org/broken:v1 after 5 tries' || fail "no clear message: $err"
! echo "$err" | grep -q KSN- || fail "no KSN code without hack/lib/ksn.sh"

# With the error codes of #212 sourced, the message carries KSN-002.
rc=0; err=$( (ksn() { local c="$1"; shift; printf '%s: %s' "$c" "$*"; }; prepull_images "$b" test) 2>&1 >/dev/null) || rc=$?
(( rc != 0 )) || fail "ksn: should still stop"
echo "$err" | grep -q 'error: KSN-002: could not pull example.org/broken:v1' || fail "ksn: no KSN-002: $err"

# A manifest with no images stops with a clear message.
printf 'kind: ConfigMap\n' > "$tmp/empty.yaml"
rc=0; err=$( (prepull_images "$tmp/empty.yaml" test) 2>&1 >/dev/null) || rc=$?
(( rc != 0 )) && echo "$err" | grep -q 'no image: fields found' || fail "empty manifest: $err"

# Podman goes through an image archive.
rm -f "$tmp/calls"
PREPULL_PROVIDER=podman prepull_images "$f" test >/dev/null
grep -q '^podman save -o ' "$tmp/calls" && grep -q '^kind load image-archive --name test ' "$tmp/calls" \
  || fail "podman should use save and image-archive: $(cat "$tmp/calls")"
! grep -q '^docker' "$tmp/calls" || fail "podman run should not call docker"

# prefer_local_images: Always becomes IfNotPresent; nothing else changes.
cp "$m" "$tmp/before.yaml"
prefer_local_images "$m"
! grep -q 'imagePullPolicy: Always' "$m" || fail "Always left in the manifest"
[ "$(grep -c '^        imagePullPolicy: IfNotPresent$' "$m")" = 3 ] || fail "indentation or count wrong: $(cat "$m")"
[ "$(diff "$tmp/before.yaml" "$m" | grep -c '^[<>]')" = 4 ] || fail "only the two Always lines should change"

echo "test_kind_up_prepull: ok"
