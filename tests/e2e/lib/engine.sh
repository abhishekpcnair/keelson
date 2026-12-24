#!/usr/bin/env bash
# The engine interface of the e2e harness (#383, ADR 0012). Source this file; lib.sh does.
# The harness reads delivery state (what is installed, is it ready, sync it) only through the
# engine_* functions of lib/engine_<name>.sh. tests/e2e/README.md ("Engine interface") lists them.
#   E2E_ENGINE   the GitOps engine under test (default argocd). It is not E2E_INSTALL: that one
#                says how the chart gets in (helm or root-app), this one says who applies it.
# Needs: log, fail, py from lib.sh.
E2E_ENGINE="${E2E_ENGINE:-argocd}"
case "$E2E_ENGINE" in
  argocd)
    # shellcheck source=tests/e2e/lib/engine_argocd.sh
    source "$(dirname "${BASH_SOURCE[0]}")/engine_argocd.sh" ;;
  flux)
    # shellcheck source=tests/e2e/lib/engine_flux.sh
    source "$(dirname "${BASH_SOURCE[0]}")/engine_flux.sh" ;;
  *) fail "unknown E2E_ENGINE '$E2E_ENGINE' (use argocd or flux)" ;;
esac
export E2E_ENGINE

# engine_ported <script>: false when the script still reads one engine's objects directly and that
# engine is not E2E_ENGINE. lib/argocd_only.txt lists those scripts. A wrapper counts with the file
# of the same name that it runs (profiles.sh with profiles.py).
engine_ported() {
  [[ "$E2E_ENGINE" != argocd ]] || return 0
  local stem="tests/e2e/${1#*tests/e2e/}"
  ! grep -qE "^${stem%.*}\.(sh|py)$" "$(dirname "${BASH_SOURCE[0]}")/argocd_only.txt"
}
