"""كشف المرتبات: توليده وقيده والمطابقة (القسم 10، R28، R29، R44، R54)."""

import datetime
from decimal import Decimal

import pytest

from budgets.models import CommitmentStatus
from core import time
from core.models import AuditLog, FinancialPolicy
from ledger import balances
from payroll import compute, matching, present, records, runs, sources
from payroll.models import (
    AdjustmentKind,
    Employee,
    OvertimeOrder,
    OvertimeStatus,
    PayrollAdjustment,
    PayrollItem,
    PayrollRun,
    SalaryComponent,
    SourceType,
)
from tests.factories import account
from tests.payroll.helpers import (
    change,
    document,
    give_advance,
    hire,
    month,
    nets,
    new_run,
    paid_run,
    ready,
    settle_cash,
    submitted_run,
)
from tests.vouchers.flow import (
    advance,
    entry_lines,
    journal_body,
    payment_body,
    receipt_body,
    refused,
    revise,
    row,
)
from vouchers import rules, services
from vouchers.models import JournalPurpose, Voucher, VoucherStatus, VoucherType
from workflow.paths import Station

D = Decimal
pytestmark = pytest.mark.usefixtures("invariants_hold")


def _entry(voucher) -> list[tuple]:
    return sorted((code, debit, credit) for code, debit, credit, _ in entry_lines(voucher))


def _policy(**values) -> None:
    FinancialPolicy.load()
    FinancialPolicy.objects.update(**values)


def _absence(people, employee, amount, days=1, on=None):
    return records.record_absence(
        people.payroll,
        employee=employee.pk,
        month=on or month(),
        days=days,
        amount=D(amount),
        attachment=document(people.payroll),
    )


def _overtime(people, employee, amount, on=None):
    return records.record_overtime(
        people.payroll,
        employee=employee.pk,
        month=on or month(),
        order_ref="أمر عمل إضافي",
        amount=D(amount),
        attachment=document(people.payroll),
    )


def _adjust(people, employee, kind, amount, on=None):
    return records.record_adjustment(
        people.payroll,
        employee=employee.pk,
        month=on or month(),
        kind=kind,
        amount=D(amount),
        reason="سبب التسوية مكتوب",
        attachment=document(people.payroll),
    )


def _person(run, employee) -> compute.EmployeePay:
    pay = compute.pay_of(run, time.today(), stored=False)
    return next(p for p in pay.employees if p.line.employee_id == employee.pk)


# ---------- مثال القسم 10.5 ----------


def test_example_10_5_without_an_advance(pair):
    run = submitted_run(pair)
    assert nets(run) == {"أحمد عثمان": D("141999"), "سارة الطيب": D("75199")}
    voucher = run.voucher
    assert voucher.deductions_total == D("12802")
    assert (voucher.gross_total, voucher.net_total) == (D("230000"), D("217198"))
    voucher = ready(pair, run)
    voucher = services.pay(pair.treasurer, voucher.pk, version=voucher.version)
    assert _entry(voucher) == [
        ("11104", D("0"), D("217198")),
        ("21103", D("0"), D("40000")),
        ("21105", D("0"), D("2")),
        ("52101", D("160000"), D("0")),
        ("52102", D("70000"), D("0")),
        ("52104", D("27200"), D("0")),
    ]
    assert {row.status for row in voucher.commitments.all()} == {CommitmentStatus.CONSUMED}


