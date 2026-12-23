#!/bin/sh
# يكتب إعداد nginx من متغيرات البيئة قبل أن يبدأ (صورة nginx، ‏/docker-entrypoint.d).
#   SITE_DOMAIN    اسم النطاق، بلا https:// ولا منفذ
#   ACME_CONTACT   بريد تُرسل إليه تنبيهات الشهادة
#   ACME_DIRECTORY عنوان جهة الإصدار. الافتراضي Let's Encrypt
#   MAX_UPLOAD_MB  حد المرفق، كما في الخلفية
#   SITE_TLS=off   للتجربة على الجهاز وحده (compose.dev.yml)
#   SITE_TLS=proxy خلف خادم ويب آخر على الجهاز نفسه يحمل الشهادة (compose.proxy.yml)
# المجلدان الأخيران للاختبار: site.sh [templates-dir] [nginx-dir]
set -eu
TEMPLATES=${1:-/etc/nginx/site}
DEST=${2:-/etc/nginx}
: "${SITE_DOMAIN:?اضبط SITE_DOMAIN في .env}"
ACME_DIRECTORY=${ACME_DIRECTORY:-https://acme-v02.api.letsencrypt.org/directory}
MAX_UPLOAD_MB=${MAX_UPLOAD_MB:-10}

# القيم تدخل ملف إعداد: لا يُقبل فيها ما ينهي سطراً أو يفتح آخر.
reject() { echo "قيمة غير مقبولة في $1" >&2; exit 1; }
case "$SITE_DOMAIN" in *[!A-Za-z0-9.-]*) reject SITE_DOMAIN ;; esac
case "$ACME_DIRECTORY" in https://*) ;; *) reject ACME_DIRECTORY ;; esac
case "$ACME_DIRECTORY" in *[!A-Za-z0-9.:/_-]*) reject ACME_DIRECTORY ;; esac
case "$MAX_UPLOAD_MB" in ''|*[!0-9]*) reject MAX_UPLOAD_MB ;; esac

# ما تعرف به الخلفية أن الطلب جاء على HTTPS. خلف خادم أمامي: هو وحده من يصل، وكل ما يمرره HTTPS.
PROTO='$scheme'
case "${SITE_TLS:-on}" in
  off)
    MAIN=plain.conf.template LISTEN=80 NAME=_ TLS= ;;
  proxy)
    MAIN=proxy.conf.template LISTEN=80 NAME=$SITE_DOMAIN TLS= PROTO=https ;;
  on)
    : "${ACME_CONTACT:?اضبط ACME_CONTACT في .env}"
    case "$ACME_CONTACT" in *[!A-Za-z0-9.@_+-]*) reject ACME_CONTACT ;; *@*) ;; *) reject ACME_CONTACT ;; esac
    MAIN=production.conf.template LISTEN='443 ssl' NAME=$SITE_DOMAIN TLS="include $DEST/snippets/tls.conf;" ;;
  *) reject SITE_TLS ;;
esac

fill() {
  sed -e "s#@@SITE_DOMAIN@@#$SITE_DOMAIN#g" -e "s#@@ACME_CONTACT@@#${ACME_CONTACT:-}#g" \
      -e "s#@@ACME_DIRECTORY@@#$ACME_DIRECTORY#g" -e "s#@@LISTEN@@#$LISTEN#g" \
      -e "s#@@SERVER_NAME@@#$NAME#g" -e "s#@@TLS@@#$TLS#g" -e "s#@@ROOT@@#/usr/share/nginx/html#g" \
      -e "s#@@BACKEND@@#app_backend#g" -e "s#@@SNIPPETS@@#$DEST/snippets#g" \
      -e "s#@@MAX_UPLOAD_MB@@#$MAX_UPLOAD_MB#g" -e "s#@@FORWARDED_PROTO@@#$PROTO#g" \
      "$TEMPLATES/$1" > "$DEST/$2"
}
fill "$MAIN" nginx.conf
fill app.conf.template app.conf
