# صورة nginx: تبني الواجهة وعامل الخدمة ثم تقدّم out/ (ARCHITECTURE 2، 2.1). Node في مرحلة البناء وحدها.
# سياق البناء جذر المستودع: docker build -f frontend/Dockerfile .
FROM node:26-slim AS build
RUN npm install --global pnpm@12.4.2
WORKDIR /repo/frontend
COPY frontend/package.json frontend/pnpm-lock.yaml frontend/pnpm-workspace.yaml ./
RUN pnpm install --frozen-lockfile
COPY design /repo/design
COPY frontend /repo/frontend
ARG BUILD_ID=dev
ARG PWA_NAME
ARG PWA_SHORT_NAME
ENV BUILD_ID=${BUILD_ID} PWA_NAME=${PWA_NAME} PWA_SHORT_NAME=${PWA_SHORT_NAME} NEXT_TELEMETRY_DISABLED=1
RUN node scripts/sync-tokens.mjs --check && pnpm build \
 && node scripts/security-headers.mjs /render/snippets out

# النسخة الكاملة لا slim: فيها وحدة ACME الرسمية (الشهادة وتجديدها).
FROM nginx:1.31-alpine
COPY --from=build /repo/frontend/out /usr/share/nginx/html
COPY --from=build /render/snippets/ /etc/nginx/snippets/
COPY deploy/nginx/tls.conf /etc/nginx/snippets/tls.conf
COPY deploy/nginx/*.conf.template /etc/nginx/site/
COPY deploy/nginx/site.sh /docker-entrypoint.d/40-site.sh
RUN rm -f /etc/nginx/conf.d/default.conf \
 && mkdir -p /var/cache/nginx/acme && chown nginx:nginx /var/cache/nginx/acme && chmod 700 /var/cache/nginx/acme \
 # إعداد لا يقبله nginx يُفشل بناء الصورة، لا تشغيلها على الخادم.
 && SITE_DOMAIN=example.test SITE_TLS=proxy /docker-entrypoint.d/40-site.sh && nginx -t \
 && SITE_DOMAIN=example.test ACME_CONTACT=admin@example.test /docker-entrypoint.d/40-site.sh \
 && nginx -t && rm -f /etc/nginx/app.conf
EXPOSE 80 443
