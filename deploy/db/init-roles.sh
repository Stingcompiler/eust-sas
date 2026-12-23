#!/bin/sh
# ينشئ دوري قاعدة البيانات وقاعدتها (D45، R63). يعمل في حاوية postgres عند أول تشغيل،
# أو محلياً بـ `make db-init`. القيم من البيئة، ولا كلمة مرور مكتوبة هنا.
#   APP_DB, APP_OWNER_USER, APP_OWNER_PASSWORD, APP_RW_USER, APP_RW_PASSWORD
set -eu
: "${APP_DB:?}" "${APP_OWNER_USER:?}" "${APP_OWNER_PASSWORD:?}" "${APP_RW_USER:?}" "${APP_RW_PASSWORD:?}"

psql -v ON_ERROR_STOP=1 \
  -v owner="$APP_OWNER_USER" -v owner_pw="$APP_OWNER_PASSWORD" \
  -v rw="$APP_RW_USER" -v rw_pw="$APP_RW_PASSWORD" -v db="$APP_DB" \
  --dbname "${POSTGRES_DB:-postgres}" <<'SQL'
SELECT format('CREATE ROLE %I LOGIN PASSWORD %L', :'owner', :'owner_pw')
 WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = :'owner') \gexec
SELECT format('CREATE ROLE %I LOGIN PASSWORD %L', :'rw', :'rw_pw')
 WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = :'rw') \gexec
-- المالك ينشئ قاعدة الاختبار ويشغّل الترحيلات. دور التشغيل لا ينشئ شيئاً.
SELECT format('ALTER ROLE %I CREATEDB', :'owner') \gexec
SELECT format('ALTER ROLE %I NOCREATEDB NOCREATEROLE', :'rw') \gexec
SELECT format('CREATE DATABASE %I OWNER %I', :'db', :'owner')
 WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = :'db') \gexec
SQL

psql -v ON_ERROR_STOP=1 -v rw="$APP_RW_USER" -v owner="$APP_OWNER_USER" --dbname "$APP_DB" <<'SQL'
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
SELECT format('ALTER SCHEMA public OWNER TO %I', :'owner') \gexec
SELECT format('GRANT USAGE ON SCHEMA public TO %I', :'rw') \gexec
SQL
