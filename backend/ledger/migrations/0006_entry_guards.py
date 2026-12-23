"""ما يحرسه `post_entry()` تحرسه قاعدة البيانات أيضاً، لأي كاتب ومن أي دور (ARCHITECTURE 5).

- R1 و R53: محفّز مؤجَّل إلى تثبيت المعاملة يرفض قيداً غير متوازن أو بلا مبلغ.
- R6: السطر يُضاف في المعاملة التي أنشأت قيده وحدها. قيد ثُبّت لا يُزاد عليه سطر.
- R5 و R38: تاريخ القيد داخل فترته وسنته، وسنة مقفلة نهائياً لا تقبل قيداً. الصفان يُقفلان
  للقراءة حتى تثبيت المعاملة، فلا تُقفل السنة أو تتغير الفترة بين الفحص والتثبيت.
- R3 و R18 و R36: السطر على حساب ترحيل، بمستفيده إن لزم (عدا قيد الإقفال، R59)، وبحقلي
  العملة على حساب العملة الأجنبية وحده.
"""

from django.db import migrations

FORWARD = """
CREATE FUNCTION ledger_entry_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    period accounts_period%ROWTYPE;
    year_status text;
BEGIN
    SELECT * INTO period FROM accounts_period WHERE id = NEW.period_id FOR SHARE;
    IF period.fiscal_year_id <> NEW.fiscal_year_id
       OR NEW.date < period.start_date OR NEW.date > period.end_date THEN
        RAISE EXCEPTION 'تاريخ القيد % خارج فترته أو سنته المالية (R5).', NEW.date
            USING ERRCODE = 'check_violation';
    END IF;
    SELECT status INTO year_status FROM accounts_fiscalyear
        WHERE id = NEW.fiscal_year_id FOR SHARE;
    IF year_status = 'CLOSED' THEN
        RAISE EXCEPTION 'السنة المالية مقفلة نهائياً ولا تقبل قيداً (R38).'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER ledger_journalentry_guard
BEFORE INSERT ON ledger_journalentry
FOR EACH ROW EXECUTE FUNCTION ledger_entry_guard();

CREATE FUNCTION ledger_line_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    entry record;
    account record;
BEGIN
    SELECT date, source, txid INTO entry FROM ledger_journalentry WHERE id = NEW.entry_id;
    IF entry.txid <> txid_current() THEN
        RAISE EXCEPTION 'القيد المرحَّل لا يُضاف إليه سطر (R6).'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF NEW.date <> entry.date THEN
        RAISE EXCEPTION 'تاريخ السطر % لا يطابق تاريخ قيده %.', NEW.date, entry.date
            USING ERRCODE = 'check_violation';
    END IF;
    SELECT code, is_postable, currency, requires_payee INTO account
        FROM accounts_account WHERE id = NEW.account_id;
    IF NOT account.is_postable THEN
        RAISE EXCEPTION 'الحساب % تجميعي ولا يقبل القيود (R3).', account.code
            USING ERRCODE = 'check_violation';
    END IF;
    IF (account.currency <> '') <> (NEW.fc_amount IS NOT NULL) THEN
        RAISE EXCEPTION 'مبلغ العملة وسعرها يلزمان حساب العملة الأجنبية وحده (R36): %.', account.code
            USING ERRCODE = 'check_violation';
    END IF;
    IF account.requires_payee AND NEW.payee_id IS NULL AND entry.source <> 'CLOSING' THEN
        RAISE EXCEPTION 'الحساب % يلزمه مستفيد في كل سطر (R18).', account.code
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER ledger_journalline_guard
BEFORE INSERT ON ledger_journalline
FOR EACH ROW EXECUTE FUNCTION ledger_line_guard();

CREATE FUNCTION ledger_entry_balanced() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    total_debit numeric;
    total_credit numeric;
BEGIN
    SELECT COALESCE(SUM(debit), 0), COALESCE(SUM(credit), 0) INTO total_debit, total_credit
        FROM ledger_journalline WHERE entry_id = NEW.id;
    IF total_debit <> total_credit THEN
        RAISE EXCEPTION 'القيد % غير متوازن: مدينه % ودائنه % (R1).',
            NEW.number, total_debit, total_credit
            USING ERRCODE = 'check_violation';
    END IF;
    IF total_debit = 0 THEN
        RAISE EXCEPTION 'القيد % بلا مبلغ (R53).', NEW.number
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NULL;
END;
$$;
CREATE CONSTRAINT TRIGGER ledger_journalentry_balanced
AFTER INSERT ON ledger_journalentry
DEFERRABLE INITIALLY DEFERRED
FOR EACH ROW EXECUTE FUNCTION ledger_entry_balanced();
"""

BACKWARD = """
DROP TRIGGER ledger_journalentry_balanced ON ledger_journalentry;
DROP FUNCTION ledger_entry_balanced();
DROP TRIGGER ledger_journalline_guard ON ledger_journalline;
DROP FUNCTION ledger_line_guard();
DROP TRIGGER ledger_journalentry_guard ON ledger_journalentry;
DROP FUNCTION ledger_entry_guard();
"""


class Migration(migrations.Migration):
    dependencies = [("ledger", "0005_entry_engine")]

    operations = [migrations.RunSQL(FORWARD, BACKWARD)]
