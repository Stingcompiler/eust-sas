#!/bin/sh
# نقل المشروع من جهاز التطوير إلى الخادم: scripts/copy-to-server.sh user@host:expense-system
# لا ينقل أسرار هذا الجهاز ولا بياناته، ولا يحذف شيئاً على الخادم. لا يمس .env هناك.
set -eu
[ $# -eq 1 ] || { echo "الاستعمال: scripts/copy-to-server.sh <مستخدم@خادم:مجلد>" >&2; exit 2; }
cd "$(dirname "$0")/.."
exec rsync -az \
  --include '.env.example' --exclude '.env' --exclude '.env.*' \
  --exclude private_fixtures --exclude .pgdata --exclude .files --exclude .backups --exclude .nginx-run \
  --exclude .git --exclude .venv --exclude node_modules --exclude .next --exclude /frontend/out \
  --exclude test-results --exclude playwright-report --exclude __pycache__ \
  --exclude .pytest_cache --exclude .ruff_cache --exclude .hypothesis --exclude .DS_Store \
  ./ "${1%/}/"
