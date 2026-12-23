"""عقود الإيجار (القسم 16.1، D31): الدورة، والمستحق، وقبض الشهر، والتأمين، والإشعارات."""

import datetime

import pytest

from accounts import payee_service
from core import jobs
from core.errors import AppError
from core.models import AuditLog, Notification
from core.time import today
from ledger import balances
from registers import lease_services, leases
from registers.models import Lease, LeaseNotice, LeaseStatus
from tests.factories import account
from tests.registers import helpers
from tests.registers.helpers import D, month
from tests.vouchers import flow
from vouchers import services


def _refused(code: str):
    return pytest.raises(AppError, check=lambda error: error.app_code == code)


def test_a_six_month_lease_with_four_paid_has_two_overdue(office, invariants_hold):
    lease = helpers.active_lease(office)
    for offset in (-5, -4, -3, -2):
        helpers.pay_rent(office, lease, month(offset))
    row = leases.standing(lease)
    assert (row.due, row.paid, row.overdue) == (D("300000"), D("200000"), D("100000"))
    assert (row.overdue_months, row.prepaid) == (2, D("0"))
    late = [m.month for m in row.months if m.overdue]
    assert late == [month(-1), month()]
    # أعمار المتأخر من موعد كل شهر: التاسع والأربعون، والتاسع.
    assert (row.ages["D30"], row.ages["D60"], row.ages["D90"]) == (D("50000"), D("50000"), D("0"))
    # المستحق لا يُرحَّل: الأساس نقدي.
    assert balances.balance(account("41202")) == D("200000")


def test_dues_follow_the_due_day_and_never_count_a_month_before_go_live(office):
    # يستحق آخر الشهر: يوم 31 يصير آخر يوم في الشهر الأقصر منه، والشهر الجاري لم يحلّ.
    lease = helpers.active_lease(office, due_day=31)
    rows = leases.months(lease)
    assert [row.due_on for row in rows] == [helpers.month_end(month(n)) for n in range(-5, 1)]
    assert [row.is_due for row in rows] == [True] * 5 + [False]
    # عقد بدأ قبل التشغيل بسنة: ما سبق التشغيل خارج المستحق.
    start = month(-17)
    old = helpers.active_lease(office, helpers.tenant(office, "مقهى المكتبة"), start_date=start)
    due = [row.month for row in leases.months(old) if row.is_due]
    assert due[0] == today().replace(month=1, day=1) and len(due) == today().month
    # قبل التأكيد لا يُحسب شيء مقبوضاً، ومن دفع مقدماً لا يُحسب مدفوعاً عن المستحق.
    helpers.pay_rent(office, lease, month(), amount=20000)
    row = leases.standing(lease)
    assert (row.paid, row.prepaid, row.overdue_months) == (D("0"), D("20000"), 5)


def test_a_lease_needs_its_image_and_the_finance_manager(office):
    helpers.allow_leases(office)
    renter = helpers.tenant(office)
    body = helpers.lease_body(office, renter)
    with _refused("ATTACHMENT_REQUIRED"):
        lease_services.create_lease(office.revenue, **{**body, "attachment": None})
    with _refused("PERMISSION_DENIED"):
        lease_services.create_lease(office.clerk, **body)
    for wrong, code in (
        ({"tenant": flow.payee(office.clerk, "مورّد").pk}, "LEASE_TENANT_INVALID"),
        ({"end_date": body["start_date"]}, "LEASE_DATES_INVALID"),
        ({"monthly_rent": D("0")}, "AMOUNT_INVALID"),
    ):
        with _refused(code):
            lease_services.create_lease(office.revenue, **{**body, **wrong})
    lease = lease_services.create_lease(office.revenue, **body)
    assert lease.status == LeaseStatus.PENDING_FM
    assert Notification.objects.filter(user=office.fm, kind="LEASE_PENDING").count() == 1
    # لا يُقبض عن عقد لم يُؤكَّد، ولا يؤكده من أدخله.
    with _refused("LEASE_NOT_ACTIVE"):
        services.create_voucher(
            office.revenue, flow.receipt_body([helpers.rent_row(lease, month())])
        )
    with _refused("PERMISSION_DENIED"):
        lease_services.confirm_lease(office.revenue, lease.pk)
    lease = lease_services.confirm_lease(office.fm, lease.pk)
    assert (lease.status, lease.confirmed_by) == (LeaseStatus.ACTIVE, office.fm)
    with _refused("LEASE_STATE"):
        lease_services.confirm_lease(office.fm, lease.pk)


def test_a_rejected_or_withdrawn_lease_leaves_its_trace_and_frees_nothing_else(office):
    lease = helpers.pending_lease(office)
    with _refused("REJECTION_REASON_REQUIRED"):
        lease_services.reject_lease(office.fm, lease.pk, reason=" ")
    lease = lease_services.reject_lease(office.fm, lease.pk, reason="الإيجار لا يطابق صورة العقد")
    assert lease.status == LeaseStatus.REJECTED
    other = helpers.pending_lease(office, lease.tenant)
    lease_services.withdraw_lease(office.revenue, other.pk)
    assert not Lease.objects.filter(pk=other.pk).exists()
    assert AuditLog.objects.filter(action="LEASE_WITHDRAWN", object_id=str(other.pk)).exists()


