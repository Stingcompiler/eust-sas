"""بقية التقارير على مكتب السندات: كل رقم مشتق من سطور القيود وقابل للتتبع."""

import datetime
from decimal import Decimal

import pytest

from core import time
from core.models import AuditLog, FinancialPolicy, InvariantRun, OfflinePaymentPolicy
from tests.budgets.helpers import approved_budget
from tests.custody import helpers as custody
from tests.factories import account, client_for
from tests.payroll import helpers as payroll
from tests.registers import helpers as registers
from tests.reports.helpers import (
    follow,
    footer,
    get,
    href,
    named,
    rows,
    table,
    tiles,
    view,
)
from tests.reversal import helpers as reversal
from tests.vouchers import flow
from vouchers import services

M = Decimal


def board(user) -> dict:
    response = client_for(user).get("/api/dashboard/")
    assert response.status_code == 200, response.content.decode()
    return response.json()


def card(user, key: str) -> dict | None:
    return next((item for item in board(user)["cards"] if item["key"] == key), None)


# ---------- الدفاتر ----------


def test_statement_runs_a_balance_and_filters_by_payee(office):
    first = flow.payee(office.clerk, "مورد أول", "STAFF")
    second = flow.payee(office.clerk, "مورد ثان", "STAFF")
    flow.paid_payment(office, [flow.row("52201", 1000, payee=first)])
    flow.paid_payment(office, [flow.row("52201", 400, payee=second)])
    code = account("52201").pk
    found = table(view(office.dean, "statement", account=code))
    assert [row["balance"] for row in rows(found)] == ["0.00", "1000.00", "1400.00"]
    assert footer(found)["balance"] == "1400.00"
    one = view(office.dean, "statement", account=code, payee=second.pk)
    assert footer(table(one))["balance"] == "400.00"
    payees = next(field for field in one["filters"] if field["key"] == "payee")
    assert {option["label"] for option in payees["options"]} == {"مورد أول", "مورد ثان"}
    # مدى يبدأ غداً: كل ما سبق رصيد افتتاحي.
    office.clock.days(1)
    later = table(view(office.dean, "statement", account=code, date_from=time.today()))
    assert (len(later["rows"]), rows(later)[0]["balance"]) == (1, "1400.00")


def test_journal_lists_entries_with_their_lines_and_balances(office):
    voucher = flow.paid_payment(office, [flow.row("54201", 700)])
    report = view(office.auditor, "journal")
    found = table(report)
    assert footer(found)["debit"] == footer(found)["credit"]
    assert href(found, f"سند صرف {voucher.number}/{voucher.fiscal_year.year}", "voucher")
    assert named(found, "54201", "account")["debit"] == "700.00"


# ---------- الموازنة والمصروفات ----------


def test_budget_report_actual_opens_to_the_lines_that_make_it(office):
    flow.paid_payment(office, [flow.row("54201", 700)])
    found = table(view(office.dean, "budget"), "items")
    assert named(found, "2-17")["actual"] == "700.00"
    opened = follow(office.dean, href(found, "2-17", "actual"))
    assert tiles(opened)["الصافي"] == "700.00"
    flow.receipt(office, [flow.row("41101", 900)])
    revenue = table(view(office.dean, "budget"), "revenue")
    assert named(revenue, "41101")["collected"] == "900.00"


def test_monthly_expenses_put_each_month_in_its_column(office):
    month = time.today().month
    flow.paid_payment(office, [flow.row("54201", 700)])
    office.clock.days(31)
    flow.paid_payment(office, [flow.row("54201", 300)])
    registers.purchase(office, registers.card(5000))
    report = view(office.dean, "monthly")
    row = named(table(report, "expenses"), "54201")
    assert (row[f"m{month}"], row[f"m{month + 1}"], row["total"]) == ("700.00", "300.00", "1000.00")
    # الأصل الثابت ليس مصروفاً: في جدوله وحده.
    assert footer(table(report, "assets"))["total"] == "5000.00"
    # شهور لم تأت بعد بلا أعمدة.
    keys = [column["key"] for column in table(report, "expenses")["columns"]]
    assert f"m{month + 2}" not in keys
    half = view(office.dean, "monthly", span="h1")
    assert footer(table(half, "expenses"))["total"] >= "700.00"


