#!/bin/sh
# اختبارات الواجهة من البداية للنهاية على ناتج البناء الحقيقي (TOOLING 6):
# nginx يقدّم out/ ويمرر /api/ إلى gunicorn، ثم Playwright.
# يحتاج: قاعدة بيانات تعمل وإعدادها في .env، و nginx و uv و pnpm.
set -eu
ROOT=$(cd "$(dirname "$0")/.." && pwd)
# مسار مستقل بقاعدته ومنافذه ومجلده، ليعمل أكثر من تشغيل معاً. بدونه السلوك المعتاد.
LANE=${E2E_LANE:-}
RUN="$ROOT/.nginx-run${LANE:+/lane-$LANE}"
PORT=${E2E_PORT:-8080}
BACKEND_PORT=${E2E_BACKEND_PORT:-8000}
MIME=${NGINX_MIME:-$(dirname "$(nginx -V 2>&1 | sed -n 's/.*--conf-path=\([^ ]*\).*/\1/p')")/mime.types}

set -a; . "$ROOT/.env"; set +a
export SECURE_COOKIES=0 DJANGO_DEBUG=0
# قاعدة بيانات ومجلد مرفقات لهذا التشغيل وحده: لا تُمس بيانات التطوير (المرحلة 1 تنشئ العميد).
SUFFIX="${LANE:+_$LANE}_e2e"
export DATABASE_URL="$DATABASE_URL$SUFFIX" DATABASE_OWNER_URL="$DATABASE_OWNER_URL$SUFFIX"
export FILES_DIR="$RUN/files"
# الاختبارات تدخل عشرات المرات في الدقيقة من العنوان نفسه.
export LOGIN_RATE="${E2E_LOGIN_RATE:-1000/min}"
export ALLOWED_HOSTS="localhost,127.0.0.1"
export CSRF_TRUSTED_ORIGINS="http://localhost:$PORT"

# قراءة المستندات: خدمة مُعَدّة بعنوان لا يرد، فلا يخرج من الاختبار مستند. والاختبار يضع مزوّداً وهمياً.
export OCR_PROVIDER=manual OCR_API_URL="http://127.0.0.1:9" OCR_API_KEY=e2e OCR_MODEL=e2e

# إشعارات الجهاز: مفتاح لا يُستعمل في غير الاختبار، ولا عامل يرسل فلا يخرج منه شيء.
export PUSH_KEY=ZTJlLW9ubHktZTJlLW9ubHktZTJlLW9ubHktZTJlLTA

# النسخ الاحتياطي: مخزن ووجهة داخل مجلد هذا التشغيل، ومفتاح لا يُستعمل في غيره.
export BACKUP_KEY=e2e BACKUP_DIR="$RUN/backups" BACKUP_TARGET="$RUN/backups-outside"
rm -rf "$BACKUP_DIR" "$BACKUP_TARGET"

mkdir -p "$RUN/tmp"

# بناء ثانٍ برقم مختلف لفحص التحديث (R70). nginx يقدّم رابطاً رمزياً يبدّله الاختبار.
[ -f "$ROOT/frontend/out/sw.js" ] || { echo "ابنِ الواجهة أولاً: make build-frontend"; exit 1; }
if [ -z "${E2E_BUILD_B:-}" ] && [ "${E2E_SKIP_UPDATE_BUILD:-0}" != "1" ]; then
  rm -rf "$RUN/build-a" "$RUN/build-b"
  cp -R "$ROOT/frontend/out" "$RUN/build-a"
  (cd "$ROOT/frontend" && BUILD_ID="${BUILD_ID}-next" pnpm build >/dev/null)
  mv "$ROOT/frontend/out" "$RUN/build-b"
  cp -R "$RUN/build-a" "$ROOT/frontend/out"
  export E2E_BUILD_A="$ROOT/frontend/out" E2E_BUILD_B="$RUN/build-b"
fi
ln -sfn "$ROOT/frontend/out" "$RUN/www"
export E2E_WWW_LINK="$RUN/www"

"$ROOT/deploy/nginx/render.sh" "$RUN/www" "$RUN" "127.0.0.1:$PORT" "127.0.0.1:$BACKEND_PORT" "$RUN/snippets" "${MAX_UPLOAD_MB:-20}"
# ترويسات الأمان تشمل بصمات البناءين معاً، لأن الاختبار يقدّم الثاني بعد الأول.
if [ -n "${E2E_BUILD_B:-}" ]; then
  node "$ROOT/frontend/scripts/security-headers.mjs" "$RUN/snippets" "$ROOT/frontend/out" "$E2E_BUILD_B"
fi
sed -e "s#@@RUN@@#$RUN#g" -e "s#@@MIME@@#$MIME#g" "$ROOT/deploy/nginx/local-main.conf.template" > "$RUN/nginx.conf"

cleanup() {
  [ -f "$RUN/nginx.pid" ] && nginx -p "$RUN" -c "$RUN/nginx.conf" -s stop 2>/dev/null || true
  [ -n "${GUNICORN_PID:-}" ] && kill "$GUNICORN_PID" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

rm -rf "$FILES_DIR"
(cd "$ROOT/backend" && uv run python -m tools.e2e_db "$DATABASE_OWNER_URL" >/dev/null)
(cd "$ROOT/backend" && uv run python manage.py migrate --noinput >/dev/null)
(cd "$ROOT/backend" && exec uv run gunicorn config.wsgi -b "127.0.0.1:$BACKEND_PORT" -w 2 --access-logfile "$RUN/gunicorn.log" --error-logfile "$RUN/gunicorn.log") &
GUNICORN_PID=$!
nginx -t -p "$RUN" -c "$RUN/nginx.conf" 2>"$RUN/nginx-test.log" || { cat "$RUN/nginx-test.log"; exit 1; }
nginx -p "$RUN" -c "$RUN/nginx.conf"

for _ in $(seq 1 50); do
  curl -fsS "http://localhost:$PORT/api/healthz/" >/dev/null 2>&1 && break
  sleep 0.2
done
# منفذ مشغول أو خادم لم يقم: يُقال الآن، لا في أول اختبار ينتظر رداً.
if ! kill -0 "$GUNICORN_PID" 2>/dev/null || ! curl -fsS "http://localhost:$PORT/api/healthz/" >/dev/null; then
  echo "لم يقم خادم الاختبار على المنفذ $BACKEND_PORT:"; tail -5 "$RUN/gunicorn.log"; exit 1
fi

cd "$ROOT/frontend"
E2E_BASE_URL="http://localhost:$PORT" pnpm exec playwright test ${LANE:+--output="test-results/$LANE"} "$@"
