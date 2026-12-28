#!/bin/sh
# ينشر النسخة الموجودة في هذا المجلد على الخادم (docs/DEPLOY.md): التركيب الأول وكل تحديث بعده.
# الترتيب: بناء، ثم إيقاف الكتابة، ثم نسخة احتياطية، ثم الترحيل بدور المالك، ثم التشغيل.
# البناء أطولها، والنظام يعمل أثناءه. فشل أي خطوة يوقف ما بعدها.
# النسخة تأخذها الصورة الجديدة لا العامل، وتُطلب دائماً: هي من يعرف أن القاعدة فارغة (تركيب أول).
set -eu
ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT"
[ -f .env ] || { echo "لا يوجد .env. ابدأ بـ: scripts/make-env.sh production <النطاق> <البريد>"; exit 1; }
# رقم بناء واحد للواجهة والخلفية: به يعرف التطبيق المثبَّت أن تحديثاً نزل (R70).
BUILD_ID=${1:-$(git rev-parse --short HEAD 2>/dev/null || date -u +%Y%m%d%H%M%S)}
export BUILD_ID

docker compose build
docker compose up -d db

running=$(docker compose ps --services --status running)
stopped=""
for service in backend worker; do
  if printf '%s\n' "$running" | grep -qx "$service"; then stopped="$stopped $service"; fi
done
# حتى يبدأ الترحيل: كل خروج، ولو بقطع الأمر، يعيد ما كان يعمل.
resume() {
  trap - EXIT
  echo "لم تُؤكَّد نسخة احتياطية، فلم يُحدَّث شيء."
  # shellcheck disable=SC2086 # أسماء خدمات مفصولة بفراغ.
  if [ -n "$stopped" ]; then docker compose start $stopped && echo "النظام عاد كما كان."; fi
}
trap resume EXIT
trap 'exit 130' INT TERM

echo "نسخة احتياطية قبل التحديث. لا كتابة من هنا حتى يعمل البناء الجديد."
# مهلة تكفي طلباً أو مهمة بدأت. وما بقي متصلاً بعدها يرفض معه الأمر أخذ النسخة.
docker compose stop --timeout 60 backend worker
docker compose run --rm maintenance python manage.py backup_now
trap - EXIT INT TERM

docker compose run --rm maintenance || {
  echo "فشل الترحيل والنظام متوقف. اقرأ السبب أعلاه، ثم docs/DEPLOY.md: الرجوع عن تحديث."
  exit 1
}
docker compose up -d --remove-orphans --wait
echo "نُشر البناء $BUILD_ID."
docker compose exec -T worker python manage.py check_invariants
