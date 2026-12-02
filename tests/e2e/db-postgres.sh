#!/usr/bin/env bash
# Test-only external PostgreSQL for MODULES=hub-external-db (#169), run by run.sh. Upstream's own
# third-party/postgresql/base (image pinned by digest) runs in e2e-db, wrapped as in db-mysql.sh.
# Secrets registry-db and catalog-db are built from upstream's Secret: no password is written here.
#   start              before the install: the server, both databases, Secret kubeflow/catalog-db
#   registry-secret    after the install: Secret registry-db, once namespace $PROFILE exists
#   check              after Healthy: no bundled database object or pod; both databases have tables
#   check-after-smoke  after the smoke tests: both databases have rows (the servers wrote to e2e-db)
set -euo pipefail
# shellcheck source=tests/e2e/lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

NS=e2e-db
names="$(py -c "
import sys, yaml
h = yaml.safe_load(open(sys.argv[1]))['hub']
print(*(h[m]['database']['external']['database'] for m in ('modelRegistry', 'modelCatalog')))
" "$E2E_ROOT/tests/golden/hub-external-db/values.yaml")" || fail "could not read the database names"
read -r REG_DB CAT_DB <<<"$names"
[[ -n $REG_DB && -n $CAT_DB ]] || fail "could not read the database names"

# The superuser as upstream's Deployment sets it: POSTGRES_USER, and POSTGRES_PASSWORD's Secret key.
pg_env() { kubectl -n "$NS" get deploy/postgres -o jsonpath="{.spec.template.spec.containers[0].env[?(@.name==\"$1\")]$2}"; }
psql_q() {  # psql_q <db> <sql>, over the local socket. An exec stream needs `timeout`.
  timeout 30 kubectl -n "$NS" exec deploy/postgres -- psql -v ON_ERROR_STOP=1 -U "$(pg_env POSTGRES_USER .value)" -d "$1" -tAc "$2"
}
copy_secret() {  # copy_secret <namespace> <name>: keys username, password; values stay base64
  local key
  key="$(pg_env POSTGRES_PASSWORD .valueFrom.secretKeyRef.key)"
  [[ -n "$key" && "$(kubectl -n "$NS" get secret postgres-secret -o jsonpath='{.data.username}' | base64 -d)" == "$(pg_env POSTGRES_USER .value)" ]] \
    || fail "upstream's postgres-secret does not hold the server's POSTGRES_USER and password"
  kubectl -n "$NS" get secret postgres-secret -o json | py -c '
import json, sys
d = json.load(sys.stdin)["data"]
print(json.dumps({"apiVersion": "v1", "kind": "Secret", "metadata": {"name": sys.argv[2], "namespace": sys.argv[1]},
                  "data": {"username": d["username"], "password": d[sys.argv[3]]}}))' "$1" "$2" "$key" \
    | kubectl apply -f - >/dev/null || fail "could not create Secret $1/$2"
}
no_bundled_pods() {
  local left
  left="$(kubectl get pods -A --no-headers -o custom-columns=P:.metadata.namespace,N:.metadata.name \
    | grep -E ' (model-registry-db-|model-catalog-postgres-)' || true)"
  [[ -z "$left" ]] || fail "bundled database pods still exist: $(tr '\n' ' ' <<<"$left")"
}
tables() {  # tables <db>: "<table>=<rows>" for each table in schema public
  psql_q "$1" "SELECT string_agg(format('%s=%s', relname, n_live_tup), ' ') FROM pg_stat_user_tables WHERE schemaname='public'"
}

