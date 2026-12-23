#!/bin/sh
# يملأ قالب nginx ويضع ملفي ترويسات الأمان بجانبه.
# الاستعمال: render.sh <out-dir> <dest-dir> <listen> <backend host:port> <snippets-dir> [max-upload-mb]
set -eu
OUT_DIR=$1
DEST=$2
LISTEN=$3
BACKEND=$4
SNIPPETS=$5
MAX_UPLOAD_MB=${6:-20}
HERE=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$DEST" "$SNIPPETS"
sed -e "s#@@LISTEN@@#$LISTEN#g" -e "s#@@ROOT@@#$OUT_DIR#g" -e "s#@@BACKEND@@#$BACKEND#g" \
    -e "s#@@SNIPPETS@@#$SNIPPETS#g" -e "s#@@MAX_UPLOAD_MB@@#$MAX_UPLOAD_MB#g" \
    -e "s#@@SERVER_NAME@@#_#g" -e "s#@@TLS@@##g" -e 's#@@FORWARDED_PROTO@@#$scheme#g' \
    "$HERE/app.conf.template" > "$DEST/app.conf"
node "$HERE/../../frontend/scripts/security-headers.mjs" "$SNIPPETS" "$OUT_DIR"
