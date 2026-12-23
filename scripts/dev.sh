#!/bin/sh
# بيئة التطوير بلا Docker: Django على 8000، العامل، next dev على 3000، و nginx على 8080 أمامهما.
# افتح http://localhost:8080 . Ctrl-C يوقف الجميع.
# مع Docker: docker compose -f compose.yml -f compose.dev.yml up
set -eu
ROOT=$(cd "$(dirname "$0")/.." && pwd)
RUN="$ROOT/.nginx-run"
PORT=${DEV_PORT:-8080}
MIME=${NGINX_MIME:-$(dirname "$(nginx -V 2>&1 | sed -n 's/.*--conf-path=\([^ ]*\).*/\1/p')")/mime.types}
set -a; . "$ROOT/.env"; set +a
mkdir -p "$RUN/tmp"
sed -e "s#@@RUN@@#$RUN#g" -e "s#@@MIME@@#$MIME#g" -e "s#@@PORT@@#$PORT#g" \
    -e "s#@@BACKEND_PORT@@#8000#g" -e "s#@@NEXT_PORT@@#3000#g" \
    "$ROOT/deploy/nginx/dev.conf.template" > "$RUN/nginx-dev.conf"

stop_all() {
  nginx -p "$RUN" -c "$RUN/nginx-dev.conf" -s stop 2>/dev/null || true
  kill 0 2>/dev/null || true
}
trap stop_all EXIT INT TERM

(cd "$ROOT/backend" && uv run python manage.py migrate --noinput)
(cd "$ROOT/backend" && uv run python manage.py runserver 127.0.0.1:8000) &
(cd "$ROOT/backend" && uv run python manage.py run_worker) &
(cd "$ROOT/frontend" && pnpm exec next dev -p 3000) &
nginx -p "$RUN" -c "$RUN/nginx-dev.conf"
echo "التطوير على http://localhost:$PORT"
wait