def test_an_unconfirmed_or_rejected_lease_owes_nothing(office):
    """عقد بدأ قبل أشهر ولم يؤكده المدير المالي: لا مستحق ولا متأخر ولا تأمين يُعرض عليه."""
    old = helpers.active_lease(office)
    helpers.pay_deposit(office, old)
    renewal = helpers.pending_lease(
        office,
        old.tenant,
        supersedes=old.pk,
        premises=old.premises_id,
        end_date=helpers.month_end(month(6)),
    )
    for _ in range(2):
        row = leases.standing(renewal)
        assert (row.due, row.overdue, row.overdue_months, row.deposit) == (0, 0, 0, 0)
        assert not any(one.is_due for one in row.months)
        if renewal.status == LeaseStatus.PENDING_FM:
            renewal = lease_services.reject_lease(
                office.fm, renewal.pk, reason="مدة غير متفق عليها"
            )
    assert leases.standing(old).deposit == D("100000")


def test_a_change_of_rent_is_a_new_lease_that_supersedes_the_old(office, invariants_hold):
    old = helpers.active_lease(office)
    helpers.pay_deposit(office, old)
    helpers.pay_rent(office, old, month(-5))
    fields = {
        "supersedes": old.pk,
        "premises": old.premises_id,
        "monthly_rent": D("60000"),
        "end_date": helpers.month_end(month(6)),
    }
    # لا يبدأ الجديد قبل موعد شهر مدفوع في القديم، ولا يكون لمستأجر آخر.
    with _refused("LEASE_MONTH_PAID"):
        helpers.pending_lease(office, old.tenant, start_date=month(-5), **fields)
    with _refused("LEASE_SUPERSEDES_MISMATCH"):
        helpers.pending_lease(
            office, helpers.tenant(office, "مكتبة"), start_date=month(-1), **fields
        )
    fresh = helpers.pending_lease(office, old.tenant, start_date=month(-1), **fields)
    old.refresh_from_db()
    assert (old.status, old.ended_on) == (LeaseStatus.ACTIVE, None)
    lease_services.confirm_lease(office.fm, fresh.pk)
    old.refresh_from_db()
    assert old.status == LeaseStatus.ENDED
    assert old.ended_on == month(-1) - datetime.timedelta(days=1)
    # القديم مستحقه إلى ما قبل الجديد، والتأمين باقٍ للسلسلة كلها.
    assert [m.month for m in leases.months(old)] == [month(n) for n in (-5, -4, -3, -2)]
    assert leases.standing(old).overdue == D("150000")
    assert leases.deposit_held(fresh) == leases.deposit_held(old) == D("100000")
    with _refused("LEASE_ALREADY_SUPERSEDED"):
        helpers.pending_lease(office, old.tenant, start_date=month(), **fields)


def test_a_rent_receipt_names_its_lease_and_month_within_the_month_rent(office, invariants_hold):
    lease = helpers.active_lease(office)
    # بلا عقد أو شهر: تُحفظ المسودة ولا تُرسل.
    draft = services.create_voucher(office.revenue, flow.receipt_body([flow.row("41202", 50000)]))
    with flow.refused("LEASE_REQUIRED"):
        services.submit(office.revenue, draft.pk)
    body = flow.receipt_body([flow.row("41202", 50000, lease=lease.pk)])
    draft = services.update_voucher(office.revenue, draft.pk, body)
    with flow.refused("RENT_MONTH_REQUIRED"):
        services.submit(office.revenue, draft.pk)
    for rows, code in (
        ([helpers.rent_row(lease, month(1))], "RENT_MONTH_INVALID"),
        ([helpers.rent_row(lease, month(), 50001)], "RENT_MONTH_EXCEEDED"),
        # سطران للشهر نفسه يُجمعان.
        ([helpers.rent_row(lease, month(), 30000)] * 2, "RENT_MONTH_EXCEEDED"),
        ([flow.row("41101", 100, lease=lease.pk)], "LEASE_NOT_ALLOWED"),
        ([flow.row("41101", 100, rent_month=month())], "RENT_MONTH_NOT_ALLOWED"),
    ):
        with flow.refused(code):
            services.create_voucher(office.revenue, flow.receipt_body(rows))
    helpers.pay_rent(office, lease, month(-5), amount=30000)
    with flow.refused("RENT_MONTH_EXCEEDED"):
        helpers.pay_rent(office, lease, month(-5), amount=20001)
    # الباقي محجوز لسند ينتظر التأكيد، فلا يُعدّ آخر للشهر نفسه.
    waiting = services.create_voucher(
        office.revenue, flow.receipt_body([helpers.rent_row(lease, month(-5), 20000)])
    )
    waiting = services.submit(office.revenue, waiting.pk)
    with flow.refused("RENT_MONTH_EXCEEDED"):
        services.create_voucher(
            office.revenue, flow.receipt_body([helpers.rent_row(lease, month(-5), 1)])
        )
    signer = getattr(office, flow.SIGNERS[waiting.current_station])
    services.confirm(signer, waiting.pk, version=waiting.version)
    assert leases.paid_by_month(lease) == {month(-5): D("50000")}


