#!/usr/bin/env bash
# Test-only external MySQL for MODULES=external-mysql (#39). run.sh calls it before the install.
#
# It runs upstream's own MySQL (applications/pipeline/upstream/third-party/mysql/base at the pinned
# tag: the same image and settings as bundled MySQL) in namespace e2e-db, outside the pipelines
# module, and makes the Secret kfp-db in kubeflow that the scenario's database.external.secretRef
# names. Upstream's MySQL has the user root with an empty password (MYSQL_ALLOW_EMPTY_PASSWORD),
# so the Secret holds no secret: test only.
#
# Usage: tests/e2e/db-mysql.sh [katib]       before the install: the server and the Secret kfp-db
#                                           (katib: the database katib and the Secret katib-db, #167)
#        tests/e2e/db-mysql.sh check[-katib]  after the install: bundled (Katib) MySQL is gone, and KFP
#                                           (Katib's db-manager) made its databases (table) on the server
#
# Environment: E2E_MYSQL_WAIT_S   how long to wait for mysqld to answer a ping (default 120)
set -euo pipefail
# shellcheck source=tests/e2e/lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

NS=e2e-db
MODE="${1:-start}"
case "$MODE" in start|check|katib|check-katib) ;; *) fail "unknown mode '$MODE' (use check, katib or check-katib)" ;; esac
# MODULES=katib-external-db (#167): check-katib compares db-manager's host with this scenario's.
KATIB_SCENARIO="$E2E_ROOT/tests/golden/katib-external-mysql/values.yaml"
# wait_mysqld: wait until mysqld on mysql.$NS answers a ping, and print evidence on failure.
wait_mysqld() {
  # mysqld can restart (an OOM kill or an eviction) after the install: wait for it, and keep the
  # evidence in the job log when the check fails (#234).
  # k() bounds API calls with --request-timeout. That does not bound an exec stream, so the exec
  # calls below use `timeout 30 kubectl` instead. Don't replace them with k.
  k() { kubectl --request-timeout=20s "$@"; }
  mysql_pods() {
    log "mysql.$NS pods$1: $(k -n "$NS" get pods -l app=mysql -o jsonpath='{range .items[*]}{.metadata.name} restarts={.status.containerStatuses[0].restartCount} lastTerminated={.status.containerStatuses[0].lastState.terminated.reason}{" "}{end}' 2>&1 || true)"
  }
  mysql_evidence() {
    (( E2E_EXIT_RC != 0 )) || return 0
    echo "--- mysql.$NS evidence (#234): pods, describe, previous log, Warning events" >&2
    k -n "$NS" get pods -o wide >&2 || true
    k -n "$NS" describe pods -l app=mysql >&2 || true
    k -n "$NS" logs deploy/mysql --previous --tail=50 >&2 || true
    k -n "$NS" get events --field-selector type=Warning --sort-by=.lastTimestamp >&2 || true
  }
  on_exit mysql_evidence
  mysql_pods ""
  wait_s="${E2E_MYSQL_WAIT_S:-120}"
  start=$SECONDS
  deadline=$(( start + wait_s ))
  waited=0
  # TCP to 127.0.0.1, not the Unix socket: upstream's hardened mysql container has no
  # /var/run/mysqld/mysqld.sock ("ERROR 2002"), although mysqld serves TCP (Pipelines uses it).
  until timeout 30 kubectl -n "$NS" exec deploy/mysql -- mysqladmin -h127.0.0.1 --protocol=TCP -uroot ping >/dev/null 2>&1; do
    (( SECONDS + 5 < deadline )) || fail "mysqld on mysql.$NS did not answer mysqladmin ping in $(( SECONDS - start ))s (limit ${wait_s}s)"
    waited=1
    sleep 5
  done
  if (( waited )); then
    log "mysqld on mysql.$NS answered after $(( SECONDS - start ))s"
    mysql_pods " after the wait"
  fi
}
# sql <statement>: run one statement as root on mysql.$NS, print the rows without headers.
sql() { timeout 30 kubectl -n "$NS" exec deploy/mysql -- mysql -h127.0.0.1 --protocol=TCP -uroot -N -e "$1"; }

if [[ "$MODE" == check ]]; then
  for o in deployment/mysql secret/mysql-secret service/mysql; do
    if kubectl -n kubeflow get "$o" >/dev/null 2>&1; then fail "bundled $o still exists in kubeflow"; fi
  done
  wait_mysqld
  dbs="$(sql 'SHOW DATABASES')" || fail "could not list databases on mysql.$NS"
  for db in mlpipeline cachedb kfp_metadata; do
    grep -qx "$db" <<<"$dbs" || fail "database $db is missing on mysql.$NS (found: $(tr '\n' ' ' <<<"$dbs"))"
  done
  log "external MySQL: bundled MySQL is gone; mlpipeline, cachedb and kfp_metadata are on mysql.$NS"
  exit 0
