"""مسارات السندات (القسم 8.1 إلى 8.5): المحطات، فصل المهام، الإرجاع، الإنابة، والترحيل عند آخر محطة."""

import datetime
from decimal import Decimal

from core import delegation_service, time
from core.models import AuditLog, Notification
from core.roles import Role
from ledger import balances
from ledger.models import JournalEntry
from tests.factories import account
from tests.vouchers.flow import (
    advance,
    attach,
    draft_payment,
    entry_lines,
    paid_payment,
    payee,
    payment_body,
    receipt_body,
    refused,
    revise,
    row,
    submitted_payment,
    swap_roles,
)
from vouchers import present, services
from vouchers.models import Voucher, VoucherStatus, VoucherType
from workflow.models import ApprovalStep
from workflow.paths import Action, Station

DAY = datetime.timedelta(days=1)


def _steps(voucher, version=None):
    rows = ApprovalStep.objects.filter(voucher=voucher).order_by("id")
    if version is not None:
        rows = rows.filter(version=version)
    return [(step.station, step.action, step.actor.username) for step in rows]


def test_R20_payment_passes_seven_stations_with_six_users_and_reaches_books_only_at_pay(office):
    """سند الصرف: سبع محطات بستة مستخدمين، ولا رقم ولا قيد قبل `PAY`."""
    voucher = draft_payment(office.clerk, [row("54201", 1000)])
    assert (voucher.status, voucher.number, voucher.journal_entry) == ("DRAFT", None, None)

    voucher = services.submit(office.clerk, voucher.pk)
    assert (voucher.status, voucher.current_station) == ("IN_APPROVAL", Station.VICE_DEAN_1)
    order = [
        (office.vice, Station.DEAN),
        (office.dean, Station.VICE_DEAN_2),
        (office.vice, Station.FINANCE_MANAGER),
        (office.fm, Station.INTERNAL_AUDITOR),
        (office.auditor, Station.TREASURER),
    ]
    for signer, onward in order:
        voucher = services.approve(signer, voucher.pk, version=voucher.version)
        assert voucher.current_station == onward
        # R20: لا رقم ولا قيد ولا أثر في الدفاتر قبل الصرف.
        assert voucher.number is None and voucher.journal_entry is None
        assert JournalEntry.objects.count() == 0
        assert balances.balance(account("54201")) == 0
    # أمر الدفع أصدره المدير المالي، والسند جاهز للصرف بعد المراجع.
    assert (voucher.payment_order_no, voucher.payment_order_year) == (1, time.today().year)
    assert voucher.status == VoucherStatus.READY_TO_PAY

    voucher = services.pay(office.treasurer, voucher.pk, version=voucher.version)
    assert (voucher.status, voucher.number, voucher.current_station) == ("PAID", 1, "")
    assert voucher.fiscal_year.year == time.today().year
    assert voucher.effective_date == time.today()
    assert entry_lines(voucher) == [
        ("54201", Decimal("1000"), Decimal("0"), None),
        ("54210", Decimal("1"), Decimal("0"), None),
        ("11104", Decimal("0"), Decimal("1000"), None),
        ("21105", Decimal("0"), Decimal("1"), None),
    ]
    entry = voucher.journal_entry
    assert (entry.source, entry.voucher_id) == ("PAYMENT", voucher.pk)
    assert entry.lines.get(account__code="54201").voucher_line == voucher.lines.get(kind="NORMAL")
    assert balances.balance(account("54201")) == Decimal("1000")
    assert balances.balance(account("11104")) == Decimal("-1000")

    assert _steps(voucher) == [
        (Station.PREPARER, Action.SUBMIT, "clerk"),
        (Station.VICE_DEAN_1, Action.APPROVE, "vice"),
        (Station.DEAN, Action.APPROVE, "dean"),
        (Station.VICE_DEAN_2, Action.APPROVE, "vice"),
        (Station.FINANCE_MANAGER, Action.APPROVE, "fm"),
        (Station.INTERNAL_AUDITOR, Action.APPROVE, "auditor"),
        (Station.TREASURER, Action.PAY, "treasurer"),
    ]
    assert len({name for _, _, name in _steps(voucher)}) == 6
    pay_step = ApprovalStep.objects.get(voucher=voucher, action=Action.PAY)
    assert pay_step.fiscal_year == voucher.fiscal_year
    actions = list(
        AuditLog.objects.filter(object_type="Voucher", object_id=voucher.pk)
        .order_by("id")
        .values_list("action", flat=True)
    )
    assert actions == [
        "VOUCHER_CREATED",
        "VOUCHER_ATTACHMENT_ADDED",
        "VOUCHER_SUBMITTED",
        *["VOUCHER_APPROVED"] * 5,
        "VOUCHER_PAID",
    ]


