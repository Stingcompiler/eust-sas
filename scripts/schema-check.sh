#!/bin/sh
# المخطط والأنواع المولَّدة مطابقة لما في المستودع (TOOLING 5 الخطوة 2، D47).
# تغيير حقل في الـ API دون make schema يُفشل هذا الفحص، ثم يُفشل tsc أي استعمال قديم للحقل.
set -eu
ROOT=$(cd "$(dirname "$0")/.." && pwd)
set -a; . "$ROOT/.env"; set +a
(cd "$ROOT/backend" && uv run python -m tools.schema_check)
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
(cd "$ROOT/frontend" && pnpm exec openapi-typescript ../backend/openapi.json -o "$TMP/schema.d.ts" >/dev/null 2>&1)
if ! cmp -s "$TMP/schema.d.ts" "$ROOT/frontend/src/api/schema.d.ts"; then
  echo "frontend/src/api/schema.d.ts لا يطابق openapi.json. شغّل: make schema"
  exit 1
fi
echo "الأنواع مطابقة للمخطط."