def test_overruns_and_reserve_reports(desk):
    approved_budget(desk)
    assert tiles(view(desk.vice, "overruns"))["بنود في عجز"] == "0"
    report = view(desk.vice, "reserve")
    assert tiles(report)["رصيد الاحتياط"] == "0.00"
    assert [item["key"] for item in report["tables"]] == ["transfers", "supplements"]


# ---------- المرتبات والأفراد ----------


def test_individuals_join_vouchers_and_payroll_without_the_reversed(office):
    ahmed, _ = payroll.ahmed_and_sara(office)
    run = payroll.paid_run(office, payroll.month())
    helper = flow.payee(office.clerk, "محاضر زائر", "STAFF")
    voucher = flow.paid_payment(office, [flow.row("52201", 1000, payee=helper)])
    found = table(view(office.dean, "individuals"))
    visitor = named(found, "محاضر زائر")
    withheld = voucher.lines.filter(kind="DEDUCTION", payee=helper)
    assert visitor["gross"] == "1000.00"
    assert M(visitor["withheld"]) == sum((line.amount for line in withheld), M(0))
    person = named(found, ahmed.payee.name)
    line = run.lines.get(employee=ahmed)
    assert M(person["net"]) == line.net
    # المجموع من الكشف والسندات معاً.
    assert M(footer(found)["gross"]) == sum((row.gross for row in run.lines.all()), M(1000))
    only = view(office.dean, "individuals", name="محاضر")
    assert [row["name"] for row in rows(table(only)) if row["net"]] == ["محاضر زائر"]
    assert get(office.clerk, "individuals").status_code == 403


def test_payroll_and_insurance_reports_carry_the_run_totals(office):
    payroll.ahmed_and_sara(office)
    run = payroll.paid_run(office, payroll.month())
    report = view(office.fm, "payroll", run=run.pk)
    total = footer(table(report, "payroll"))
    assert M(total["net"]) == run.voucher.net_total
    share = view(office.fm, "insurance", run=run.pk)
    base = M(footer(table(share))["base"])
    parts = footer(table(share))
    assert M(parts["employee_share"]) + M(parts["college_share"]) == M(parts["total"])
    assert base > 0


def test_deductions_due_and_receivables_open_their_statements(office):
    person = flow.payee(office.clerk, "موظف حافز", "STAFF")
    flow.paid_payment(office, [flow.row("52201", 300000, payee=person)])
    due = view(office.fm, "deductions-due")
    stamp = named(table(due, "balances"), "21105")
    opened = follow(office.fm, href(table(due, "balances"), "21105", "balance"))
    assert footer(table(opened))["balance"] == stamp["balance"] != "0.00"
    voucher = flow.paid_payment(office, [flow.row("52201", 5000, payee=person)])
    reversal.charge_debtor(office, voucher)
    debts = view(office.fm, "receivables")
    found = next(item for item in debts["tables"] if item["key"] == "11303")
    row = named(found, "موظف حافز")
    assert (
        footer(table(follow(office.fm, href(found, "موظف حافز", "balance"))))["balance"]
        == (row["balance"])
    )


# ---------- العهد والبنوك والسجلات ----------


def test_custody_report_ages_the_unsettled_and_opens_each_statement(office):
    row = custody.custodian(office)
    custody.issue(office, row, 10000, ceiling=20000)
    office.clock.days(40)
    report = view(office.treasurer, "custody")
    found = table(report, "custodians")
    line = named(found, row.payee.name)
    assert (line["issued"], line["balance"]) == ("10000.00", "10000.00")
    ages = [M(line[column["key"]]) for column in found["columns"][6:]]
    assert sum(ages) == M(10000) and ages[0] == 0
    assert (
        footer(table(follow(office.treasurer, href(found, row.payee.name, "balance"))))["balance"]
        == "10000.00"
    )
    one = view(office.treasurer, "custody", custodian=row.pk)
    assert tiles(one)["غير المسوّى"] == "10000.00"
    assert card(office.fm, "custody")["rows"][0]["value"] == "10000.00"