def test_R9_station_belongs_to_its_role_and_out_of_turn_signature_is_refused(office):
    voucher = submitted_payment(office.clerk)
    # المحطة الأولى للوكيل: لا العميد ولا المدير المالي ولا أمين الخزينة ولا مدير النظام.
    for other in (office.dean, office.fm, office.treasurer, office.auditor, office.admin):
        with refused("PERMISSION_DENIED", 403):
            services.approve(other, voucher.pk, version=voucher.version)
    # نائب بلا إنابة مفعَّلة لا يوقّع (R10).
    with refused("DEPUTY_IDLE"):
        services.approve(office.vice_deputy, voucher.pk, version=voucher.version)
    assert _steps(voucher) == [(Station.PREPARER, Action.SUBMIT, "clerk")]


def test_R9_preparer_never_signs_a_station_of_his_voucher(office):
    """المُعدّ لا يعتمد سنده ولو صار صاحب محطة: الفحص على الشخص لا على الدور."""
    voucher = submitted_payment(office.clerk)
    swap_roles(office.clerk, office.vice)
    assert office.clerk.role == Role.VICE_DEAN
    with refused("SEGREGATION_PREPARER", 403):
        services.approve(office.clerk, voucher.pk, version=voucher.version)
    with refused("SEGREGATION_PREPARER", 403):
        services.return_voucher(
            office.clerk, voucher.pk, reason="إرجاع من المُعدّ", version=voucher.version
        )


def test_R9_user_signs_one_station_per_version_except_the_vice_dean_pair(office):
    voucher = submitted_payment(office.clerk)
    voucher = services.approve(office.vice, voucher.pk, version=voucher.version)
    # من وقّع محطة الوكيل ثم صار عميداً لا يوقّع محطة العميد في النسخة نفسها.
    swap_roles(office.vice, office.dean)
    assert office.vice.role == Role.DEAN
    with refused("SEGREGATION_REPEATED", 403) as caught:
        services.approve(office.vice, voucher.pk, version=voucher.version)
    assert caught.value.details == {"station": Station.VICE_DEAN_1}
    swap_roles(office.vice, office.dean)

    voucher = services.approve(office.dean, voucher.pk, version=voucher.version)
    # الاستثناء الوحيد: الوكيل ينفّذ محطته الثانية.
    voucher = services.approve(office.vice, voucher.pk, version=voucher.version)
    voucher = services.approve(office.fm, voucher.pk, version=voucher.version)
    # من وقّع محطة المدير المالي ثم صار مراجعاً لا يوقّع محطة المراجع، ولا يُرجع منها.
    swap_roles(office.fm, office.auditor)
    with refused("SEGREGATION_REPEATED", 403):
        services.approve(office.fm, voucher.pk, version=voucher.version)
    with refused("SEGREGATION_REPEATED", 403):
        services.return_voucher(
            office.fm, voucher.pk, reason="إرجاع ممن وقّع قبل", version=voucher.version
        )
    swap_roles(office.fm, office.auditor)
    voucher = services.approve(office.auditor, voucher.pk, version=voucher.version)
    # ومن وقّع محطة المراجع ثم صار أمين خزينة لا يصرف السند.
    swap_roles(office.auditor, office.treasurer)
    with refused("SEGREGATION_REPEATED", 403):
        services.pay(office.auditor, voucher.pk, version=voucher.version)
    swap_roles(office.auditor, office.treasurer)
    voucher = services.pay(office.treasurer, voucher.pk, version=voucher.version)
    assert voucher.status == VoucherStatus.PAID