def test_example_10_5_with_an_installment_of_20000(pair):
    loan = give_advance(pair, pair.ahmed, 20000, 1)
    run = submitted_run(pair)
    assert nets(run) == {"أحمد عثمان": D("121999"), "سارة الطيب": D("75199")}
    detail = present.run_detail(pair.payroll, run)
    # القسط ينقص الصافي ولا يمس الإجمالي: لا فرق غير مفسَّر في أي من المستويين.
    ahmed = next(p for p in detail["employees"] if p["employee"]["id"] == pair.ahmed.pk)
    assert (ahmed["gross"], ahmed["structure_total"]) == (D("150000"), D("150000"))
    for person in detail["employees"]:
        assert (person["unexplained_gross"], person["unexplained_net"]) == (D("0"), D("0"))
        assert not person["has_unexplained"]
    voucher = ready(pair, run)
    voucher = services.pay(pair.treasurer, voucher.pk, version=voucher.version)
    assert _entry(voucher) == [
        ("11104", D("0"), D("197198")),
        ("11301", D("0"), D("20000")),
        ("21103", D("0"), D("40000")),
        ("21105", D("0"), D("2")),
        ("52101", D("160000"), D("0")),
        ("52102", D("70000"), D("0")),
        ("52104", D("27200"), D("0")),
    ]
    assert ("11301", D("0"), D("20000"), pair.ahmed.payee_id) in entry_lines(voucher)
    assert balances.balance(account("11301"), payee=pair.ahmed.payee) == D("0")
    loan.refresh_from_db()
    assert loan.status == "SETTLED"


def test_run_passes_the_seven_stations_and_takes_the_payment_series(pair):
    run = new_run(pair)
    voucher = run.voucher
    assert (voucher.type, voucher.status, voucher.number) == ("PAYROLL", "DRAFT", None)
    voucher = services.submit(pair.payroll, voucher.pk)
    assert services.current_snapshot(voucher)["route"] == [
        Station.PREPARER,
        Station.VICE_DEAN_1,
        Station.DEAN,
        Station.VICE_DEAN_2,
        Station.FINANCE_MANAGER,
        Station.INTERNAL_AUDITOR,
        Station.TREASURER,
    ]
    voucher = ready(pair, run)
    voucher = services.pay(pair.treasurer, voucher.pk, version=voucher.version)
    assert (voucher.number, voucher.payment_order_no) == (1, 1)
    # ما وقّعت عليه المحطات محفوظ بتفصيل كل موظف، بمبالغ نصية (R48).
    kept = services.current_snapshot(voucher)["payroll"]["employees"]
    assert [person["net"] for person in kept] == ["141999.00", "75199.00"]
    assert run.lines.count() == 2


def test_one_run_per_month_and_none_for_a_future_month(pair):
    run = new_run(pair)
    on = month()
    with refused("PAYROLL_RUN_EXISTS", 409) as caught:
        runs.create_run(pair.payroll, year=on.year, month=on.month)
    assert caught.value.details["run"] == run.pk
    ahead = month(1)
    with refused("MONTH_FUTURE"):
        runs.create_run(pair.payroll, year=ahead.year, month=ahead.month)
    with refused("MONTH_BEFORE_START"):
        runs.create_run(pair.payroll, year=on.year - 1, month=12)
    for user in (pair.clerk, pair.vice, pair.fm, pair.admin, pair.viewer):
        with refused("PERMISSION_DENIED", 403):
            runs.create_run(user, year=on.year, month=on.month)


def test_run_without_any_structure_is_refused(office):
    hire(office, "بلا هيكل")
    on = month()
    with refused("PAYROLL_NO_STRUCTURE", 409):
        runs.create_run(office.payroll, year=on.year, month=on.month)
    assert not PayrollRun.objects.exists()


def test_only_active_employees_with_a_structure_enter_and_the_rest_are_shown(pair):
    idle = hire(pair, "بلا هيكل")
    run = new_run(pair)
    detail = present.run_detail(pair.payroll, run)
    assert {p["employee"]["id"] for p in detail["employees"]} == {pair.ahmed.pk, pair.sara.pk}
    assert [row["id"] for row in detail["left_out"]] == [idle.pk]


def test_cancelled_run_frees_its_month(pair):
    run = submitted_run(pair)
    services.cancel(pair.payroll, run.voucher_id, reason="خطأ في الشهر المختار")
    run.refresh_from_db()
    assert not run.is_open
    again = new_run(pair)
    assert again.pk != run.pk
    # الملغى يبقى بتفصيله.
    assert run.lines.count() == 2


