#!/usr/bin/env bash
# Offline test for `tests/e2e/db-mysql.sh check` (#234) and its mode parser (#167), with a stub kubectl.
# Run: tests/e2e/test_db_mysql_check.sh
set -euo pipefail
cd "$(dirname "$0")/../.."
# shellcheck source=tests/e2e/lib.sh
source tests/e2e/lib.sh   # on_exit: no raw EXIT trap in tests/e2e (#226)
tmp=$(mktemp -d)
# shellcheck disable=SC2016  # expanded at exit, on purpose
on_exit 'rm -rf "$tmp"'
mkdir "$tmp/bin"
# stub: `mysqladmin ping` fails $PINGS_FAIL times (counted in $tmp/pings), then answers.
# SHOW DATABASES prints $DBS. Bundled MySQL in kubeflow is gone. Evidence calls echo a marker.
cat >"$tmp/bin/kubectl" <<'STUB'
#!/usr/bin/env bash
args="$*"
case "$args" in
  *"get deployment katib-db-manager -o json"*) echo "$KATIB_SPEC" ;;
  *"-n kubeflow get "*) exit 1 ;;
  *"mysqladmin"*"--protocol=TCP"*"ping"*)
    n=$(( $(cat "$STUB_DIR/pings" 2>/dev/null || echo 0) + 1 )); echo "$n" >"$STUB_DIR/pings"
    if (( n <= PINGS_FAIL )); then echo "mysqladmin: connect to server at 'localhost' failed" >&2; exit 1; fi
    echo "mysqld is alive" ;;
  *"SHOW DATABASES"*) [[ -n "$DBS" ]] || { echo "ERROR 2002 (HY000)" >&2; exit 1; }; printf '%b' "$DBS" ;;
  *"get pods -l app=mysql -o jsonpath"*) echo "mysql-abc restarts=1 lastTerminated=OOMKilled" ;;
  *"get pods -o wide"*) echo "STUB-PODS" ;;
  *"describe pods -l app=mysql"*) echo "STUB-DESCRIBE" ;;
  *"logs"*"--previous"*) echo "STUB-PREVIOUS-LOG" ;;
  *"get events"*"type=Warning"*) echo "STUB-WARNING-EVENTS" ;;
  *) echo "stub kubectl: unexpected args: $args" >&2; exit 2 ;;
esac
STUB
printf '#!/usr/bin/env bash\nexit 0\n' >"$tmp/bin/sleep"
chmod +x "$tmp/bin/kubectl" "$tmp/bin/sleep"
export PATH="$tmp/bin:$PATH" STUB_DIR="$tmp"
fail() { echo "FAIL: $*"; exit 1; }
ALL='mlpipeline\ncachedb\nkfp_metadata\nmysql\n'
check() { rm -f "$tmp/pings"; rc=0; out=$(tests/e2e/db-mysql.sh check 2>&1) || rc=$?; }

# mysqld restarting: ping fails twice, then answers; the check waits and passes.
PINGS_FAIL=2 DBS=$ALL check
(( rc == 0 )) || fail "a restart within the wait should pass, got $rc: $out"
[[ "$(cat "$tmp/pings")" == 3 ]] || fail "expected 3 pings, got $(cat "$tmp/pings")"
grep -q 'restarts=1 lastTerminated=OOMKilled' <<<"$out" || fail "restart count not printed: $out"
grep -q 'pods after the wait: mysql-abc restarts=1' <<<"$out" || fail "restart count not printed after the wait: $out"
grep -q 'bundled MySQL is gone' <<<"$out" || fail "no pass line: $out"
! grep -q 'STUB-DESCRIBE' <<<"$out" || fail "a pass should print no evidence: $out"

# mysqld never answers: fail at the deadline, with evidence in the log. The sleep stub does not
# advance SECONDS, so a 5 s limit fails after the first ping (SECONDS + 5 is not before the deadline).
E2E_MYSQL_WAIT_S=5 PINGS_FAIL=99 DBS=$ALL check
(( rc == 1 )) || fail "no answer should fail with 1, got $rc"
[[ "$(cat "$tmp/pings")" == 1 ]] || fail "expected 1 ping with a 5s limit, got $(cat "$tmp/pings")"
grep -q 'did not answer mysqladmin ping in [0-9]*s (limit 5s)' <<<"$out" || fail "no wait error: $out"
for m in STUB-PODS STUB-DESCRIBE STUB-PREVIOUS-LOG STUB-WARNING-EVENTS; do
  grep -q "$m" <<<"$out" || fail "evidence $m missing: $out"
done

# A database is missing: fail, with evidence.
PINGS_FAIL=0 DBS='mlpipeline\ncachedb\n' check
(( rc == 1 )) || fail "a missing database should fail, got $rc"
grep -q 'database kfp_metadata is missing' <<<"$out" || fail "no missing-database error: $out"
grep -q 'STUB-DESCRIBE' <<<"$out" || fail "evidence missing on a missing database: $out"

# Mode parser (#167): an unknown mode fails; check-katib fails on another db-manager host.
rc=0; out=$(tests/e2e/db-mysql.sh bogus 2>&1) || rc=$?
(( rc != 0 )) && grep -q "unknown mode 'bogus'" <<<"$out" || fail "an unknown mode should fail: $out"
KATIB_SPEC='{"spec":{"template":{"spec":{"containers":[{"name":"katib-db-manager","env":[{"name":"KATIB_MYSQL_DB_HOST","value":"other.example"}]}]}}}}'
export KATIB_SPEC
rc=0; out=$(tests/e2e/db-mysql.sh check-katib 2>&1) || rc=$?
(( rc != 0 )) && grep -q "KATIB_MYSQL_DB_HOST is 'other.example'" <<<"$out" || fail "a mismatched host should fail: $out"

echo "test_db_mysql_check: PASS"
