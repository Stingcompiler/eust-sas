"""R61: الثابتان I1 و I2، والفحص الليلي وإشعاره."""

import io

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import transaction

from core import invariants, jobs, time
from core.models import Notification
from ledger.models import JournalEntry, JournalLine, Sequence
from tests.factories import account, entry

pytestmark = pytest.mark.django_db


def check() -> list[str]:
    """ينفّذ الأمر الواحد ويعيد سطور ما انكسر. قائمة فارغة: الثوابت سليمة."""
    errors = io.StringIO()
    try:
        call_command("check_invariants", stdout=io.StringIO(), stderr=errors)
    except CommandError:
        return errors.getvalue().splitlines()
    return []


def raw_entry(by, number: int, *, debit, credit) -> JournalEntry:
    """قيد خام يتجاوز post_entry()، كما قد يتسلل من كود معيب. للكاشفين وحدهما."""
    template = JournalEntry.objects.order_by("id").first()
    made = JournalEntry.objects.create(
        fiscal_year=template.fiscal_year,
        period=template.period,
        number=number,
        date=template.date,
        description="قيد خام",
        source="JOURNAL",
        posted_by=by,
        posted_at=time.now(),
    )
    JournalLine.objects.create(
        entry=made, line_no=1, date=made.date, account=account("54201"), debit=debit
    )
    if credit:
        JournalLine.objects.create(
            entry=made, line_no=2, date=made.date, account=account("11102"), credit=credit
        )
    return made


def test_R61_one_command_checks_all_invariants(books):
    output = io.StringIO()
    call_command("check_invariants", stdout=output)
    assert "I1" in output.getvalue() and "I2" in output.getvalue() and "I3" in output.getvalue()
    for _ in range(3):
        entry(books.fm, [("54201", 10, 0), ("11102", 0, 10)])
    assert check() == []


def test_R61_I1_and_I2_detectors_report_inside_an_isolated_transaction_then_roll_back(books):
    """كاشفا I1 و I2: قيد غير متوازن وفجوة داخل معاملة معزولة، يبلّغ عنهما الفحص، ثم تتراجع."""
    for _ in range(3):
        entry(books.fm, [("54201", 10, 0), ("11102", 0, 10)])
    assert check() == []
    with transaction.atomic():
        # الرقم 5 يتخطى الرقم 4، ومدين القيد لا يساوي دائنه.
        broken = raw_entry(books.fm, 5, debit=100, credit=60)
        found = check()
        assert any(
            line.startswith(f"I1 JournalEntry#{broken.pk}:") and "غير متوازن" in line
            for line in found
        )
        assert any(line.startswith("I1 TrialBalance@") for line in found)
        assert any(line.startswith("I2 JE-") and "الرقم 4 غير موجود" in line for line in found)
        transaction.set_rollback(True)
    # البيانات سليمة عند الفحص النهائي.
    assert JournalEntry.objects.count() == 3
    assert check() == []


def test_R61_I1_reports_each_level_of_an_unbalanced_trial_balance(books):
    entry(books.fm, [("54201", 10, 0), ("11102", 0, 10)])
    with transaction.atomic():
        raw_entry(books.fm, 2, debit=100, credit=0)
        subjects = {item.subject for item in invariants.check_all() if item.invariant == "I1"}
        assert {f"TrialBalance@{level}" for level in (1, 2, 3, 4)} <= subjects
        transaction.set_rollback(True)
    assert invariants.check_all() == []


def test_R61_I2_reports_a_sequence_that_disagrees_with_its_entries(books):
    for _ in range(2):
        entry(books.fm, [("54201", 10, 0), ("11102", 0, 10)])
    with transaction.atomic():
        # قيد متوازن برقم صحيح لكن السلسلة لم تتقدم: الرقم التالي سيتكرر.
        raw_entry(books.fm, 3, debit=10, credit=10)
        found = [item for item in invariants.check_all() if item.invariant == "I2"]
        assert len(found) == 1 and "السلسلة تقف عند 2" in found[0].message
        transaction.set_rollback(True)
    with transaction.atomic():
        Sequence.objects.update(last_value=7)
        found = [item for item in invariants.check_all() if item.invariant == "I2"]
        assert len(found) == 1 and "السلسلة تقف عند 7" in found[0].message
        transaction.set_rollback(True)
    assert invariants.check_all() == []


def test_R61_nightly_check_notifies_the_finance_manager_and_the_auditor(books):
    entry(books.fm, [("54201", 10, 0), ("11102", 0, 10)])
    assert invariants.nightly_check in jobs.DAILY
    jobs.run_daily(force=True)
    assert not Notification.objects.filter(kind="INVARIANT_BROKEN").exists()
    with transaction.atomic():
        raw_entry(books.fm, 3, debit=100, credit=60)
        jobs.run_daily(force=True)
        told = Notification.objects.filter(kind="INVARIANT_BROKEN")
        assert {note.user for note in told} == {books.fm, books.auditor}
        assert "I1" in told[0].body and "I2" in told[0].body
        transaction.set_rollback(True)
