"""القبول: الشجرة المزروعة تطابق القسم 5 والقالب يطابق القسم 6.

المرجع نص أمر العمل نفسه لا نسخة منه، فأي فرق بين الوثيقة والزرع يُفشل الاختبار.
"""

import re
from pathlib import Path

import pytest
from django.core.management import call_command

from accounts import chart_service
from accounts.models import Account, AccountKind, AccountType, PaymentClass
from budgets.models import BudgetChapter, BudgetItem

WORK_ORDER = Path(__file__).resolve().parents[3] / "docs" / "WORK_ORDER.md"
KINDS = {"CASH", "BANK", "RESERVE_FUND", "CUSTODY", "FIXED_ASSET", "FC_HOLDING"}
TYPES = {"1": "ASSET", "2": "LIABILITY", "3": "EQUITY", "4": "REVENUE", "5": "EXPENSE"}

pytestmark = pytest.mark.django_db


def _between(start: str, end: str) -> str:
    text = WORK_ORDER.read_text(encoding="utf-8")
    return text[text.index(start) : text.index(end)]


def documented_chart() -> dict[str, dict]:
    block = _between("## 5. شجرة", "## 6. قالب").split("```")[1]
    rows = {}
    for line in block.splitlines():
        match = re.match(r"\s*(\d+)\s+(.+?)\s*$", line)
        if not match:
            continue
        code, rest = match.groups()
        marks = set(re.findall(r"\[([A-Z_]+)\]", rest))
        name = re.sub(r"\[[A-Z_]+\]|\(معطّل\)|\(طبيعته مدينة\)|العملة USD", "", rest).strip()
        rows[code] = {
            "name": name,
            "kind": next(iter(marks & KINDS), "GENERAL"),
            "requires_payee": "P" in marks,
            "is_active": "(معطّل)" not in rest,
            "currency": "USD" if "USD" in rest else "",
            "debit_marked": "طبيعته مدينة" in rest,
        }
    return rows


def documented_properties() -> dict[str, set[str]]:
    """جدول "خصائص تُزرع مع الشجرة": الصفوف التي تعدّد رموزها."""
    section = _between("**خصائص تُزرع مع الشجرة:**", "## 6. قالب")
    found = {}
    for line in section.splitlines():
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if len(cells) == 2 and "=" in cells[0]:
            found[cells[0]] = set(re.findall(r"\b\d{5}\b", cells[1]))
    return found


def documented_template() -> dict[str, tuple[str, set[str]]]:
    section = _between("## 6. قالب الموازنة", "## 7. قواعد العمل")
    rows = {}
    for line in section.splitlines():
        match = re.match(r"\| (\d-\d\d) \| (.+?) \| (.*?) \|", line)
        if match:
            rows[match[1]] = (match[2], set(re.findall(r"\b\d{5}\b", match[3])))
    return rows


def test_seeded_chart_matches_section_5(chart):
    expected = documented_chart()
    accounts = {account.code: account for account in Account.objects.select_related("parent")}
    assert len(expected) > 100 and accounts.keys() == expected.keys()
    for code, row in expected.items():
        account = accounts[code]
        for field in ("name", "kind", "requires_payee", "is_active", "currency"):
            assert getattr(account, field) == row[field], (code, field)
        level = {1: 1, 2: 2, 3: 3, 5: 4}[len(code)]
        parent = {1: None, 2: code[:1], 3: code[:2], 4: code[:3]}[level]
        assert account.level == level and account.is_postable == (level == 4), code
        assert (account.parent.code if account.parent else None) == parent, code
        assert account.type == TYPES[code[0]], code
        if row["debit_marked"]:
            assert account.normal_balance == "DEBIT", code
        elif not code.startswith("122"):
            natural = "DEBIT" if code[0] in "15" else "CREDIT"
            assert account.normal_balance == natural, code


def test_seeded_properties_match_section_5(chart):
    table = documented_properties()

    def codes(**filters) -> set[str]:
        return set(Account.objects.filter(level=4, **filters).values_list("code", flat=True))

    def row(text: str) -> set[str]:
        return next(value for key, value in table.items() if text in key)

    salary = row("SALARY")
    assert salary and codes(payment_class="SALARY") == salary == codes(payroll_only=True)
    assert codes(payment_class="PERSONAL") == row("PERSONAL")
    assert codes(payment_class="FEE_REFUND") == row("FEE_REFUND") == {"41901"}
    assert codes(budget_exempt=True) == row("budget_exempt")
    listed_none = row("NONE") - {"41901"}
    spending = codes(type="EXPENSE", is_active=True) | codes(kind="FIXED_ASSET", is_active=True)
    assert listed_none == {"52104", "54208", "54210", "54211"}
    assert codes(payment_class="PURCHASE") == (spending - salary - row("PERSONAL") - listed_none)
    assert codes(requires_attachment=True) == spending - salary - {"52104"}
    assert codes(is_system=True) == {
        "31101", "31102", "31103", "21201", "41203", "41204", "52104", "54210",
    }  # fmt: skip


def test_fee_refund_account_is_not_none(chart):
    account = Account.objects.get(code="41901")
    assert account.payment_class == PaymentClass.FEE_REFUND != PaymentClass.NONE
    assert account.type == AccountType.REVENUE and account.normal_balance == "DEBIT"


def test_seeded_template_has_59_items_matching_section_6(chart):
    expected = documented_template()
    assert len(expected) == 59 == BudgetItem.objects.count()
    for item in BudgetItem.objects.prefetch_related("accounts").select_related("section__chapter"):
        name, accounts = expected[item.code]
        assert item.name == name
        assert {account.code for account in item.accounts.all()} == accounts, item.code
        assert item.section.chapter.no == int(item.code[0])
    counts = {
        chapter.no: BudgetItem.objects.filter(section__chapter=chapter).count()
        for chapter in BudgetChapter.objects.all()
    }
    assert counts == {1: 5, 2: 45, 3: 9}
    reserve = BudgetItem.objects.get(is_reserve=True)
    assert reserve.code == "1-03" and not reserve.accounts.exists()


def test_R25_every_active_spending_account_is_linked_or_exempt(chart):
    assert not chart_service.unlinked_accounts().exists()
    active = Account.objects.filter(is_postable=True, is_active=True)
    spending = active.filter(type="EXPENSE") | active.filter(kind=AccountKind.FIXED_ASSET)
    for account in spending:
        assert (account.budget_item_id is None) == account.budget_exempt, account.code


def test_seeding_again_changes_nothing(chart):
    Account.objects.filter(code="11102").update(name="اسم عدّله المستخدم")
    before = list(Account.objects.order_by("id").values())
    call_command("seed_chart", verbosity=0)
    call_command("seed_budget_template", verbosity=0)
    assert list(Account.objects.order_by("id").values()) == before
    assert BudgetItem.objects.count() == 59