def test_draft_run_is_deleted_with_its_voucher(pair):
    run = new_run(pair)
    services.delete_draft(pair.payroll, run.voucher_id)
    assert not PayrollRun.objects.exists()
    assert not Voucher.objects.filter(type=VoucherType.PAYROLL).exists()
    new_run(pair)


# ---------- R28 ----------


def test_R28_insurance_base_is_the_flagged_components_only(pair):
    Employee.objects.filter(pk=pair.sara.pk).update(family_status="MARRIED")
    change(pair, pair.sara, SOCIAL_ALLOWANCE=5000)
    SalaryComponent.objects.filter(code="ALLOWANCE").update(in_insurance_base=False)
    SalaryComponent.objects.filter(code__in=("BASIC", "SOCIAL_ALLOWANCE")).update(
        in_insurance_base=True
    )
    _overtime(pair, pair.sara, 3000)
    _adjust(pair, pair.sara, AdjustmentKind.ADDITION, 2000)
    run = new_run(pair)
    sara = _person(run, pair.sara)
    shares = {row.rule.code: (row.base, row.amount) for row in sara.statutory}
    # البدل غير معلَّم، والعمل الإضافي والإضافة بلا مكوّن: خارج الوعاء.
    assert shares["SOC_INS_EMPLOYEE"] == (D("65000"), D("5200"))
    assert shares["SOC_INS_COLLEGE"] == (D("65000"), D("11050"))
    assert sara.gross == D("90000")


@pytest.mark.parametrize(("policy", "base"), [("STRUCTURE", D("60000")), ("ACTUAL", D("50000"))])
def test_absence_reduces_the_gross_and_the_policy_sets_the_insurance_base(pair, policy, base):
    _policy(insurance_base_on_absence=policy)
    _absence(pair, pair.sara, 10000, days=4)
    run = submitted_run(pair)
    sara = _person(run, pair.sara)
    assert (sara.gross, sara.line.structure_total) == (D("70000"), D("80000"))
    insured = next(r for r in sara.statutory if r.rule.code == "SOC_INS_EMPLOYEE")
    assert insured.base == base
    voucher = ready(pair, run)
    voucher = services.pay(pair.treasurer, voucher.pk, version=voucher.version)
    # الغياب يقلل مصروف المرتبات.
    assert ("52101", D("150000"), D("0")) in _entry(voucher)


def test_absence_larger_than_the_salary_is_refused(pair):
    _absence(pair, pair.sara, 80001, days=30)
    on = month()
    with refused("ABSENCE_EXCEEDS_STRUCTURE", 409):
        runs.create_run(pair.payroll, year=on.year, month=on.month)


# ---------- R29 ----------


def test_R29_amount_edited_without_a_record_stops_the_internal_auditor(pair):
    run = new_run(pair)
    item = PayrollItem.objects.get(
        line__run=run, line__employee=pair.sara, component__code="ALLOWANCE"
    )
    runs.edit_item(pair.payroll, run.pk, item.pk, D("25000"))
    detail = present.run_detail(pair.payroll, run)
    sara = next(p for p in detail["employees"] if p["employee"]["id"] == pair.sara.pk)
    assert (sara["unexplained_gross"], sara["has_unexplained"]) == (D("5000"), True)
    assert detail["unexplained_count"] == 1
    # الفرق ظاهر لكل محطة، ولا يعطّل قبل المراجع.
    voucher = services.submit(pair.payroll, run.voucher_id)
    voucher = advance(pair, voucher, until=Station.INTERNAL_AUDITOR)
    with refused("PAYROLL_UNEXPLAINED", 409) as caught:
        services.approve(pair.auditor, voucher.pk, version=voucher.version)
    assert caught.value.details["employees"] == [pair.sara.pk]
    assert "سارة الطيب" in caught.value.message
    # يُرجَع، ويُسجَّل السبب إضافةً، ويُعاد توليده: لا فرق غير مفسَّر.
    services.return_voucher(
        pair.auditor, voucher.pk, reason="بدل سارة زاد بلا سجل", version=voucher.version
    )
    _adjust(pair, pair.sara, AdjustmentKind.ADDITION, 5000)
    runs.regenerate(pair.payroll, run.pk)
    voucher = services.submit(pair.payroll, run.voucher_id)
    assert voucher.version == 2
    run.voucher = voucher
    voucher = ready(pair, run)
    assert services.pay(pair.treasurer, voucher.pk, version=2).status == VoucherStatus.PAID