def test_R21_return_from_fifth_station_then_resubmission_starts_from_the_first(office):
    """الإرجاع من المحطة الخامسة، وإعادة التقديم نسخة جديدة من أولها، والأولى معروضة كما اعتُمدت."""
    voucher = submitted_payment(office.clerk, [row("54201", 1000)])
    voucher = advance(office, voucher, until=Station.FINANCE_MANAGER)
    first_hash = voucher.versions.get(version=1).sha256

    # الإرجاع بسبب مكتوب، ومن صاحب المحطة وحده.
    with refused("RETURN_REASON_REQUIRED"):
        services.return_voucher(office.fm, voucher.pk, reason="  ", version=voucher.version)
    with refused("PERMISSION_DENIED", 403):
        services.return_voucher(
            office.auditor, voucher.pk, reason="المبلغ لا يطابق الفاتورة", version=1
        )
    voucher = services.return_voucher(
        office.fm, voucher.pk, reason="المبلغ لا يطابق الفاتورة", version=voucher.version
    )
    assert (voucher.status, voucher.current_station, voucher.version) == ("RETURNED", "", 1)
    assert voucher.payment_order_no is None
    assert Notification.objects.filter(user=office.clerk, kind="VOUCHER_RETURNED").count() == 1
    assert list(services.inbox(office.clerk)) == [voucher]

    # المُعدّ يصحّح ثم يعيد التقديم: نسخة ثانية من المحطة الأولى.
    services.update_voucher(office.clerk, voucher.pk, payment_body([row("54201", 800)]))
    voucher = services.submit(office.clerk, voucher.pk)
    assert (voucher.status, voucher.version) == ("IN_APPROVAL", 2)
    assert voucher.current_station == Station.VICE_DEAN_1
    # توقيعات النسخة الأولى لا تُحسب للثانية: المدير المالي لا يوافق قبل دوره.
    with refused("PERMISSION_DENIED", 403):
        services.approve(office.fm, voucher.pk, version=2)

    # النسخة الأولى معروضة كما اعتُمدت: مبلغها وتوقيعاتها وإرجاعها.
    first = present.version(voucher, 1)
    assert first["sha256"] == first_hash and first["is_current"] is False
    assert first["snapshot"]["totals"]["net"] == "1000.00"
    assert first["snapshot"]["lines"][0]["amount"] == "1000.00"
    assert first["snapshot"]["entry"][2]["credit"] == "1000.00"
    assert [(s["station"], s["action"]) for s in first["steps"]] == [
        (Station.PREPARER, Action.SUBMIT),
        (Station.VICE_DEAN_1, Action.APPROVE),
        (Station.DEAN, Action.APPROVE),
        (Station.VICE_DEAN_2, Action.APPROVE),
        (Station.FINANCE_MANAGER, Action.RETURN),
    ]
    assert first["steps"][-1]["reason"] == "المبلغ لا يطابق الفاتورة"
    second = present.version(voucher, 2)
    assert second["is_current"] is True and second["snapshot"]["totals"]["net"] == "800.00"
    assert present.version(voucher, 3) is None

    # النسخة الثانية تمر على كل المحطات بالموقّعين أنفسهم، ثم تُصرف بمبلغها.
    voucher = advance(office, voucher)
    voucher = services.pay(office.treasurer, voucher.pk, version=2)
    assert entry_lines(voucher)[2] == ("11104", Decimal("0"), Decimal("800"), None)
    assert len(_steps(voucher, 2)) == 7


def test_R21_every_station_can_return_and_a_returned_voucher_takes_no_action(office):
    for station in (Station.VICE_DEAN_1, Station.INTERNAL_AUDITOR, Station.TREASURER):
        voucher = advance(office, submitted_payment(office.clerk), until=station)
        signer = getattr(
            office, {"VICE_DEAN_1": "vice", "TREASURER": "treasurer"}.get(station, "auditor")
        )
        voucher = services.return_voucher(
            signer, voucher.pk, reason="المستند ناقص", version=voucher.version
        )
        assert voucher.status == VoucherStatus.RETURNED
        with refused("VOUCHER_STATE", 409):
            services.approve(office.vice, voucher.pk, version=voucher.version)
        with refused("VOUCHER_STATE", 409):
            services.pay(office.treasurer, voucher.pk, version=voucher.version)
    assert JournalEntry.objects.count() == 0


