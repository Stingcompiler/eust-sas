"""ما تضيفه مطابقة البنك إلى مسار السند (`vouchers.extensions`، القسم 14.1).

العمولة البنكية تُسجَّل من كشف شهر بعينه: تُربط بمطابقته، بتاريخها في الكشف، وسطرها على البنك
يُعلَّم ظاهراً في تلك المطابقة عند ترحيله. مطابقة معتمدة تُربط بها عمولة تعود مسودة بترحيلها (R51).
"""

from banking import services
from vouchers import extensions
from vouchers.models import VoucherType
from vouchers.rules import Problem


class BankingExtension(extensions.Extension):
    def problems(self, draft):
        if draft.type != VoucherType.BANK_CHARGE:
            return []
        rec = draft.reconciliation
        if rec is None:
            return [
                Problem(
                    "RECONCILIATION_REQUIRED",
                    "اربط العمولة بمطابقة الشهر الذي ظهرت في كشفه.",
                    "reconciliation",
                    incomplete=True,
                )
            ]
        found = []
        cash = draft.cash_account
        if cash is not None and rec.account_id != cash.pk:
            found.append(
                Problem(
                    "RECONCILIATION_ACCOUNT_MISMATCH",
                    "المطابقة لحساب بنك غير الحساب الذي خصم العمولة.",
                    "reconciliation",
                )
            )
        date, period = draft.effective_date, rec.period
        if date is not None and not period.start_date <= date <= period.end_date:
            found.append(
                Problem(
                    "RECONCILIATION_DATE_MISMATCH",
                    f"تاريخ العمولة خارج شهر المطابقة {services.month_label(period)}.",
                    "effective_date",
                )
            )
        return found

    def posted(self, voucher):
        if voucher.type != VoucherType.BANK_CHARGE or voucher.reconciliation_id is None:
            return
        line = voucher.journal_entry.lines.filter(account=voucher.cash_account).first()
        if line is not None:
            services.clear_line(voucher.reconciliation, line)


extensions.register(BankingExtension())
