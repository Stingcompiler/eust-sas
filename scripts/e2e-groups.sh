#!/bin/sh
# اختبارات المتصفح كلها، مجموعات لكل منها قاعدة بيانات فارغة: scripts/e2e-groups.sh [مجموعة]
# السبب: الأرصدة الافتتاحية تُدخل مرة في عمر النظام، ورصيد البنك يغيّر شهور مطابقته، فلا تجتمع الملفات كلها
# في قاعدة واحدة. phase1 و phase2 تهيئان النظام، فتبدأ بهما كل مجموعة.
# E2E_JOBS: كم مجموعة تعمل معاً (الافتراضي 1).
set -eu
ROOT=$(cd "$(dirname "$0")/.." && pwd)
GROUPS_ALL="vouchers spending payables banking reports update"
SETUP="phase1 phase2"

specs() {
  case "$1" in
    vouchers) echo "design phase0 $SETUP phase4 user-journeys" ;;
    spending) echo "$SETUP phase5 phase6 push weight" ;;
    payables) echo "$SETUP phase7 phase8 shell" ;;
    banking) echo "$SETUP phase9" ;;
    reports) echo "$SETUP prior-year registers reports" ;;
    update) echo "$SETUP phase14 update yearend" ;;
    *) echo "لا مجموعة باسم $1. المجموعات: $GROUPS_ALL" >&2; return 2 ;;
  esac
}

# ملف جديد بلا مجموعة لا يُشغَّل، فيُفشل الفحص هنا.
covered=" $(for g in $GROUPS_ALL; do specs "$g"; done | tr '\n' ' ') "
for file in "$ROOT"/frontend/e2e/*.spec.ts; do
  name=$(basename "$file" .spec.ts)
  case "$covered" in *" $name "*) ;; *) echo "$name.spec.ts ليس في مجموعة (scripts/e2e-groups.sh)." >&2; exit 1 ;; esac
done

run() {
  files=$(for name in $(specs "$1"); do printf 'e2e/%s.spec.ts ' "$name"; done)
  n=1; for g in $GROUPS_ALL; do [ "$g" = "$1" ] && break; n=$((n + 1)); done
  # البناء الثاني لفحص التحديث وحده.
  [ "$1" = update ] || export E2E_SKIP_UPDATE_BUILD=1
  echo "== مجموعة $1"
  # shellcheck disable=SC2086
  E2E_LANE="$1" E2E_PORT=$((8110 + n)) E2E_BACKEND_PORT=$((8010 + n)) "$ROOT/scripts/e2e.sh" $files
}

if [ $# -gt 0 ]; then
  specs "$1" >/dev/null
  run "$1"
  exit
fi
# update تبدّل مجلد out/ أثناء بنائها، فتعمل وحدها بعد غيرها.
failed=0
echo "$GROUPS_ALL" | tr ' ' '\n' | grep -v '^update$' | xargs -P "${E2E_JOBS:-1}" -n 1 "$0" || failed=1
"$0" update || failed=1
exit $failed