def test_R60_a_deposit_refund_stays_within_the_deposit_of_its_lease(office, invariants_hold):
    renter = helpers.tenant(office)
    first = helpers.active_lease(office, renter)
    second = helpers.active_lease(office, renter, deposit_amount=D("70000"))
    helpers.pay_deposit(office, first)
    helpers.pay_deposit(office, second)
    assert balances.balance(account("21102"), payee=renter) == D("170000")
    # للمستأجر 170,000، وتأمين العقد الأول 100,000 وحده.
    line = {"payee": renter, "lease": first.pk}
    with flow.refused("BALANCE_EXCEEDED"):
        flow.draft_payment(office.clerk, [flow.row("21102", 100001, **line)])
    with flow.refused("BALANCE_EXCEEDED"):
        flow.draft_payment(office.clerk, [flow.row("21102", 60000, **line)] * 2)
    stranger = helpers.tenant(office, "كشك")
    with flow.refused("LEASE_TENANT_MISMATCH"):
        services.create_voucher(
            office.revenue,
            flow.receipt_body([flow.row("21102", 1, payee=stranger, lease=first.pk)]),
        )
    # سندان أُعدّا معاً: الثاني يُرفض عند الصرف، تحت القفل.
    one = flow.advance(
        office, flow.submitted_payment(office.clerk, [flow.row("21102", 100000, **line)])
    )
    two = flow.advance(
        office, flow.submitted_payment(office.clerk, [flow.row("21102", 40000, **line)])
    )
    services.pay(office.treasurer, one.pk, version=one.version)
    assert leases.deposit_held(first) == D("0")
    assert leases.deposit_held(second) == D("70000")
    with flow.refused("BALANCE_EXCEEDED"):
        services.pay(office.treasurer, two.pk, version=two.version)


def test_a_merged_tenant_keeps_the_leases_under_the_remaining_record(office, invariants_hold):
    duplicate = helpers.tenant(office, "بوفية الساحة")
    lease = helpers.active_lease(office, duplicate)
    helpers.pay_deposit(office, lease)
    keeper = helpers.tenant(office, "بوفيه الساحة الغربية")
    payee_service.merge_payees(office.fm, duplicate.pk, keeper.pk)
    lease.refresh_from_db()
    row = flow.row("21102", 100000, payee=keeper, lease=lease.pk)
    flow.paid_payment(office, [row])
    assert leases.deposit_held(lease) == D("0")


def test_daily_notices_reach_the_two_roles_once(office):
    lease = helpers.active_lease(office)
    helpers.pay_rent(office, lease, month(-5), month(-4), month(-3), month(-2))
    jobs.run_daily(force=True)
    kinds = set(LeaseNotice.objects.values_list("kind", "rent_month"))
    # الشهر الماضي متأخر أكثر من 15 يوماً، والجاري تسعة أيام فقط، والنهاية بعد عشرين يوماً.
    assert kinds == {("LATE", month(-1)), ("ENDING", None)}
    jobs.run_daily(force=True)
    for user in (office.fm, office.revenue):
        sent = Notification.objects.filter(user=user, kind__in=["LEASE_LATE", "LEASE_ENDING"])
        assert sent.count() == 2
    assert not Notification.objects.filter(user=office.clerk, kind="LEASE_LATE").exists()
    # بعد خمسة عشر يوماً من موعده لا إشعار، وفي اليوم الذي يليه إشعار.
    office.clock.to(month().replace(day=16))
    jobs.run_daily(force=True)
    assert LeaseNotice.objects.filter(kind="LATE").count() == 1
    office.clock.days(1)
    jobs.run_daily(force=True)
    assert LeaseNotice.objects.filter(kind="LATE").count() == 2


def test_a_lease_ends_the_day_after_its_last_and_its_arrears_are_still_collected(
    office, invariants_hold
):
    lease = helpers.active_lease(office)
    office.clock.to(lease.end_date)
    jobs.run_daily(force=True)
    lease.refresh_from_db()
    assert lease.status == LeaseStatus.ACTIVE
    office.clock.days(1)
    jobs.run_daily(force=True)
    lease.refresh_from_db()
    assert lease.status == LeaseStatus.ENDED
    helpers.pay_rent(office, lease, month(-1))
    assert leases.standing(lease).overdue_months == 5
