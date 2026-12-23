# صورة الخلفية والعامل (ARCHITECTURE 1). الاعتماديات من uv.lock بالإصدارات المثبّتة.
FROM python:3.14-slim-trixie AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
# النسخ الاحتياطي: عميل PostgreSQL بإصدار الخادم نفسه (compose.yml)، من مستودع PostgreSQL الرسمي،
# لأن نسخة يأخذها عميل أحدث قد لا يقبلها خادم أقدم. و restic للتشفير والنقل.
# قراءة المستندات محلياً (القسم 19.3): tesseract بالعربية، و poppler لصفحات PDF.
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates postgresql-common \
 && /usr/share/postgresql-common/pgdg/apt.postgresql.org.sh -y \
 && apt-get install -y --no-install-recommends postgresql-client-16 restic \
      tesseract-ocr tesseract-ocr-ara tesseract-ocr-eng poppler-utils \
 && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:0.12.15 /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev --no-install-project
COPY . .
ARG BUILD_ID=dev
ENV BUILD_ID=${BUILD_ID} PATH="/app/.venv/bin:${PATH}"
RUN useradd --system --uid 10001 app \
 && mkdir -p /data/files /data/backups && chown app /data/files /data/backups && chmod 700 /data/files /data/backups
USER app
EXPOSE 8000
# لا ترحيل هنا: دور المالك لا يصل إلى الخدمات العاملة (compose.yml، خدمة maintenance).
# والتشغيل بدور أقوى من دور التشغيل يُرفض قبل أن يبدأ gunicorn (D45، R63).
CMD ["sh", "-c", "python manage.py check_runtime_role && exec gunicorn config.wsgi -b 0.0.0.0:8000 -w 3 --access-logfile - --error-logfile -"]
