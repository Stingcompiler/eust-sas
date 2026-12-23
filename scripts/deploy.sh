#!/bin/sh
# ينشر النسخة الموجودة في هذا المجلد على الخادم (docs/DEPLOY.md): التركيب الأول وكل تحديث بعده.
# الترتيب: بناء، ثم إيقاف الكتابة، ثم نسخة احتياطية، ثم الترحيل بدور المالك، ثم التشغيل.
# البناء أطولها، والنظام يعمل أثناءه. فشل أي خطوة يوقف ما بعدها.
set -eu
ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT"
[ -f .env ] || { echo "لا يوجد .env. ابدأ بـ: scripts/make-env.sh production <النطاق> <البريد>"; exit 1; }
# رقم بناء واحد للواجهة والخلفية: به يعرف التطبيق المثبَّت أن تحديثاً نزل (R70).
BUILD_ID=${1:-$(git rev-parse --short HEAD 2>/dev/null || date -u +%Y%m%d%H%M%S)}
export BUILD_ID

docker compose build
docker compose up -d db
if [ -n "$(docker compose ps -q --status running worker)" ]; then
  echo "نسخة احتياطية قبل التحديث. لا كتابة من هنا حتى يعمل البناء الجديد."
  docker compose stop backend
  docker compose exec -T worker python manage.py backup_now || {
    docker compose start backend
    echo "لم تُؤخذ نسخة، فلم يُحدَّث شيء. النظام عاد كما كان."
    exit 1
  }
  docker compose stop worker
fi
docker compose run --rm maintenance || {
  echo "فشل الترحيل والنظام متوقف. اقرأ السبب أعلاه، ثم docs/DEPLOY.md: الرجوع عن تحديث."
  exit 1
}
docker compose up -d --remove-orphans --wait
echo "نُشر البناء $BUILD_ID."
docker compose exec -T worker python manage.py check_invariants
