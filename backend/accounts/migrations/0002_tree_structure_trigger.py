"""بنية الشجرة في قاعدة البيانات (R17): الرمز يبدأ برمز الأب، والمستوى يليه، والنوع نوعه.

القيود على الصف الواحد (شكل الرمز بمستواه، الترحيل في الرابع وحده) في النموذج. هذا ما يحتاج صف الأب.
"""

from django.db import migrations

FORWARD = """
CREATE FUNCTION accounts_check_tree() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    up accounts_account%ROWTYPE;
BEGIN
    IF NEW.parent_id IS NULL THEN
        RETURN NEW;
    END IF;
    SELECT * INTO up FROM accounts_account WHERE id = NEW.parent_id;
    IF NEW.level <> up.level + 1
       OR left(NEW.code, length(up.code)) <> up.code
       OR NEW.type <> up.type THEN
        RAISE EXCEPTION 'رمز الحساب % ومستواه ونوعه يتبعون الأب %.', NEW.code, up.code
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER accounts_account_tree
BEFORE INSERT OR UPDATE OF code, parent_id, level, type ON accounts_account
FOR EACH ROW EXECUTE FUNCTION accounts_check_tree();
"""

BACKWARD = """
DROP TRIGGER accounts_account_tree ON accounts_account;
DROP FUNCTION accounts_check_tree();
"""


class Migration(migrations.Migration):
    dependencies = [("accounts", "0001_initial")]

    operations = [migrations.RunSQL(FORWARD, BACKWARD)]
