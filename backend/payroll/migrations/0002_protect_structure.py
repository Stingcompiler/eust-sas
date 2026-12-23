"""تاريخ الهيكل محفوظ (القسم 4.7، R30): سطره يُنهى مرة ولا يُعدَّل ولا يُحذف، والقرار ثابت."""

from django.db import migrations

FORWARD = """
CREATE FUNCTION payroll_guard_structure_line() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'UPDATE' AND OLD.effective_to IS NULL AND NEW.effective_to IS NOT NULL
       AND (to_jsonb(NEW) - 'effective_to' - 'ended_by_id')
           = (to_jsonb(OLD) - 'effective_to' - 'ended_by_id') THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'سطر الهيكل الراتبي لا يُعدَّل ولا يُحذف. التغيير بقرار ينهيه وينشئ غيره.'
        USING ERRCODE = 'insufficient_privilege';
END;
$$;
CREATE TRIGGER payroll_structureline_guard
BEFORE UPDATE OR DELETE ON payroll_structureline
FOR EACH ROW EXECUTE FUNCTION payroll_guard_structure_line();

CREATE FUNCTION payroll_guard_structure_change() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'قرار الهيكل الراتبي لا يُعدَّل ولا يُحذف. التغيير بقرار جديد.'
        USING ERRCODE = 'insufficient_privilege';
END;
$$;
CREATE TRIGGER payroll_structurechange_guard
BEFORE UPDATE OR DELETE ON payroll_structurechange
FOR EACH ROW EXECUTE FUNCTION payroll_guard_structure_change();
"""

BACKWARD = """
DROP TRIGGER payroll_structurechange_guard ON payroll_structurechange;
DROP FUNCTION payroll_guard_structure_change();
DROP TRIGGER payroll_structureline_guard ON payroll_structureline;
DROP FUNCTION payroll_guard_structure_line();
"""


class Migration(migrations.Migration):
    dependencies = [("payroll", "0001_initial")]

    operations = [migrations.RunSQL(FORWARD, BACKWARD)]