def _delegate_vice(office, *, start, end):
    delegation = delegation_service.request(
        office.vice,
        principal_id=office.vice.pk,
        deputy_id=office.vice_deputy.pk,
        start_date=start,
        end_date=end,
        reason="سفر في مهمة رسمية",
    )
    return delegation_service.confirm(office.dean, delegation.pk)


def test_R9_delegation_starting_between_the_two_vice_signatures_deputy_signs_the_second(office):
    today = time.today()
    voucher = submitted_payment(office.clerk)
    voucher = services.approve(office.vice, voucher.pk, version=1)
    voucher = services.approve(office.dean, voucher.pk, version=1)
    delegation = _delegate_vice(office, start=today + DAY, end=today + 3 * DAY)

    office.clock.days(1)
    # الأصيل المُناب عنه لا يوقّع (R34)، والنائب ينفّذ المحطة الثانية.
    with refused("DELEGATION_ACTIVE"):
        services.approve(office.vice, voucher.pk, version=1)
    voucher = services.approve(office.vice_deputy, voucher.pk, version=1)
    assert voucher.current_station == Station.FINANCE_MANAGER

    first, second = ApprovalStep.objects.filter(
        voucher=voucher, station__in=(Station.VICE_DEAN_1, Station.VICE_DEAN_2)
    ).order_by("id")
    assert (first.actor, first.acting_for) == (office.vice, None)
    assert (second.actor, second.acting_for) == (office.vice_deputy, delegation)
    logged = AuditLog.objects.filter(action="VOUCHER_APPROVED", object_id=voucher.pk).last()
    assert (logged.user, logged.acting_for) == (office.vice_deputy, delegation)
    shown = present.route_of(voucher, services.current_snapshot(voucher)["route"], 1)
    assert shown[3]["signer"] == office.vice_deputy.full_name
    assert shown[3]["acting_for"] == office.vice.full_name


def test_R9_delegation_ending_between_the_two_vice_signatures_principal_signs_the_second(office):
    today = time.today()
    delegation = _delegate_vice(office, start=today, end=today + 3 * DAY)
    voucher = submitted_payment(office.clerk)
    voucher = services.approve(office.vice_deputy, voucher.pk, version=1)
    voucher = services.approve(office.dean, voucher.pk, version=1)

    office.clock.days(1)
    delegation_service.end(office.vice, delegation.pk)
    # انتهت الإنابة: النائب عاد خاملاً، والأصيل ينفّذ المحطة الثانية.
    with refused("DEPUTY_IDLE"):
        services.approve(office.vice_deputy, voucher.pk, version=1)
    voucher = services.approve(office.vice, voucher.pk, version=1)

    first, second = ApprovalStep.objects.filter(
        voucher=voucher, station__in=(Station.VICE_DEAN_1, Station.VICE_DEAN_2)
    ).order_by("id")
    assert (first.actor, first.acting_for) == (office.vice_deputy, delegation)
    assert (second.actor, second.acting_for) == (office.vice, None)
    # السند يكمل مساره ويُصرف، والموقّعون الفعليون سبعة توقيعات بسبعة أشخاص هنا.
    voucher = services.pay(office.treasurer, advance(office, voucher).pk, version=1)
    assert voucher.status == VoucherStatus.PAID
    assert len({name for _, _, name in _steps(voucher)}) == 7


