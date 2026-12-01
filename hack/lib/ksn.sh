#!/usr/bin/env bash
# Error codes (#212). Sourced by user-facing scripts; not run on its own.
#
# ksn <code> <message...>
#   Prints "KSN-NNN: <message> (docs: docs/troubleshooting/codes.md#ksn-nnn)" to stdout, without a
#   trailing newline, so callers can pass it to their own error function:
#     die "$(ksn KSN-001 "inotify limits are too low")"
#   The docs path is relative to the repository root, so it matches the checkout that printed it.
#
# Every code used here must have a section in docs/troubleshooting/codes.md, and every section must
# be used. `make error-codes` (part of `make verify`) checks both. Use codes only on user-facing
# paths (see USER_FACING in hack/check_error_codes.py), not in smoke tests.

ksn() {
  local code="$1"; shift
  local anchor
  anchor="$(printf '%s' "$code" | tr '[:upper:]' '[:lower:]')"   # no ${code,,}: macOS ships bash 3.2
  printf '%s: %s (docs: docs/troubleshooting/codes.md#%s)' "$code" "$*" "$anchor"
}