def test_leases_and_assets_reports_match_their_registers(office):
    registers.allow_leases(office)
    lease = registers.active_lease(office)
    office.clock.days(35)
    report = view(office.revenue, "leases")
    line = rows(table(report))[0]
    ages = [column["key"] for column in table(report)["columns"] if column["key"][:4] == "age-"]
    assert sum(M(line[key]) for key in ages) == M(line["overdue"]) > 0
    assert href(table(report), line["tenant"], "tenant") == f"/leases/?id={lease.pk}"

    registers.purchase(office, registers.card(5000), registers.card(3000, "طابعة"))
    assets = view(office.clerk, "assets")
    assert footer(table(assets, "assets"))["cost"] == "8000.00"
    assert footer(table(assets, "match"))["difference"] == "0.00"
    assert tiles(assets)["المطابقة"] == "مطابق"
    # موظف المصروفات لا يفتح كشف الحساب، فلا رابط له.
    assert href(table(assets, "match"), registers.EQUIPMENT, "ledger") is None
    only = view(office.clerk, "assets", q="طابعة")
    assert tiles(only)["البطاقات المعروضة"] == "1"


def test_stations_report_shows_each_waiting_voucher_with_its_age(office):
    voucher = flow.submitted_payment(office.clerk)
    office.clock.days(3)
    report = view(office.dean, "stations")
    assert tiles(report)["أطولها انتظاراً بالأيام"] == "3"
    line = next(row for row in rows(table(report)) if row["status"])
    assert (line["age"], line["amount"]) == ("3", f"{voucher.net_total:.2f}")


def test_audit_report_filters_and_states_the_chain(office):
    flow.paid_payment(office)
    report = view(office.auditor, "audit", action="VOUCHER_PAID")
    assert tiles(report) == {"عدد الأحداث": "1", "سلسلة البصمات": "سليمة"}
    assert href(table(report), "صرف سند", "object").startswith("/vouchers/view/")
    assert tiles(view(office.auditor, "audit", q="لا أحد بهذا الاسم"))["عدد الأحداث"] == "0"
    assert AuditLog.objects.exists()


def test_bank_memo_states_both_balances_and_what_hangs_between_them(college):
    report = view(college.treasurer, "bank")
    memo = {row["name"]: row["amount"] for row in rows(table(report, "memo"))}
    assert memo["رصيد كشف البنك"] == "51877300.00"
    assert memo["يُطرح: مدفوعات لم تظهر في الكشف"] == "-500000.00"
    assert memo["رصيد الكشف بعد التسوية"] == memo["رصيد الدفاتر"] == "51377300.00"
    assert footer(table(report, "memo"))["amount"] == "0.00"
    assert footer(table(report, "pending"))["payment"] == "500000.00"


# ---------- لوحة التحكم ----------


def test_dashboard_figures_equal_their_reports(college):
    fm = {tile["label"]: tile["value"] for tile in board(college.fm)["tiles"]}
    assert fm["أرصدة البنوك والخزائن"] == "53077301.00"
    assert fm["استقطاعات لم تُورَّد"] == "40002.00"
    assert fm["رصيد الاحتياط"] == "0.00"
    cash = card(college.fm, "cash")
    assert {row["label"]: row["value"] for row in cash["rows"]}[account("11104").name] == (
        "51377300.00"
    )
    # المشاهد يرى الأرقام الإجمالية بلا روابط إلى كشوف الحسابات.
    assert all(row["href"] is None for row in card(college.viewer, "cash")["rows"])
    # موظف الإيرادات لا تصله أرصدة.
    assert board(college.revenue)["tiles"] == []