def test_cash_receipt_is_confirmed_by_treasurer_and_bank_receipt_by_finance_manager(office):
    cash = services.create_voucher(
        office.revenue, receipt_body([row("41101", 700)], cash="11101", method="CASH")
    )
    cash = services.submit(office.revenue, cash.pk)
    assert services.current_snapshot(cash)["route"] == [Station.PREPARER, Station.TREASURER]
    with refused("PERMISSION_DENIED", 403):
        services.confirm(office.fm, cash.pk, version=1)
    with refused("FINAL_STATION", 409):
        services.approve(office.treasurer, cash.pk, version=1)
    with refused("VOUCHER_STATE", 409):
        services.pay(office.treasurer, cash.pk, version=1)
    cash = services.confirm(office.treasurer, cash.pk, version=1)
    assert (cash.status, cash.number, cash.payment_order_no) == ("PAID", 1, None)
    assert entry_lines(cash) == [
        ("11101", Decimal("700"), Decimal("0"), None),
        ("41101", Decimal("0"), Decimal("700"), None),
    ]

    bank = services.create_voucher(office.revenue, receipt_body([row("41101", 900)]))
    bank = services.submit(office.revenue, bank.pk)
    assert bank.current_station == Station.FINANCE_MANAGER
    with refused("PERMISSION_DENIED", 403):
        services.confirm(office.treasurer, bank.pk, version=1)
    bank = services.confirm(office.fm, bank.pk, version=1)
    # سلسلة القبض مستقلة عن سلسلة الصرف، ومتصلة.
    assert (bank.status, bank.number) == ("PAID", 2)
    assert entry_lines(bank)[0] == ("11104", Decimal("900"), Decimal("0"), None)
    assert bank.journal_entry.source == "RECEIPT"
    confirm_step = ApprovalStep.objects.get(voucher=bank, action=Action.CONFIRM)
    assert (confirm_step.station, confirm_step.actor) == (Station.FINANCE_MANAGER, office.fm)


def test_receipt_takes_the_date_of_its_document_and_refuses_a_coming_date(office):
    earlier = time.today() - 5 * DAY
    with refused("DATE_FUTURE"):
        services.create_voucher(office.revenue, receipt_body(effective_date=time.today() + DAY))
    voucher = services.create_voucher(office.revenue, receipt_body(effective_date=None))
    with refused("EFFECTIVE_DATE_REQUIRED"):
        services.submit(office.revenue, voucher.pk)
    services.update_voucher(office.revenue, voucher.pk, receipt_body(effective_date=earlier))
    voucher = services.submit(office.revenue, voucher.pk)
    voucher = services.confirm(office.fm, voucher.pk, version=1)
    assert voucher.effective_date == earlier == voucher.journal_entry.date
    assert voucher.date == time.today()


def test_transfer_takes_the_medium_path_and_moves_cash_between_two_accounts(office):
    data = {
        "type": VoucherType.TRANSFER,
        "description": "تغذية الخزينة من البنك",
        "cash_account": account("11104").pk,
        "lines": [row("11101", 5000)],
    }
    voucher = services.create_voucher(office.clerk, data)
    voucher = services.submit(office.clerk, voucher.pk)
    assert services.current_snapshot(voucher)["route"] == [
        Station.PREPARER,
        Station.FINANCE_MANAGER,
        Station.INTERNAL_AUDITOR,
        Station.TREASURER,
    ]
    voucher = services.pay(office.treasurer, advance(office, voucher).pk, version=1)
    assert (voucher.number, voucher.payment_order_no) == (1, 1)
    assert entry_lines(voucher) == [
        ("11101", Decimal("5000"), Decimal("0"), None),
        ("11104", Decimal("0"), Decimal("5000"), None),
    ]
    for wrong, code in (
        ([row("11104", 5000)], "TRANSFER_SAME_ACCOUNT"),
        ([row("54201", 5000)], "ACCOUNT_NOT_ALLOWED"),
        ([row("11101", 10), row("11102", 10)], "TRANSFER_SINGLE_LINE"),
    ):
        with refused(code):
            services.create_voucher(office.clerk, {**data, "lines": wrong})


def test_action_on_a_changed_voucher_is_refused_until_it_is_read_again(office):
    voucher = advance(office, submitted_payment(office.clerk), until=Station.FINANCE_MANAGER)
    services.return_voucher(office.fm, voucher.pk, reason="يلزمه تصحيح", version=1)
    voucher = services.submit(office.clerk, voucher.pk)
    # الوكيل فتح النسخة الأولى، والسند الآن في الثانية.
    with refused("VOUCHER_CHANGED", 409) as caught:
        services.approve(office.vice, voucher.pk, version=1)
    assert caught.value.details == {"version": 2}
    voucher = services.approve(office.vice, voucher.pk, version=2)
    with refused("NOT_FOUND", 404):
        services.approve(office.dean, voucher.pk + 100, version=1)


