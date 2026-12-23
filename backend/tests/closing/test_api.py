"""مسارات الإقفال وصلاحياتها (القسم 15، D30): الطلب والمراجعة والتأكيد بمفتاح عدم التكرار."""

import json

from accounts.models import FiscalYear, YearStatus
from closing import services as closing
from closing.models import ClosingEntry, ClosingStage, ClosingStatus, YearClosing
from core.models import Notification
from core.roles import Permission
from tests.closing import helpers
from tests.factories import client_for, grant, upload
from tests.vouchers.flow import refused, swap_roles

EVERYONE = (
    "dean",
    "vice",
    "fm",
    "auditor",
    "treasurer",
    "clerk",
    "revenue",
    "payroll",
    "viewer",
    "admin",
)
READERS = ("dean", "vice", "fm", "auditor")


def _no_float(value) -> bool:
    """لا float في الرد: كل مبلغ نص (ARCHITECTURE 3.1)."""
    if isinstance(value, dict):
        return all(_no_float(item) for item in value.values())
    if isinstance(value, list):
        return all(_no_float(item) for item in value)
    return not isinstance(value, float)


def _send(client, url: str, body: dict | None = None, key: str | None = None):
    extra = {"HTTP_IDEMPOTENCY_KEY": f"closing-{key}"} if key else {}
    return client.post(url, json.dumps(body or {}), content_type="application/json", **extra)


def _summary(client, year: int) -> dict:
    body = client.get("/api/closing/").json()
    return next(row for row in body["years"] if row["year"] == year)


def test_closing_screens_are_read_by_oversight_roles_and_written_by_their_owners(college):
    year = college.year
    paths = ("/api/closing/", f"/api/closing/years/{year}/")
    for name in EVERYONE:
        client = client_for(getattr(college, name))
        for path in paths:
            response = client.get(path)
            assert response.status_code == (200 if name in READERS else 403), (name, path)
            assert _no_float(response.json())
    viewer = client_for(college.viewer)
    grant(college.viewer, Permission.VIEW_DETAILS)
    assert viewer.get(paths[1]).status_code == 200
    assert client_for(college.fm).get("/api/closing/years/1990/").status_code == 404

    # الطلب للمدير المالي وحده.
    body = {"stage": "SOFT", "acknowledged": True}
    for name in EVERYONE:
        if name == "fm":
            continue
        response = _send(
            client_for(getattr(college, name)), f"{paths[1]}requests/", body, f"request-{name}"
        )
        assert response.status_code == 403, name
    assert not YearClosing.objects.exists()
    row = helpers.request(college, year)
    # المراجعة للمراجع الداخلي، والتأكيد للعميد، والسحب للمدير المالي.
    for name in EVERYONE:
        client = client_for(getattr(college, name))
        if name != "auditor":
            answer = _send(
                client, f"/api/closing/requests/{row.pk}/review/", {"approve": True}, f"r-{name}"
            )
            assert answer.status_code == 403, name
        if name != "dean":
            answer = _send(
                client, f"/api/closing/requests/{row.pk}/decide/", {"confirm": True}, f"d-{name}"
            )
            assert answer.status_code == 403, name
        if name != "fm":
            answer = _send(client, f"/api/closing/requests/{row.pk}/withdraw/")
            assert answer.status_code == 403, name
    row.refresh_from_db()
    assert row.status == ClosingStatus.PENDING_AUDITOR
    # العميد لا يؤكد قبل مراجعة المراجع.
    answer = _send(
        client_for(college.dean), f"/api/closing/requests/{row.pk}/decide/", {"confirm": True}, "x"
    )
    assert (answer.status_code, answer.json()["code"]) == (409, "REQUEST_NOT_PENDING")
    withdrawn = _send(client_for(college.fm), f"/api/closing/requests/{row.pk}/withdraw/")
    assert withdrawn.status_code == 200 and withdrawn.json()["pending"] is None


