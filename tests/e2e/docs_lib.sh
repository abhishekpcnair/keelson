# Temporary (#398): run the commands of docs/flux.md as text. Removed before the pull request.
doc_block() { python3 tests/e2e/docs_block.py "$@"; }
doc_run() { local c; c="$(doc_block "$1" sh "$2")" || return 1; echo "DOC [$1 #$2]"; sed 's/^/  $ /' <<<"$c"; bash -euo pipefail -c "$c"; }
doc_flux_cli() {
  command -v flux >/dev/null && return 0
  mkdir -p .cache/flux-bin
  curl -fsSL --retry 5 https://github.com/fluxcd/flux2/releases/download/v2.10.2/flux_2.10.2_linux_amd64.tar.gz -o .cache/flux-bin/f.tgz
  echo "bb8d4e122bbd22224ecbbd519e0ef65d74e2468410f4293ad56926d1db769544  .cache/flux-bin/f.tgz" | sha256sum -c -
  tar xzf .cache/flux-bin/f.tgz -C .cache/flux-bin flux
  export PATH="$PWD/.cache/flux-bin:$PATH"
}