def test_treasurer_sets_pay_date_and_may_change_cash_account_in_the_same_currency(office):
    voucher = advance(office, submitted_payment(office.clerk, [row("54201", 1000)]))
    approved_on = time.today()
    office.clock.days(3)
    # يوم الصرف الفعلي: لا قادم، ولا سابق لاكتمال الاعتماد.
    with refused("DATE_FUTURE"):
        services.pay(office.treasurer, voucher.pk, version=1, effective_date=time.today() + DAY)
    with refused("PAY_DATE_BEFORE_APPROVAL"):
        services.pay(office.treasurer, voucher.pk, version=1, effective_date=approved_on - DAY)
    with refused("CASH_ACCOUNT_CURRENCY"):
        services.pay(office.treasurer, voucher.pk, version=1, cash_account=account("11105").pk)
    with refused("PAYMENT_METHOD_MISMATCH"):
        services.pay(office.treasurer, voucher.pk, version=1, cash_account=account("11101").pk)

    voucher = services.pay(
        office.treasurer,
        voucher.pk,
        version=1,
        effective_date=approved_on + DAY,
        cash_account=account("11102").pk,
        reference_no="CHQ-7781",
    )
    assert voucher.effective_date == approved_on + DAY == voucher.journal_entry.date
    assert (voucher.cash_account.code, voucher.reference_no) == ("11102", "CHQ-7781")
    assert entry_lines(voucher)[2] == ("11102", Decimal("0"), Decimal("1000"), None)
    changed = AuditLog.objects.get(action="VOUCHER_CASH_CHANGED", object_id=voucher.pk)
    assert changed.after == {
        "cash_account": ["11104", "11102"],
        "reference_no": ["", "CHQ-7781"],
    }
    # النسخة المعتمدة باقية بحسابها الأصلي (R48).
    assert services.current_snapshot(voucher)["cash_account"]["code"] == "11104"


def test_D36_changed_computation_at_pay_opens_a_new_version_from_finance_manager(office):
    """قاعدة تغيّرت بعد موافقة المراجع: لا يُصرف شيء حتى تُعتمد الأرقام الجديدة (R48)."""
    teacher = payee(office.clerk, "أستاذ متعاون")
    voucher = submitted_payment(office.clerk, [row("52201", 1000, payee=teacher)])
    voucher = advance(office, voucher)
    assert (voucher.status, voucher.net_total) == ("READY_TO_PAY", Decimal("999"))
    revise(office, "STAMP_PERSONAL", amount=Decimal("10"))
    # من يفتح السند قبل الصرف يرى أنه لن يُصرف كما هو، والأرقام أمامه أرقام النسخة المعتمدة.
    opened = present.detail(office.treasurer, voucher)
    assert opened["will_recheck"] is True
    assert (opened["net_total"], opened["preview"]["net_total"]) == (Decimal("999"), Decimal("999"))
    assert [line["net"] for line in opened["preview"]["lines"]] == ["999.00"]

    voucher = services.pay(office.treasurer, voucher.pk, version=1)
    assert (voucher.status, voucher.version) == ("IN_APPROVAL", 2)
    assert voucher.current_station == Station.FINANCE_MANAGER
    assert voucher.number is None and JournalEntry.objects.count() == 0
    assert (voucher.net_total, voucher.deductions_total) == (Decimal("990"), Decimal("10"))
    assert _steps(voucher, 1)[-1] == (Station.TREASURER, Action.RECHECK, "treasurer")
    # الأرقام القديمة باقية في نسختها، والجديدة في الثانية التي تبدأ من المدير المالي.
    first = present.version(voucher, 1)["snapshot"]
    assert (first["totals"]["net"], first["deductions"][0]["amount"]) == ("999.00", "1.00")
    second = voucher.versions.get(version=2)
    assert second.starts_at_station == Station.FINANCE_MANAGER
    assert second.snapshot["route"] == [
        Station.FINANCE_MANAGER,
        Station.INTERNAL_AUDITOR,
        Station.TREASURER,
    ]
    assert second.snapshot["totals"] == {"gross": "1000.00", "deductions": "10.00", "net": "990.00"}
    rule = second.snapshot["deductions"][0]
    assert (rule["rule_code"], rule["rule_effective_from"]) == (
        "STAMP_PERSONAL",
        time.today().isoformat(),
    )
    # الفروق معروضة لمن يعتمد النسخة الجديدة.
    seen = present.detail(office.fm, voucher)
    assert seen["will_recheck"] is False
    assert seen["recheck"] == {
        "from_version": 1,
        "net_before": "999.00",
        "net_after": "990.00",
        "college_cost_before": "1000.00",
        "college_cost_after": "1000.00",
        "payees": [
            {
                "payee": {"id": teacher.pk, "name": teacher.name},
                "before": "999.00",
                "after": "990.00",
            }
        ],
    }
    # الصافي الجديد لا يُدفع قبل اعتماده.
    with refused("VOUCHER_STATE", 409):
        services.pay(office.treasurer, voucher.pk, version=2)
    voucher = services.approve(office.fm, voucher.pk, version=2)
    voucher = services.approve(office.auditor, voucher.pk, version=2)
    voucher = services.pay(office.treasurer, voucher.pk, version=2)
    assert voucher.status == VoucherStatus.PAID and voucher.payment_order_no == 1
    assert entry_lines(voucher) == [
        ("52201", Decimal("1000"), Decimal("0"), teacher.pk),
        ("11104", Decimal("0"), Decimal("990"), None),
        ("21105", Decimal("0"), Decimal("10"), teacher.pk),
    ]