def test_R29_two_edits_that_cancel_out_are_both_unexplained(pair):
    run = new_run(pair)
    items = PayrollItem.objects.filter(line__run=run, line__employee=pair.sara)
    runs.edit_item(pair.payroll, run.pk, items.get(component__code="BASIC").pk, D("59000"))
    runs.edit_item(pair.payroll, run.pk, items.get(component__code="ALLOWANCE").pk, D("21000"))
    pay = compute.pay_of(run, time.today(), stored=False)
    source = sources.load(run.period)
    assert [p.line.employee_id for p in matching.unexplained(pay, source)] == [pair.sara.pk]
    # إعادة المبلغ كما وُلّد تزيل الفرق.
    runs.edit_item(pair.payroll, run.pk, items.get(component__code="BASIC").pk, D("60000"))
    runs.edit_item(pair.payroll, run.pk, items.get(component__code="ALLOWANCE").pk, D("20000"))
    pay = compute.pay_of(run, time.today(), stored=False)
    assert matching.unexplained(pay, source) == []
    assert not items.filter(original_amount__isnull=False).exists()


def test_items_from_records_and_rules_are_not_edited_by_hand(pair):
    _absence(pair, pair.sara, 1000)
    run = new_run(pair)
    rows = PayrollItem.objects.filter(line__run=run).exclude(source_type=SourceType.STRUCTURE)
    assert {row.source_type for row in rows} == {SourceType.ABSENCE, SourceType.RULE}
    for item in rows:
        with refused("PAYROLL_ITEM_LOCKED", 409):
            runs.edit_item(pair.payroll, run.pk, item.pk, D("1"))
    services.submit(pair.payroll, run.voucher_id)
    own = PayrollItem.objects.filter(line__run=run, source_type=SourceType.STRUCTURE).first()
    with refused("VOUCHER_STATE", 409):
        runs.edit_item(pair.payroll, run.pk, own.pk, D("1"))


def test_both_levels_are_explained_by_their_records(pair):
    give_advance(pair, pair.sara, 9000, 3)
    _absence(pair, pair.sara, 2000)
    _overtime(pair, pair.sara, 3000)
    _adjust(pair, pair.sara, AdjustmentKind.ADDITION, 1000)
    _adjust(pair, pair.sara, AdjustmentKind.DEDUCTION, 500)
    run = submitted_run(pair)
    detail = present.run_detail(pair.auditor, run)
    sara = next(p for p in detail["employees"] if p["employee"]["id"] == pair.sara.pk)
    # 80,000 − 2,000 + 3,000 + 1,000، ثم − تأمين 4,800 − دمغة 1 − قسط 3,000 − خصم 500.
    assert (sara["gross"], sara["net"]) == (D("82000"), D("73699"))
    assert not sara["has_unexplained"]
    assert {(v["level"], v["kind"], v["amount"]) for v in sara["variances"]} == {
        ("GROSS", "ABSENCE", D("-2000")),
        ("GROSS", "OVERTIME", D("3000")),
        ("GROSS", "ADDITION", D("1000")),
        ("NET", "STATUTORY", D("-4800")),
        ("NET", "STATUTORY", D("-1")),
        ("NET", "ADVANCE_INSTALLMENT", D("-3000")),
        ("NET", "DEDUCTION", D("-500")),
    }
    # كل فرق يُسمّى باسم بنده في الكشف، فلا يظهر استقطاعان نظاميان بلا تمييز.
    labels = {item["label"] for item in sara["items"]}
    named = [v["name"] for v in sara["variances"]]
    assert all(named) and set(named) <= labels
    assert {"التأمين الاجتماعي: حصة الموظف", "دمغة المرتب"} <= set(named)
    voucher = ready(pair, run)
    voucher = services.pay(pair.treasurer, voucher.pk, version=voucher.version)
    entry = entry_lines(voucher)
    # الأجر الإضافي على 52204 باسم صاحبه، والخصم الآخر التزام على 21106.
    assert ("52204", D("3000"), D("0"), pair.sara.payee_id) in entry
    assert ("21106", D("0"), D("500")) in _entry(voucher)
    assert OvertimeOrder.objects.get().status == OvertimeStatus.PAID
    # بعد الصرف تبقى الفروق كما كانت، وإن صار القسط مخصوماً.
    after = present.run_detail(pair.auditor, PayrollRun.objects.get(pk=run.pk))
    kept = next(p for p in after["employees"] if p["employee"]["id"] == pair.sara.pk)
    assert kept["variances"] == sara["variances"]
    assert not after["stale"]


