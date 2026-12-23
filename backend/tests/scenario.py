"""السيناريو المرجعي (ملحق أمر العمل). يُبنى تراكمياً: كل مرحلة تضيف خطوتها وتتحقق منها.

الأرقام افتراضية للاختبارات وحدها. أرقام السندات في الملحق تسميات، والترقيم الفعلي يبدأ من 1.
"""

import datetime
from decimal import Decimal

from accounts import fiscal_service
from accounts.models import Account
from core import time
from vouchers import opening, services
from vouchers.models import Voucher, VoucherType


def go_live(people) -> datetime.date:
    """تاريخ بدء التشغيل في الشهر الأخير من السنة: كل حركات السيناريو في شهر واحد (R41)."""
    start = time.today().replace(month=12, day=1)
    fiscal_service.set_go_live(people.fm, start)
    return start


def _account(code: str) -> int:
    return Account.objects.get(code=code).pk


def opening_entry(people) -> Voucher:
    """الافتتاح: 11104 بـ 50,000,000 و11101 بـ 2,000,000 مقابل 31101 بـ 52,000,000."""
    voucher = opening.save(
        people.fm,
        [
            {"account": _account("11104"), "amount": Decimal("50000000")},
            {"account": _account("11101"), "amount": Decimal("2000000")},
        ],
    )
    voucher = services.submit(people.fm, voucher.pk)
    return services.confirm(people.auditor, voucher.pk, version=voucher.version)


def budget(people):
    """الخطوة ج (المرحلة 6): موازنة معتمدة بسقوف واسعة لكل البنود، وسقف الاحتياط صفر.

    بعد الافتتاح وقبل أي سند صرف (R45). احتياط صفر لا يولّد قيد تخصيص (R53).
    """
    from tests.budgets.helpers import approved_budget

    return approved_budget(people)


def step_a(people) -> Voucher:
    """الخطوة أ (المرحلة 4): قبض 41، رسوم دراسية 2,000,000 إيداعاً بنكياً يؤكده المدير المالي."""
    voucher = services.create_voucher(
        people.revenue,
        {
            "type": VoucherType.RECEIPT,
            "description": "رسوم دراسية مودعة في البنك",
            "cash_account": _account("11104"),
            "payment_method": "TRANSFER",
            "effective_date": time.today(),
            "lines": [{"account": _account("41101"), "amount": Decimal("2000000")}],
        },
    )
    voucher = services.submit(people.revenue, voucher.pk)
    return services.confirm(people.fm, voucher.pk, version=voucher.version)


def _paid(people, lines, *, cash: str, method: str, description: str, attached: bool) -> Voucher:
    """سند صرف يمر محطاته السبع ثم يصرفه أمين الخزينة."""
    from tests.vouchers import flow

    voucher = flow.draft_payment(
        people.clerk, lines, cash=cash, method=method, description=description, attached=attached
    )
    voucher = flow.advance(people, services.submit(people.clerk, voucher.pk))
    return services.pay(people.treasurer, voucher.pk, version=voucher.version)


def step_b(people) -> tuple[Voucher, Voucher, Voucher]:
    """الخطوة ب (المرحلة 5): حافز 300,000 نقداً، مطبوعات 500,000 بشيك، توريد الدمغة 2."""
    from tests.vouchers.flow import payee, row

    person = payee(people.clerk, "موظف الحافز", "STAFF")
    incentive = _paid(
        people,
        [row("52201", 300000, payee=person)],
        cash="11101",
        method="CASH",
        description="حافز لموظف",
        attached=True,
    )
    prints = _paid(
        people,
        [row("54201", 500000)],
        cash="11104",
        method="CHEQUE",
        description="مطبوعات",
        attached=True,
    )
    remittance = _paid(
        people,
        [row("21105", 2)],
        cash="11104",
        method="TRANSFER",
        description="توريد الدمغة",
        attached=False,
    )
    return incentive, prints, remittance


def step_d(people) -> Voucher:
    """الخطوة د (المرحلة 7): صرف 155، كشف الشهر بمثال القسم 10.5 بلا سلفة، من بنك فيصل."""
    from tests.payroll import helpers

    helpers.ahmed_and_sara(people)
    return helpers.paid_run(people, helpers.month()).voucher


STATEMENT_BALANCE = Decimal("51877300")


def step_e(people):
    """الخطوة هـ (المرحلة 9): مطابقة بنك فيصل لآخر شهر في السنة. تُعتمد من آخر يوم فيه.

    يعيد (المطابقة، سند القبض 42، سند العمولة 156، سطر الشيك المعلَّق).
    """
    from banking import services as banking
    from tests.banking import helpers
    from tests.vouchers import flow

    today = time.today()
    rec = helpers.open_month(people, "11104", today.month)
    # إيداع رسوم ظهر في الكشف ولم يُسجَّل، وعمولة خصمها البنك.
    deposit = flow.receipt(people, [flow.row("41101", 100000)], cash="11104", effective_date=today)
    charge = helpers.charge(people, rec, 5500, today)
    cheque = helpers.bank_lines("11104").get(credit=Decimal("500000"))
    shown = [line for line in banking.standing(rec).lines if line.pk != cheque.pk]
    rec = helpers.fill(people, rec, STATEMENT_BALANCE, shown)
    return rec, deposit, charge, cheque