def test_soft_then_final_close_through_the_api(college):
    year = college.year
    manager, auditor, dean = (client_for(getattr(college, n)) for n in ("fm", "auditor", "dean"))
    url = f"/api/closing/years/{year}/"

    overview = manager.get("/api/closing/").json()
    assert [
        (row["year"], row["status"], row["next_stage"], row["actions"]) for row in overview["years"]
    ] == [
        (year + 1, "OPEN", None, []),
        (year, "OPEN", "SOFT", ["REQUEST_SOFT"]),
    ]
    detail = manager.get(url).json()
    assert (detail["blockers"], detail["entries"], detail["requests"]) == ([], [], [])
    assert [row["account"]["code"] for row in detail["notes"]["deductions"]] == ["21103", "21105"]

    body = {"stage": "SOFT", "acknowledged": True}
    assert _send(manager, f"{url}requests/", body).json()["code"] == "IDEMPOTENCY_KEY_REQUIRED"
    refused_ = _send(manager, f"{url}requests/", {"stage": "SOFT", "acknowledged": False}, "no")
    assert (refused_.status_code, refused_.json()["code"]) == (400, "CLOSING_NOTES_UNACKNOWLEDGED")
    first = _send(manager, f"{url}requests/", body, "soft-request")
    assert first.status_code == 201
    pending = first.json()["pending"]
    assert (pending["stage"], pending["status"]) == ("SOFT", "PENDING_AUDITOR")
    assert pending["acknowledged"]["deductions"] == detail["notes"]["deductions"]
    assert first.json()["actions"] == ["WITHDRAW"]
    # إعادة الطلب بالمفتاح نفسه لا تنشئ طلباً ثانياً.
    again = _send(manager, f"{url}requests/", body, "soft-request")
    assert (again.status_code, again["Idempotent-Replay"]) == (201, "true")
    assert YearClosing.objects.count() == 1
    assert Notification.objects.filter(user=college.auditor, kind="YEAR_CLOSING").count() == 1

    assert _summary(auditor, year)["actions"] == ["REVIEW"]
    assert _summary(dean, year)["actions"] == []
    reviewed = _send(
        auditor, f"/api/closing/requests/{pending['id']}/review/", {"approve": True}, "review"
    )
    assert (reviewed.status_code, reviewed.json()["pending"]["status"]) == (200, "PENDING_DEAN")
    assert _summary(dean, year)["actions"] == ["DECIDE"]

    decide = f"/api/closing/requests/{pending['id']}/decide/"
    done = _send(dean, decide, {"confirm": True}, "soft-confirm")
    assert done.status_code == 200
    closed = done.json()
    assert (closed["status"], closed["next_stage"], closed["pending"]) == (
        "SOFT_CLOSED",
        "FINAL",
        None,
    )
    [entry] = closed["entries"]
    assert (entry["kind"], entry["total"], entry["supplementary"], entry["trigger"]) == (
        "CLOSING",
        "2100000.00",
        False,
        None,
    )
    assert entry["date"] == closed["end_date"]
    assert _no_float(closed)
    # التأكيد المكرر بالمفتاح نفسه لا يولّد قيداً ثانياً.
    replay = _send(dean, decide, {"confirm": True}, "soft-confirm")
    assert replay["Idempotent-Replay"] == "true" and replay.json() == closed
    assert ClosingEntry.objects.count() == 1
    other = _send(dean, decide, {"confirm": True}, "another-key")
    assert (other.status_code, other.json()["code"]) == (409, "REQUEST_NOT_PENDING")

    # الإقفال النهائي بتقرير المراجع الخارجي مرفقاً.
    final = {"stage": "FINAL", "acknowledged": True}
    missing = _send(manager, f"{url}requests/", final, "final-no-report")
    assert (missing.status_code, missing.json()["code"]) == (400, "ATTACHMENT_REQUIRED")
    report = upload(manager, name="external-audit.pdf")
    asked = _send(manager, f"{url}requests/", {**final, "external_report": report}, "final-1")
    assert asked.status_code == 201
    pending = asked.json()["pending"]
    assert pending["external_report"]["id"] == report
    assert auditor.get(f"/files/{report}/").status_code == 200
    assert client_for(college.clerk).get(f"/files/{report}/").status_code == 404

    # المراجع يعيده بسببه، فينتهي الطلب والسنة كما هي.
    review = f"/api/closing/requests/{pending['id']}/review/"
    bare = _send(auditor, review, {"approve": False}, "return-bare")
    assert (bare.status_code, bare.json()["code"]) == (400, "NOTE_REQUIRED")
    back = _send(auditor, review, {"approve": False, "note": "التقرير ينقصه توقيع"}, "return")
    assert back.status_code == 200 and back.json()["pending"] is None
    assert back.json()["requests"][0]["status"] == "RETURNED"
    assert FiscalYear.objects.get(year=year).status == YearStatus.SOFT_CLOSED

    report = upload(manager, content=b"%PDF-1.4 signed report\n", name="external-audit-2.pdf")
    asked = _send(manager, f"{url}requests/", {**final, "external_report": report}, "final-2")
    number = asked.json()["pending"]["id"]
    _send(auditor, f"/api/closing/requests/{number}/review/", {"approve": True}, "review-2")
    done = _send(dean, f"/api/closing/requests/{number}/decide/", {"confirm": True}, "final-ok")
    assert (done.status_code, done.json()["status"]) == (200, "CLOSED")
    assert (done.json()["next_stage"], done.json()["actions"], done.json()["blockers"]) == (
        None,
        [],
        [],
    )
    assert [row["status"] for row in done.json()["requests"]] == [
        "CONFIRMED",
        "RETURNED",
        "CONFIRMED",
    ]


