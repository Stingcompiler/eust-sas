"""نسخة القاعدة لا تُعدَّل بعد حفظها (القسم 4.6): تُنهى بتاريخ وحده، ولا يُحذف إلا آخر نسخة مؤرخة.

ما أشار إليه سطر سند لا يُحذف بقيد المرجع نفسه. والشرائح لا تُعدَّل، وتُحذف مع نسختها وحدها.
"""

from django.db import migrations

FORWARD = """
CREATE FUNCTION deductions_guard_rule() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF OLD.effective_from IS NULL OR OLD.effective_to IS NOT NULL THEN
            RAISE EXCEPTION 'نسخة القاعدة % لا تُحذف.', OLD.code
                USING ERRCODE = 'insufficient_privilege';
        END IF;
        RETURN OLD;
    END IF;
    IF (to_jsonb(NEW) - 'effective_to' - 'updated_at')
       IS DISTINCT FROM (to_jsonb(OLD) - 'effective_to' - 'updated_at') THEN
        RAISE EXCEPTION 'نسخة القاعدة % لا تُعدَّل. التغيير نسخة جديدة بتاريخ سريان.', OLD.code
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER deductions_deductionrule_guard
BEFORE UPDATE OR DELETE ON deductions_deductionrule
FOR EACH ROW EXECUTE FUNCTION deductions_guard_rule();

CREATE FUNCTION deductions_guard_bracket() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    up deductions_deductionrule%ROWTYPE;
BEGIN
    IF TG_OP = 'DELETE' THEN
        SELECT * INTO up FROM deductions_deductionrule WHERE id = OLD.rule_id;
        IF NOT FOUND OR (up.effective_from IS NOT NULL AND up.effective_to IS NULL) THEN
            RETURN OLD;
        END IF;
    END IF;
    RAISE EXCEPTION 'شرائح نسخة محفوظة لا تُعدَّل ولا تُحذف. التغيير نسخة جديدة.'
        USING ERRCODE = 'insufficient_privilege';
END;
$$;
CREATE TRIGGER deductions_taxbracket_guard
BEFORE UPDATE OR DELETE ON deductions_taxbracket
FOR EACH ROW EXECUTE FUNCTION deductions_guard_bracket();
"""

BACKWARD = """
DROP TRIGGER deductions_taxbracket_guard ON deductions_taxbracket;
DROP FUNCTION deductions_guard_bracket();
DROP TRIGGER deductions_deductionrule_guard ON deductions_deductionrule;
DROP FUNCTION deductions_guard_rule();
"""


class Migration(migrations.Migration):
    dependencies = [("deductions", "0001_initial")]

    operations = [migrations.RunSQL(FORWARD, BACKWARD)]
