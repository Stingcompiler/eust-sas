"""حالة السنة لا تعود إلى الوراء (R38): المقفلة نهائياً لا تتغير، والمقفلة مبدئياً لا تُفتح.

ما تحرسه خدمة الإقفال تحرسه قاعدة البيانات أيضاً، لأي كاتب ومن أي دور (ARCHITECTURE 5).
"""

from django.db import migrations

FORWARD = """
CREATE FUNCTION closing_year_status_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.status = 'CLOSED' AND NEW.status <> 'CLOSED' THEN
        RAISE EXCEPTION 'السنة المالية % مقفلة نهائياً ولا رجعة في إقفالها (R38).', OLD.year
            USING ERRCODE = 'check_violation';
    END IF;
    IF OLD.status = 'SOFT_CLOSED' AND NEW.status = 'OPEN' THEN
        RAISE EXCEPTION 'السنة المالية % أُقفلت مبدئياً ولا تعود مفتوحة (R38).', OLD.year
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER accounts_fiscalyear_status_guard
BEFORE UPDATE OF status ON accounts_fiscalyear
FOR EACH ROW EXECUTE FUNCTION closing_year_status_guard();
"""

BACKWARD = """
DROP TRIGGER accounts_fiscalyear_status_guard ON accounts_fiscalyear;
DROP FUNCTION closing_year_status_guard();
"""


class Migration(migrations.Migration):
    dependencies = [("closing", "0001_initial"), ("accounts", "0001_initial")]

    operations = [migrations.RunSQL(FORWARD, BACKWARD)]
