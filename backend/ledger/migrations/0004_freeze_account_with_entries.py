"""R13 في قاعدة البيانات: حساب عليه قيود لا يتغير رمزه ولا نوعه ولا طبيعته ولا عملته.

الحذف يمنعه المفتاح الخارجي من سطر القيد.
"""

from django.db import migrations

FORWARD = """
CREATE FUNCTION accounts_freeze_with_entries() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF (NEW.code, NEW.type, NEW.normal_balance, NEW.currency)
       IS DISTINCT FROM (OLD.code, OLD.type, OLD.normal_balance, OLD.currency)
       AND EXISTS (SELECT 1 FROM ledger_journalline WHERE account_id = OLD.id) THEN
        RAISE EXCEPTION 'الحساب % عليه قيود: لا يتغير رمزه ولا نوعه ولا طبيعته ولا عملته.', OLD.code
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER accounts_account_freeze
BEFORE UPDATE ON accounts_account
FOR EACH ROW EXECUTE FUNCTION accounts_freeze_with_entries();
"""

BACKWARD = """
DROP TRIGGER accounts_account_freeze ON accounts_account;
DROP FUNCTION accounts_freeze_with_entries();
"""


class Migration(migrations.Migration):
    dependencies = [("ledger", "0003_line_account"), ("accounts", "0002_tree_structure_trigger")]

    operations = [migrations.RunSQL(FORWARD, BACKWARD)]