def test_draft_is_edited_and_sent_by_its_preparer_only_and_deleted_or_cancelled(office):
    voucher = draft_payment(office.clerk)
    for action in (
        lambda: services.update_voucher(office.clerk2, voucher.pk, payment_body()),
        lambda: services.submit(office.clerk2, voucher.pk),
        lambda: services.delete_draft(office.clerk2, voucher.pk),
        lambda: attach(office.clerk2, voucher),
    ):
        with refused("NOT_PREPARER", 403):
            action()
    # أمين الخزينة لا يُعدّ سند صرف، والمحصّل لا يُعدّه.
    for other in (office.treasurer, office.revenue, office.fm, office.admin, office.viewer):
        with refused("PERMISSION_DENIED", 403):
            services.create_voucher(other, payment_body())
    with refused("VOUCHER_IS_DRAFT", 409):
        services.cancel(office.clerk, voucher.pk)
    services.delete_draft(office.clerk, voucher.pk)
    assert not Voucher.objects.filter(pk=voucher.pk).exists()
    assert AuditLog.objects.filter(action="VOUCHER_DELETED", object_id=voucher.pk).exists()

    sent = submitted_payment(office.clerk)
    with refused("VOUCHER_NOT_DRAFT", 409):
        services.delete_draft(office.clerk, sent.pk)
    with refused("VOUCHER_STATE", 409):
        services.update_voucher(office.clerk, sent.pk, payment_body())
    sent = services.cancel(office.clerk, sent.pk)
    assert (sent.status, sent.current_station) == ("CANCELLED", "")
    with refused("VOUCHER_STATE", 409):
        services.approve(office.vice, sent.pk, version=1)
    paid = paid_payment(office)
    with refused("VOUCHER_STATE", 409):
        services.cancel(office.clerk, paid.pk)
    assert JournalEntry.objects.count() == 1


def test_inbox_holds_what_waits_at_the_users_station_and_actions_follow_it(office):
    voucher = submitted_payment(office.clerk)
    assert list(services.inbox(office.vice)) == [voucher]
    assert services.actions_for(office.vice, voucher) == ["APPROVE", "RETURN"]
    assert services.actions_for(office.clerk, voucher) == ["CANCEL"]
    for other in (office.dean, office.fm, office.treasurer, office.clerk, office.admin):
        assert list(services.inbox(other)) == []
    assert services.actions_for(office.dean, voucher) == []
    assert Notification.objects.filter(user=office.vice, kind="VOUCHER_ARRIVED").count() == 1

    voucher = advance(office, voucher)
    assert list(services.inbox(office.treasurer)) == [voucher]
    assert services.actions_for(office.treasurer, voucher) == ["PAY", "RETURN"]
    services.pay(office.treasurer, voucher.pk, version=1)
    voucher.refresh_from_db()
    assert list(services.inbox(office.treasurer)) == []
    assert services.actions_for(office.treasurer, voucher) == []
    assert services.actions_for(office.clerk, voucher) == []
    assert Notification.objects.filter(user=office.clerk, kind="VOUCHER_POSTED").count() == 1
