"""تغيير حقل في الـ API دون توليد المخطط والأنواع يُفشل الفحص المستمر (قبول المرحلة 0)."""

import subprocess
import sys

import pytest

from tools import schema_check


def test_committed_schema_matches_generated():
    assert schema_check.matches(), "شغّل make schema"


def test_changing_an_api_field_without_regenerating_fails_the_check(monkeypatch):
    from rest_framework import serializers

    from core.api.schemas import MeUserSerializer

    fields = dict(MeUserSerializer._declared_fields)
    fields["display_name"] = serializers.CharField()
    monkeypatch.setattr(MeUserSerializer, "_declared_fields", fields)
    assert not schema_check.matches()


# الواجهات التي يصف مداها معاملا تاريخ (المراجعة 13).
RANGED = (
    "/api/ledger/trial-balance/",
    "/api/ledger/accounts/{id}/statement/",
    "/api/custody/custodians/{id}/statement/",
)


def test_date_range_parameters_are_described_as_dates():
    paths = schema_check.generate()["paths"]
    for path in RANGED:
        found = {row["name"]: row["schema"] for row in paths[path]["get"]["parameters"]}
        for name in ("date_from", "date_to"):
            assert found.get(name) == {"type": "string", "format": "date"}, (path, name)


@pytest.mark.parametrize("first", ["", "config.urls", "ledger.api"])
def test_schema_is_the_same_when_first_loaded_while_time_is_frozen(first):
    """الاختبارات التي تجمّد الوقت قد تكون أول من يحمّل الواجهات. عملية جديدة لكل ترتيب."""
    load = f"__import__({first!r}, fromlist=['_'])" if first else "pass"
    script = (
        "import os, django\n"
        "os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')\n"
        "django.setup()\n"
        "from freezegun import freeze_time\n"
        f"with freeze_time('2030-03-04'):\n    {load}\n"
        "from tools import schema_check\n"
        "raise SystemExit(0 if schema_check.matches() else 1)\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", script],
        cwd=schema_check.ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr[-1500:]