def test_dashboard_lists_overdue_banks_and_ending_leases(office):
    registers.allow_leases(office)
    lease = registers.active_lease(office)
    flow.paid_payment(office)
    office.clock.days(31)
    banks = card(office.clerk, "banks")
    assert [row["label"] for row in banks["rows"]] == [account("11104").name]
    assert card(office.revenue, "banks") is None
    office.clock.to(lease.end_date - datetime.timedelta(days=10))
    ending = card(office.revenue, "leases")
    assert ending["rows"][0]["value"] == lease.end_date.isoformat()
    assert card(office.viewer, "leases") is None


def test_R61_broken_invariants_from_the_nightly_check_reach_the_dashboard(office):
    from core import invariants

    assert card(office.dean, "invariants") is None
    invariants.nightly_check()
    assert InvariantRun.objects.get().broken == []
    assert card(office.dean, "invariants") is None
    InvariantRun.objects.update(
        broken=[{"invariant": "I7", "subject": "12101", "message": "البطاقات لا تساوي الرصيد"}]
    )
    row = card(office.dean, "invariants")["rows"][0]
    assert (row["hint"], row["tone"]) == ("البطاقات لا تساوي الرصيد", "danger")
    assert card(office.clerk, "invariants") is None
    # الفحص التالي يستبدل النتيجة.
    invariants.nightly_check()
    assert card(office.dean, "invariants") is None


# ---------- الإدخال المتأخر (القسم 8.5) ----------


@pytest.fixture
def paper(office):
    policy = FinancialPolicy.load()
    policy.offline_payment_policy = OfflinePaymentPolicy.PAPER_THEN_ENTER
    policy.save()
    return office


def test_each_station_confirms_its_paper_signature_date(paper):
    signed = time.today()
    paper.clock.days(4)
    voucher = flow.submitted_payment(
        paper.clerk,
        late_entry=True,
        late_entry_reason="انقطع الاتصال يوم الصرف",
        paper_ref="ورقي-17",
    )
    with flow.refused("PAPER_SIGNATURE_REQUIRED"):
        services.approve(paper.vice, voucher.pk, version=1)
    with flow.refused("DATE_FUTURE"):
        services.approve(
            paper.vice,
            voucher.pk,
            version=1,
            paper_signed_on=time.today() + datetime.timedelta(days=1),
        )
    # الموافقة الجماعية لا تحمل تاريخاً لكل سند: ترفضه وتقول لماذا.
    response = client_for(paper.vice).post(
        "/api/inbox/approve/",
        {"items": [{"id": voucher.pk, "version": 1}]},
        content_type="application/json",
        headers={"Idempotency-Key": "late-bulk"},
    )
    assert response.json()["results"][0]["code"] == "PAPER_SIGNATURE_REQUIRED"

    voucher = flow.advance(paper, voucher, paper_signed_on=signed)
    # الصرف الفعلي لا يسبق آخر توقيع على الورق.
    with flow.refused("PAY_DATE_BEFORE_APPROVAL"):
        services.pay(
            paper.treasurer,
            voucher.pk,
            version=1,
            effective_date=signed - datetime.timedelta(days=1),
        )
    voucher = services.pay(paper.treasurer, voucher.pk, version=1, effective_date=signed)
    dates = voucher.steps.exclude(action="SUBMIT").values_list("paper_signed_on", flat=True)
    assert set(dates) == {signed}

    report = view(paper.auditor, "late")
    line = rows(table(report, "late"))[0]
    assert (line["paid"], line["paper"]) == (signed.isoformat(), "ورقي-17")
    assert line["entered"] == time.today().isoformat()
    stations = rows(table(report, "signatures"))
    assert {row["signed"] for row in stations} == {signed.isoformat()}
    assert len(stations) == len(dates)


def test_an_ordinary_voucher_carries_no_paper_date(office):
    voucher = flow.submitted_payment(office.clerk)
    services.approve(office.vice, voucher.pk, version=1, paper_signed_on=time.today())
    assert voucher.steps.get(action="APPROVE").paper_signed_on is None
