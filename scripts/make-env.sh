#!/bin/sh
# يكتب .env بقيم عشوائية إن لم يكن موجوداً.
# الاستعمال: scripts/make-env.sh [local|docker|production]
#   local : قاعدة بيانات على 127.0.0.1:${PGPORT:-54329} (make db-start)
#   docker: قاعدة بيانات في خدمة db داخل compose، على الجهاز نفسه
#   production <النطاق> <بريد تنبيهات الشهادة>: الخادم. يولّد الأسرار ومفتاح النسخ (docs/DEPLOY.md)
#   proxy <النطاق> <المنفذ>: الخادم، خلف خادم ويب آخر عليه يحمل الشهادة (docs/DEPLOY.md، القسم 10)
# لا يكتب فوق .env موجود.
set -eu
ROOT=$(cd "$(dirname "$0")/.." && pwd)
MODE=${1:-local}
TARGET="$ROOT/.env"
[ -f "$TARGET" ] && { echo ".env موجود، لم يُغيَّر."; exit 0; }

rand() { python3 -c 'import secrets; print(secrets.token_urlsafe(32))'; }
umask 077  # الأسرار لمالك الملف وحده.
OWNER_PW=$(rand); RW_PW=$(rand); PG_PW=$(rand); SECRET=$(rand)$(rand)
if [ "$MODE" = docker ]; then HOST=db; PORT=5432; else HOST=127.0.0.1; PORT=${PGPORT:-54329}; fi

if [ "$MODE" = production ] || [ "$MODE" = proxy ]; then
  DOMAIN=${2:?النطاق ناقص}
  if [ "$MODE" = proxy ]; then
    SITE_PORT=${3:?المنفذ ناقص}; CONTACT=
    case "$SITE_PORT" in ''|*[!0-9]*) echo "المنفذ رقم." >&2; exit 1 ;; esac
    FRONT="COMPOSE_FILE=compose.yml:compose.proxy.yml
SITE_PORT=$SITE_PORT"
  else
    CONTACT=${3:?البريد ناقص}; FRONT="ACME_CONTACT=$CONTACT"
  fi
  cat > "$TARGET" <<ENV
# كتبه scripts/make-env.sh. لا يُرفع إلى المستودع ولا يُرسل. شرح كل اسم في .env.example.
SITE_DOMAIN=$DOMAIN
$FRONT
SECRET_KEY=$SECRET
POSTGRES_PASSWORD=$PG_PW
APP_OWNER_PASSWORD=$OWNER_PW
APP_RW_PASSWORD=$RW_PW
ORG_TIME_ZONE=Africa/Khartoum
MAX_UPLOAD_MB=10
# انسخ هذا المفتاح إلى مكان خارج الخادم الآن: بدونه لا تُفتح نسخة احتياطية.
BACKUP_KEY=$(rand)
BACKUP_TARGET=
BACKUP_S3_ACCESS_KEY=
BACKUP_S3_SECRET_KEY=
BACKUP_S3_REGION=
PUSH_KEY=$(rand)
OCR_PROVIDER=
OCR_API_URL=
OCR_API_KEY=
OCR_MODEL=
PWA_NAME="النظام المالي"
PWA_SHORT_NAME=المالية
ENV
  echo "كُتب .env ($MODE). انسخ BACKUP_KEY إلى مكان خارج الخادم."
  exit 0
fi

cat > "$TARGET" <<ENV
DATABASE_URL=postgres://app_rw:$RW_PW@$HOST:$PORT/expense
DATABASE_OWNER_URL=postgres://app_owner:$OWNER_PW@$HOST:$PORT/expense
SECRET_KEY=$SECRET
ALLOWED_HOSTS=localhost,127.0.0.1
CSRF_TRUSTED_ORIGINS=http://localhost:8080,http://127.0.0.1:8080
ORG_TIME_ZONE=Africa/Khartoum
FILES_DIR=$ROOT/backend/.files
BACKUP_TARGET=
BACKUP_KEY=
MAX_UPLOAD_MB=10
OCR_PROVIDER=
OCR_API_KEY=
BUILD_ID=dev
PWA_NAME="النظام المالي"
PWA_SHORT_NAME=المالية
POSTGRES_PASSWORD=$PG_PW
APP_DB=expense
APP_OWNER_USER=app_owner
APP_OWNER_PASSWORD=$OWNER_PW
APP_RW_USER=app_rw
APP_RW_PASSWORD=$RW_PW
SITE_DOMAIN=localhost
DJANGO_DEBUG=1
SECURE_COOKIES=0
PGHOST=$HOST
PGPORT=$PORT
PGUSER=postgres
ENV
[ "$MODE" = docker ] && sed -i.bak "s#^FILES_DIR=.*#FILES_DIR=/data/files#" "$TARGET" && rm -f "$TARGET.bak"
echo "كُتب .env ($MODE)."