# ---------- R44 ----------


def test_R44_payroll_only_accounts_take_lines_from_payroll_vouchers_only(pair):
    codes = ("52101", "52102", "52103", "52105")
    assert all(account(code).payroll_only for code in codes)
    # و52104 يكتبه النظام وحده بحصة الكلية.
    with refused("ACCOUNT_NOT_ALLOWED"):
        services.create_voucher(pair.clerk, payment_body([row("52104", 10)]))
    for code in codes:
        with refused("ACCOUNT_NOT_ALLOWED"):
            services.create_voucher(pair.clerk, payment_body([row(code, 10)]))
        with refused("ACCOUNT_NOT_ALLOWED"):
            services.create_voucher(pair.revenue, receipt_body([row(code, 10)]))
        with refused("ACCOUNT_NOT_ALLOWED"):
            services.create_voucher(
                pair.fm,
                journal_body(
                    JournalPurpose.YEAR_END_ADJUSTMENT,
                    [row(code, debit=5), row("54201", credit=5)],
                    effective_date=time.today(),
                ),
            )
    for kind in rules.FORM_TYPES:
        if kind != VoucherType.JOURNAL:
            assert not {a.code for a in rules.line_accounts(kind)} & set(codes)
    # ولا يُكتب كشف من نموذج السند: يولَّد من شاشته.
    with refused("PAYROLL_FROM_SCREEN", 409):
        services.create_voucher(
            pair.payroll,
            {"type": VoucherType.PAYROLL, "description": "كشف بيد", "lines": [row("52101", 5)]},
        )
    run = paid_run(pair)
    assert ("52101", D("160000"), D("0")) in _entry(run.voucher)


def test_proposed_jobs_salary_posts_to_its_own_account(office):
    hire(office, "وظيفة مقترحة", salary_account="52105", BASIC=40000, ALLOWANCE=10000)
    run = paid_run(office)
    entry = _entry(run.voucher)
    assert ("52105", D("40000"), D("0")) in entry
    assert ("52102", D("10000"), D("0")) in entry
    assert not any(code == "52101" for code, _, _ in entry)


# ---------- R54 ----------


def test_R54_negative_net_stops_the_run_from_being_sent(pair):
    late = _adjust(pair, pair.sara, AdjustmentKind.DEDUCTION, 80000)
    run = new_run(pair)
    # تُحفظ المسودة وتُرى، ولا تُرسل.
    assert nets(run)["سارة الطيب"] == D("-4801")
    with refused("NET_NEGATIVE") as caught:
        services.submit(pair.payroll, run.voucher_id)
    assert "سارة الطيب" in caught.value.message
    run.voucher.refresh_from_db()
    assert run.voucher.status == VoucherStatus.DRAFT
    # صافٍ صفر مقبول: 80,000 − 4,800 − 1.
    records.remove(PayrollAdjustment, pair.payroll, late.pk)
    _adjust(pair, pair.sara, AdjustmentKind.DEDUCTION, 75199)
    runs.regenerate(pair.payroll, run.pk)
    assert nets(run)["سارة الطيب"] == D("0")
    assert services.submit(pair.payroll, run.voucher_id).status == VoucherStatus.IN_APPROVAL