def test_blocked_closing_lists_every_blocker_through_the_api(college):
    """قيد تسوية أعاد فتح المطابقة بعد الطلب: المراجعة والتأكيد يعيدان فحص الشروط."""
    year = college.year
    manager, auditor = client_for(college.fm), client_for(college.auditor)
    helpers.close(college, year)
    row = helpers.request(college, year, ClosingStage.FINAL)
    ended = FiscalYear.objects.get(year=year).end_date
    from tests.vouchers.flow import row as line

    helpers.adjustment(college, [line("11104", debit=1000), line("41101", credit=1000)], on=ended)
    detail = manager.get(f"/api/closing/years/{year}/").json()
    assert [item["code"] for item in detail["blockers"]] == ["RECONCILIATION_PENDING"]
    assert [item["supplementary"] for item in detail["entries"]] == [False, True]
    assert detail["entries"][1]["trigger"]["year"] == year
    answer = _send(
        auditor, f"/api/closing/requests/{row.pk}/review/", {"approve": True}, "blocked-review"
    )
    assert (answer.status_code, answer.json()["code"]) == (409, "CLOSING_BLOCKED")
    assert [item["code"] for item in answer.json()["details"]["blockers"]] == [
        "RECONCILIATION_PENDING"
    ]
    row.refresh_from_db()
    assert row.status == ClosingStatus.PENDING_AUDITOR


def test_closing_request_is_not_reviewed_or_confirmed_by_whoever_requested_or_reviewed_it(college):
    row = helpers.request(college, college.year)
    # من طلب ثم صار هو المراجع لا يراجع طلبه.
    swap_roles(college.fm, college.auditor)
    with refused("SEGREGATION_VIOLATION", 403):
        closing.review(college.fm, row.pk, approve=True)
    swap_roles(college.fm, college.auditor)
    closing.review(college.auditor, row.pk, approve=True)
    # ومن راجع ثم صار هو العميد لا يؤكد.
    swap_roles(college.auditor, college.dean)
    with refused("SEGREGATION_VIOLATION", 403):
        closing.decide(college.auditor, row.pk, confirm=True)
    swap_roles(college.auditor, college.dean)
    # العميد يعيده بسببه.
    with refused("NOTE_REQUIRED"):
        closing.decide(college.dean, row.pk, confirm=False)
    back = closing.decide(college.dean, row.pk, confirm=False, note="تُستكمل التسويات أولاً")
    assert back.status == ClosingStatus.RETURNED
    assert FiscalYear.objects.get(year=college.year).status == YearStatus.OPEN
    assert Notification.objects.filter(user=college.fm, kind="YEAR_CLOSING").exists()
