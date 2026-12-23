#!/bin/sh
# قاعدة بيانات محلية بلا Docker للتطوير والاختبار: عنقود في .pgdata على المنفذ PGPORT.
# الاستعمال: scripts/db-local.sh start|stop
# يحتاج أدوات PostgreSQL 16 (initdb، pg_ctl، psql) في PATH أو في PG_BIN.
set -eu
ROOT=$(cd "$(dirname "$0")/.." && pwd)
set -a; . "$ROOT/.env"; set +a
BIN=${PG_BIN:-$(dirname "$(command -v pg_ctl || echo /opt/homebrew/opt/postgresql@16/bin/pg_ctl)")}
DATA="$ROOT/.pgdata"
export LC_ALL=${LC_ALL:-en_US.UTF-8}

case "${1:-start}" in
  start)
    if [ ! -d "$DATA" ]; then
      "$BIN/initdb" -D "$DATA" -U postgres --auth=trust -E UTF8 >/dev/null
      FRESH=1
    fi
    "$BIN/pg_ctl" -D "$DATA" status >/dev/null 2>&1 || \
      "$BIN/pg_ctl" -D "$DATA" -o "-p $PGPORT -k /tmp" -l "$DATA/server.log" -w start >/dev/null
    if [ "${FRESH:-0}" = 1 ]; then
      PGHOST=127.0.0.1 PGUSER=postgres PATH="$BIN:$PATH" sh "$ROOT/deploy/db/init-roles.sh"
    fi
    echo "PostgreSQL على المنفذ $PGPORT"
    ;;
  stop)
    "$BIN/pg_ctl" -D "$DATA" stop >/dev/null && echo "أُوقف PostgreSQL"
    ;;
esac
