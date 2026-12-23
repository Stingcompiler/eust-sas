"""الجرد كما سُجّل (القسم 11): لا يُعدَّل ولا يُحذف، والتصحيح بجرد جديد."""

from django.db import migrations

FORWARD = """
CREATE FUNCTION custody_guard_count() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'الجرد لا يُعدَّل ولا يُحذف. سجّل جرداً جديداً.'
        USING ERRCODE = 'insufficient_privilege';
END;
$$;
CREATE TRIGGER custody_custodycount_guard
BEFORE UPDATE OR DELETE ON custody_custodycount
FOR EACH ROW EXECUTE FUNCTION custody_guard_count();
"""

BACKWARD = """
DROP TRIGGER custody_custodycount_guard ON custody_custodycount;
DROP FUNCTION custody_guard_count();
"""


class Migration(migrations.Migration):
    dependencies = [("custody", "0001_initial")]

    operations = [migrations.RunSQL(FORWARD, BACKWARD)]