# ---------- الكشف القديم ----------


def test_structure_change_after_generation_marks_the_run_stale(pair):
    run = new_run(pair)
    assert not sources.is_stale(run)
    change(pair, pair.sara, BASIC=65000)
    run.refresh_from_db()
    assert sources.is_stale(run)
    with refused("PAYROLL_STALE", 409):
        services.submit(pair.payroll, run.voucher_id)
    runs.regenerate(pair.payroll, run.pk)
    assert not sources.is_stale(PayrollRun.objects.get(pk=run.pk))
    voucher = services.submit(pair.payroll, run.voucher_id)
    assert voucher.gross_total == D("235000")
    # تغيير يسري من الشهر القادم لا يمس كشف هذا الشهر.
    change(pair, pair.ahmed, on=month(1), BASIC=120000)
    assert not sources.is_stale(PayrollRun.objects.get(pk=run.pk))


def test_stale_run_is_refused_at_every_station_until_regenerated(pair):
    run = submitted_run(pair)
    voucher = advance(pair, run.voucher, until=Station.DEAN)
    _absence(pair, pair.sara, 1000)
    with refused("PAYROLL_STALE", 409):
        services.approve(pair.dean, voucher.pk, version=1)
    services.return_voucher(pair.dean, voucher.pk, reason="سُجّل غياب بعد التوليد", version=1)
    runs.regenerate(pair.payroll, run.pk)
    voucher = services.submit(pair.payroll, voucher.pk)
    assert (voucher.version, voucher.gross_total) == (2, D("229000"))


def test_deduction_rule_changed_before_payment_is_applied_and_reported(pair):
    """D36: الدمغة صارت 3 بعد الاعتماد، فيُعاد الكشف ولا يُصرف بصافٍ لم يعتمده أحد."""
    run = submitted_run(pair)
    voucher = ready(pair, run)
    revise(pair, "STAMP_SALARY", amount=D("3"))
    voucher = services.pay(pair.treasurer, voucher.pk, version=1)
    assert (voucher.status, voucher.version, voucher.number) == ("IN_APPROVAL", 2, None)
    assert voucher.current_station == Station.FINANCE_MANAGER
    assert voucher.net_total == D("217194")
    voucher = ready(pair, run)
    voucher = services.pay(pair.treasurer, voucher.pk, version=2)
    assert ("21105", D("0"), D("6")) in _entry(voucher)


# ---------- الشهور ----------


def test_next_month_run_takes_the_new_structure_and_keeps_the_paid_one(pair):
    first = paid_run(pair)
    change(pair, pair.sara, on=month(1), BASIC=70000)
    pair.clock.to(month(1) + datetime.timedelta(days=4))
    second = new_run(pair)
    assert second.voucher.gross_total == D("240000")
    assert second.voucher.cash_account.code == "11104"
    assert PayrollRun.objects.get(pk=first.pk).voucher.gross_total == D("230000")
    detail = present.run_detail(pair.payroll, second)
    # تغييرات الهيكل منذ آخر كشف، لكل محطات الكشف.
    assert [
        (line["employee"]["id"], line["before"], line["after"])
        for change_row in detail["structure_changes"]
        for line in change_row["lines"]
    ] == [(pair.sara.pk, D("60000"), D("70000"))]


def test_run_edits_are_audited_with_the_change(pair):
    run = new_run(pair)
    item = PayrollItem.objects.filter(line__run=run, source_type=SourceType.STRUCTURE).first()
    runs.edit_item(pair.payroll, run.pk, item.pk, D("1"))
    runs.regenerate(pair.payroll, run.pk)
    settle_cash(pair, run, "11101")
    actions = AuditLog.objects.filter(object_type="PayrollRun").values_list("action", flat=True)
    assert set(actions) == {
        "PAYROLL_GENERATED",
        "PAYROLL_RUN_UPDATED",
        "PAYROLL_ITEM_EDITED",
        "PAYROLL_REGENERATED",
    }