fi
if [[ "$MODE" == check-katib ]]; then
  for o in deployment/katib-mysql pvc/katib-mysql service/katib-mysql secret/katib-mysql-secrets; do
    if kubectl -n kubeflow get "$o" >/dev/null 2>&1; then fail "bundled Katib $o still exists in kubeflow"; fi
  done
  spec="$(kubectl --request-timeout=20s -n kubeflow get deployment katib-db-manager -o json)" || fail "could not read deployment/katib-db-manager"
  if grep -q katib-mysql-secrets <<<"$spec"; then fail "katib-db-manager still reads katib-mysql-secrets"; fi
  want="$(py -c "import yaml,sys;print(yaml.safe_load(open(sys.argv[1]))['database']['external']['host'])" "$KATIB_SCENARIO")"
  host="$(py -c 'import json,sys;c=json.load(sys.stdin)["spec"]["template"]["spec"]["containers"];print(next((e.get("value","") for x in c if x["name"]=="katib-db-manager" for e in x.get("env",[]) if e["name"]=="KATIB_MYSQL_DB_HOST"),""))' <<<"$spec")"
  [[ -n "$want" && "$host" == "$want" ]] || fail "katib-db-manager KATIB_MYSQL_DB_HOST is '$host', the scenario's host is '$want'"
  kubectl -n kubeflow wait deployment/katib-db-manager --for=condition=Available --timeout=300s >/dev/null \
    || fail "katib-db-manager is not Available"
  wait_mysqld
  # db-manager has no readinessProbe, so Available comes before it has made its table: poll for it.
  # 90s is a little more than db-manager's 60s connect limit.
  deadline=$((SECONDS + 90)) tables=""
  until grep -qx observation_logs <<<"$tables"; do
    if (( SECONDS >= deadline )); then
      kubectl -n kubeflow logs deploy/katib-db-manager --tail=50 >&2 || true
      fail "table observation_logs is missing in database katib on mysql.$NS after 90s (found: $(tr '\n' ' ' <<<"$tables"))"
    fi
    tables="$(sql 'SHOW TABLES FROM katib' 2>/dev/null)" || tables=""
    grep -qx observation_logs <<<"$tables" || sleep 5
  done
  log "external Katib database: bundled Katib MySQL is gone; db-manager uses $host and made katib.observation_logs"
  exit 0
fi
UPSTREAM="$(upstream_dir)"
BASE="$UPSTREAM/applications/pipeline/upstream/third-party/mysql/base"
[[ -d "$BASE" ]] || fail "$BASE not found; run 'make upstream-cache'"

# Wrap upstream's base with a namespace override, in a temp dir (wrap, don't copy).
work="$(mktemp -d)"
on_exit "rm -rf '$work'"
cat >"$work/kustomization.yaml" <<KEOF
apiVersion: kustomize.config.k8s.io/v1beta1
kind: Kustomization
namespace: $NS
resources: ["$(realpath --relative-to="$work" "$BASE")"]   # kustomize rejects an absolute path
KEOF
kubectl create namespace "$NS" --dry-run=client -o yaml | kubectl apply -f - >/dev/null
kubectl apply -k "$work" >/dev/null || fail "could not apply upstream MySQL into $NS"
kubectl -n "$NS" rollout status deployment/mysql --timeout=300s >/dev/null || fail "MySQL in $NS did not roll out"
log "MySQL from upstream's third-party/mysql/base is running in $NS"

# The Secret lives in kubeflow. The kubeflow-namespace module adopts the namespace later.
kubectl create namespace kubeflow --dry-run=client -o yaml | kubectl apply -f - >/dev/null
secret=kfp-db
if [[ "$MODE" == katib ]]; then
  # Katib does not create its database: the DSN names it (#167).
  wait_mysqld
  sql 'CREATE DATABASE IF NOT EXISTS katib' >/dev/null || fail "could not create database katib on mysql.$NS"
  log "database katib exists on mysql.$NS"
  secret=katib-db
fi
kubectl -n kubeflow create secret generic "$secret" --from-literal=username=root --from-literal=password= \
  --dry-run=client -o yaml | kubectl apply -f - >/dev/null
log "Secret kubeflow/$secret points at root on mysql.$NS"