case "${1:-}" in
  start)
    BASE="$(upstream_dir)/applications/pipeline/upstream/third-party/postgresql/base"
    [[ -d "$BASE" ]] || fail "$BASE not found; run 'make upstream-cache'"
    work="$(mktemp -d)"
    on_exit "rm -rf '$work'"
    printf 'apiVersion: kustomize.config.k8s.io/v1beta1\nkind: Kustomization\nnamespace: %s\nresources: ["%s"]\n' \
      "$NS" "$(realpath --relative-to="$work" "$BASE")" >"$work/kustomization.yaml"   # kustomize rejects an absolute path
    kubectl create namespace "$NS" --dry-run=client -o yaml | kubectl apply -f - >/dev/null
    kubectl apply -k "$work" >/dev/null || fail "could not apply upstream PostgreSQL into $NS"
    kubectl -n "$NS" rollout status deployment/postgres --timeout=300s >/dev/null || fail "PostgreSQL in $NS did not roll out"
    start=$SECONDS
    # -U: the alpine image runs as uid 999, which has no passwd entry, so pg_isready finds no default user (#169).
    until timeout 30 kubectl -n "$NS" exec deploy/postgres -- pg_isready -q -U "$(pg_env POSTGRES_USER .value)" >/dev/null 2>&1; do
      (( SECONDS - start < 120 )) || fail "postgres.$NS did not answer pg_isready in 120s"
      sleep 5
    done
    for db in "$REG_DB" "$CAT_DB"; do
      [[ "$(psql_q postgres "SELECT 1 FROM pg_database WHERE datname='$db'")" == 1 ]] \
        || psql_q postgres "CREATE DATABASE $db" >/dev/null || fail "could not create database $db"
    done
    kubectl create namespace kubeflow --dry-run=client -o yaml | kubectl apply -f - >/dev/null
    copy_secret kubeflow catalog-db
    log "upstream PostgreSQL runs in $NS with $REG_DB and $CAT_DB; Secret kubeflow/catalog-db made"
    ;;
  registry-secret)
    start=$SECONDS
    until kubectl get namespace "${PROFILE:?}" >/dev/null 2>&1; do
      (( SECONDS - start < 600 )) || fail "namespace $PROFILE did not appear in 600s (the profile controller makes it)"
      sleep 10
    done
    copy_secret "$PROFILE" registry-db
    log "Secret $PROFILE/registry-db made after $(( SECONDS - start ))s"
    ;;
  check)
    for o in deployment/model-registry-db service/model-registry-db pvc/metadata-postgres \
             secret/model-registry-db-secrets configmap/model-registry-db-parameters; do
      if kubectl -n "${PROFILE:?}" get "$o" >/dev/null 2>&1; then fail "bundled $o still exists in $PROFILE"; fi
    done
    for o in statefulset/model-catalog-postgres service/model-catalog-postgres secret/model-catalog-postgres; do
      if kubectl -n kubeflow get "$o" >/dev/null 2>&1; then fail "bundled $o still exists in kubeflow"; fi
    done
    no_bundled_pods
    for d in "$PROFILE/model-registry-deployment" kubeflow/model-catalog-server; do
      spec="$(kubectl -n "${d%%/*}" get deployment "${d#*/}" -o json)" || fail "no Deployment $d"
      if grep -qE 'model-registry-db-(secrets|parameters)|"model-catalog-postgres"' <<<"$spec"; then
        fail "Deployment $d still names a bundled database object"
      fi
    done
    for db in "$REG_DB" "$CAT_DB"; do
      t="$(tables "$db")" || fail "could not list the tables of $db on postgres.$NS"
      [[ -n "$t" ]] || fail "database $db on postgres.$NS has no tables: the server did not migrate it"
      log "$db: $t"
    done
    log "external PostgreSQL: bundled databases are gone; both servers made their tables on postgres.$NS"
    ;;
  check-after-smoke)
    no_bundled_pods
    # Registered models are stored in "Context" (Hub v0.3.18 source). For the catalog the same table
    # is confirmed by the hub-external-db run on 5a8e868 (#169); the log lists every table's rows.
    for db in "$REG_DB" "$CAT_DB"; do
      log "$db: $(tables "$db")"
      n="$(psql_q "$db" "SELECT count(*) FROM \"Context\"")" || fail "no table \"Context\" in $db on postgres.$NS"
      (( n > 0 )) || fail "database $db on postgres.$NS has no row in \"Context\" after the smoke tests"
    done
    log "external PostgreSQL: model-registry and model-catalog wrote to postgres.$NS"
    ;;
  *) fail "usage: $0 start|registry-secret|check|check-after-smoke (see the header)" ;;
esac
