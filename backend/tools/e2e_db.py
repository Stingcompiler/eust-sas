"""قاعدة بيانات اختبارات المتصفح: تُنشأ فارغة قبل كل تشغيل (TOOLING 6).

اختبارات المرحلة 1 تنشئ العميد من معالج الإعداد وتسند أدواراً فردية، فلا تعمل على قاعدة التطوير
ولا تترك فيها شيئاً. الاستعمال: python -m tools.e2e_db <DATABASE_OWNER_URL> — يطبع اسم القاعدة.
"""

import sys
from urllib.parse import unquote, urlparse

import psycopg
from psycopg import sql


def recreate(owner_url: str) -> str:
    parsed = urlparse(owner_url)
    name = parsed.path.lstrip("/")
    if not name.endswith("_e2e"):
        raise SystemExit("اسم قاعدة اختبارات المتصفح يجب أن ينتهي بـ _e2e.")
    with psycopg.connect(
        dbname="postgres",
        user=unquote(parsed.username or ""),
        password=unquote(parsed.password or ""),
        host=parsed.hostname,
        port=parsed.port,
        autocommit=True,
    ) as admin:
        admin.execute(
            sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
        )
        admin.execute(
            sql.SQL("CREATE DATABASE {} OWNER {}").format(
                sql.Identifier(name), sql.Identifier(unquote(parsed.username or ""))
            )
        )
    return name


if __name__ == "__main__":
    print(recreate(sys.argv[1]))
