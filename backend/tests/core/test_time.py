"""R62: تاريخ اليوم بمنطقة المؤسسة الزمنية من core.time.today() وحدها."""

import datetime
import subprocess
from pathlib import Path

from freezegun import freeze_time
from hypothesis import given, settings
from hypothesis import strategies as st

from core import time
from tools.lint_rules import check_source

BACKEND = Path(__file__).resolve().parents[2]
UTC = datetime.UTC

years = st.integers(min_value=1950, max_value=2150)


@settings(max_examples=25, deadline=None)
@given(year=years)
def test_R62_org_zone_two_hours_ahead_rolls_into_next_year(year):
    # المنطقة تسبق التوقيت العالمي بساعتين، والساعة العالمية قبل منتصف الليل بساعة في آخر يوم.
    instant = datetime.datetime(year, 12, 31, 23, 0, tzinfo=UTC)
    with freeze_time(instant):
        from django.test import override_settings

        with override_settings(ORG_TIME_ZONE="Etc/GMT-2"):
            assert time.today() == datetime.date(year + 1, 1, 1)
        with override_settings(ORG_TIME_ZONE="UTC"):
            assert time.today() == datetime.date(year, 12, 31)


@settings(max_examples=10, deadline=None)
@given(year=years)
def test_R62_default_org_zone_is_khartoum(year):
    from django.conf import settings as dj

    assert dj.ORG_TIME_ZONE == "Africa/Khartoum"
    instant = datetime.datetime(year, 6, 30, 22, 30, tzinfo=UTC)
    with freeze_time(instant):
        assert time.today() == datetime.date(year, 7, 1)
        assert time.now() == instant


def _ruff(source: str, filename: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["ruff", "check", "--quiet", "--no-cache", "--stdin-filename", filename, "-"],
        input=source,
        text=True,
        capture_output=True,
        cwd=BACKEND,
    )


def test_R62_lint_rejects_date_today_outside_core_time():
    source = "from datetime import date\n\n\ndef f():\n    return date.today()\n"
    outside = _ruff(source, "accounts/periods.py")
    assert outside.returncode != 0
    assert "TID251" in outside.stdout
    inside = _ruff(source, "core/time.py")
    assert inside.returncode == 0, inside.stdout


def test_R62_lint_rejects_clock_reads_outside_core_time():
    for snippet in (
        "import datetime\nx = datetime.datetime.now()\n",
        "from django.utils import timezone\nx = timezone.localdate()\n",
        "from django.utils import timezone\nx = timezone.now()\n",
    ):
        assert _ruff(snippet, "vouchers/services.py").returncode != 0, snippet


def test_R62_custom_check_rejects_now_date_outside_core_time():
    source = "from core import time\nx = time.now().date()\n"
    found = check_source(source, Path("budgets/services.py"))
    assert [f.rule for f in found] == ["R62"]
    assert check_source(source, Path("core/time.py")) == []


def test_backend_tree_passes_custom_rules():
    result = subprocess.run(
        ["python", "-m", "tools.lint_rules"], cwd=BACKEND, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stdout


def test_custom_rules_reject_float_and_direct_ledger_writes():
    source = (
        "from ledger.models import JournalEntry\n"
        "x = float('1.5')\n"
        "JournalEntry.objects.create(description='x')\n"
    )
    rules = sorted(f.rule for f in check_source(source, Path("vouchers/services.py")))
    assert rules == ["LEDGER", "MONEY"]
