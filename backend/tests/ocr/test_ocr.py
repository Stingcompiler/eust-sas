"""قراءة المستندات (القسم 19.3) بمزوّد وهمي، و R16: لا شيء يُحفظ بلا مراجعة بشرية."""

import json
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

import anthropic
import httpx2
import pytest
from freezegun import freeze_time

from core import attachments, jobs, time
from core.models import Job, JobStatus, OrgSettings
from ocr import providers, services
from ocr.models import OcrDocument, OcrStatus
from ocr.providers import OcrResult, Suggested
from tests.factories import PDF_BYTES, client_for, pdf
from tests.vouchers import flow
from vouchers.models import Voucher

D = Decimal
FULL = OcrResult(
    raw_text="فاتورة رقم 77",
    fields={
        "date": Suggested("2031-03-05", D("0.95")),
        "amount": Suggested("1,250.5", D("0.79")),
        "party": Suggested("مكتبة  الاختبار", D("0.80")),
        "description": Suggested("أوراق طباعة", D("0.9")),
        "doc_no": Suggested("77", D("1")),
    },
)


class Fake:
    """مزوّد وهمي: ما يعيده أو يرفعه يحدده الاختبار، ويعدّ نداءاته."""

    answers: list = []
    calls: list[str] = []

    @staticmethod
    def configured() -> bool:
        return True

    def extract(self, file_path: str) -> OcrResult:
        Fake.calls.append(file_path)
        answer = Fake.answers.pop(0) if Fake.answers else FULL
        if isinstance(answer, BaseException):
            raise answer
        return answer


@pytest.fixture
def fake(monkeypatch, settings):
    settings.OCR_PROVIDER = "vision_api"
    monkeypatch.setitem(providers.PROVIDERS, "vision_api", Fake)
    Fake.answers, Fake.calls = [], []
    return Fake


def send(client, content: bytes = PDF_BYTES):
    return client.post("/api/ocr/documents/", {"file": pdf(content=content)})


def test_R16_a_suggestion_is_never_saved_without_a_person(books, fake):
    """رفع، ثم اقتراح، ثم تأكيد: لا سند يُنشأ ولا يتغير حتى يحفظه المستخدم."""
    client = client_for(books.clerk)
    made = send(client)
    assert made.status_code == 201, made.content.decode()
    document = made.json()
    assert document["status"] == "QUEUED" and document["provider"] == "vision_api"
    assert all(value is None for value in document["suggestions"].values())

    assert jobs.run_once()
    path = f"/api/ocr/documents/{document['id']}/"
    read = client.get(path).json()
    assert read["status"] == "DONE" and read["raw_text"] == "فاتورة رقم 77"
    # المبلغ نص بخانتين، وما ثقته دون 0.8 معلَّم ليُراجع.
    assert read["suggestions"]["amount"] == {"value": "1250.50", "low": True}
    assert read["suggestions"]["party"] == {"value": "مكتبة الاختبار", "low": False}
    assert read["suggestions"]["date"] == {"value": "2031-03-05", "low": False}
    assert not Voucher.objects.exists()

    # التأكيد: يحفظ المستخدم السند بما رآه، ثم يأخذ السند الملف نفسه.
    voucher = flow.draft_payment(
        books.clerk, [flow.row("51201", "1250.50")], description="أوراق طباعة", attached=False
    )
    linked = client.post(
        f"/api/vouchers/{voucher.pk}/attachments/",
        {"attachment": document["file"]["id"]},
        content_type="application/json",
    )
    assert linked.status_code in (200, 201), linked.content.decode()
    assert [row["id"] for row in linked.json()["attachments"]] == [document["file"]["id"]]


def test_connection_failure_keeps_the_job_queued(books, fake):
    """عند تعذر الاتصال تبقى المهمة في الطابور مهما طال، ثم تُقرأ."""
    fake.answers = [providers.Unreachable("لا اتصال")] * 8
    client = client_for(books.clerk)
    document = send(client).json()
    start = time.now()
    for step in range(8):
        with freeze_time(start + timedelta(minutes=5 * step)):
            assert jobs.run_once()
            job = Job.objects.get(kind=services.JOB)
            assert job.status == JobStatus.QUEUED and job.attempts == 0
            assert job.run_after > time.now() and job.error == "لا اتصال"
            assert not jobs.run_once()
    assert OcrDocument.objects.get(pk=document["id"]).status == OcrStatus.QUEUED
    with freeze_time(start + timedelta(minutes=60)):
        assert jobs.run_once()
    assert OcrDocument.objects.get(pk=document["id"]).status == OcrStatus.DONE
    assert Job.objects.get(kind=services.JOB).status == JobStatus.DONE


def test_a_rejected_file_fails_with_a_reason(books, fake):
    fake.answers = [providers.Rejected("الملف أكبر مما تقبله خدمة القراءة.")]
    client = client_for(books.clerk)
    document = send(client).json()
    jobs.run_once()
    read = client.get(f"/api/ocr/documents/{document['id']}/").json()
    assert read["status"] == "FAILED" and "أكبر" in read["error"]
    assert not jobs.run_once() and len(fake.calls) == 1


def test_an_unusable_reply_stops_after_the_attempts(books, fake):
    fake.answers = [RuntimeError("bad reply")] * 5
    document = services.upload(books.clerk, pdf())
    start = time.now()
    for step in range(5):
        with freeze_time(start + timedelta(minutes=10 * step)):
            assert jobs.run_once()
            document.refresh_from_db()
            assert document.status == (OcrStatus.FAILED if step == 4 else OcrStatus.QUEUED)
    # رسالة النظام للمستخدم، لا نص الاستثناء.
    assert "bad reply" not in document.error


def test_a_finished_document_is_not_read_again(books, fake):
    """المهمة تُعاد دون ضرر (ARCHITECTURE 8)."""
    services.upload(books.clerk, pdf())
    jobs.run_once()
    job = Job.objects.get(kind=services.JOB)
    services.extract(job)
    assert len(fake.calls) == 1


def test_values_that_do_not_fit_are_dropped(books, fake):
    fake.answers = [
        OcrResult(
            raw_text="نص\x00",
            fields={
                "date": Suggested("2031-02-31", D("0.9")),
                "amount": Suggested("ألف", D("0.9")),
                "party": Suggested("   ", D("0.9")),
                "doc_no": Suggested("9" * 300, D("7")),
            },
        )
    ]
    document = services.upload(books.clerk, pdf())
    jobs.run_once()
    document.refresh_from_db()
    assert document.fields == {"doc_no": {"value": "9" * 100, "confidence": "1.00"}}
    assert document.raw_text == "نص"


def test_duplicate_is_flagged_and_names_only_visible_vouchers(books, fake):
    first = attachments.store(books.clerk, pdf())
    voucher = flow.draft_payment(
        books.clerk, [flow.row("51201", "10")], description="فاتورة سابقة", attached=False
    )
    client_for(books.clerk).post(
        f"/api/vouchers/{voucher.pk}/attachments/",
        {"attachment": first.pk},
        content_type="application/json",
    )
    mine = send(client_for(books.clerk)).json()
    assert [row["id"] for row in mine["duplicate"]["vouchers"]] == [voucher.pk]
    # غيره يعرف أن الملف رُفع، ولا يعرف سنداً لا يراه.
    other = send(client_for(books.payroll)).json()
    assert other["duplicate"] is not None and other["duplicate"]["vouchers"] == []
    fresh = send(client_for(books.clerk), PDF_BYTES + b"other").json()
    assert fresh["duplicate"] is None


def test_only_the_uploader_reads_it(books, fake):
    document = send(client_for(books.clerk)).json()
    path = f"/api/ocr/documents/{document['id']}/"
    assert client_for(books.fm).get(path).status_code == 404
    assert send(client_for(books.viewer)).status_code == 403
    assert send(client_for(books.admin)).status_code == 403


# ---------- اختيار المزوّد ----------


@pytest.fixture
def keys(settings):
    settings.OCR_PROVIDER = ""
    settings.OCR_API_URL = settings.OCR_API_KEY = settings.OCR_MODEL = ""

    def fill():
        settings.OCR_API_URL = "http://ocr.test"
        settings.OCR_API_KEY = "test-key"
        settings.OCR_MODEL = "test-model"

    return fill


def test_without_keys_the_image_is_shown_and_nothing_is_queued(books, keys):
    document = send(client_for(books.clerk)).json()
    assert document["provider"] == "manual" and document["status"] == "DONE"
    assert not Job.objects.filter(kind=services.JOB).exists()


def test_provider_choice(books, keys, settings):
    assert providers.active() == "manual"
    keys()
    assert providers.active() == "vision_api"
    settings.OCR_PROVIDER = "manual"
    assert providers.active() == "manual"
    client = client_for(books.admin)
    org = {"name": "كلية", "base_currency_label": "جنيه"}
    saved = client.put(
        "/api/admin/org/", {**org, "ocr_provider": "vision_api"}, content_type="application/json"
    ).json()
    # اختيار مدير النظام قبل متغير البيئة.
    assert saved["ocr_active"] == "vision_api" and saved["ocr_provider"] == "vision_api"
    # حفظ الاسم وحده لا يمس الاختيار.
    again = client.put("/api/admin/org/", org, content_type="application/json").json()
    assert again["ocr_provider"] == "vision_api"
    settings.OCR_API_KEY = ""
    assert providers.active() == "manual"
    # المفتاح لا يخرج في أي رد.
    assert "test-key" not in json.dumps(saved)
    assert OrgSettings.load().ocr_provider == "vision_api"


# ---------- الخدمة السحابية، بلا شبكة ----------


def _reply(stop_reason="end_turn", **changes):
    body = {
        "raw_text": "نص",
        **{name: {"value": None, "confidence": 0} for name in providers.FIELDS},
        "amount": {"value": "10.10", "confidence": 0.9},
        **changes,
    }
    text = SimpleNamespace(type="text", text=json.dumps(body))
    thought = SimpleNamespace(type="thinking", thinking="")
    return SimpleNamespace(stop_reason=stop_reason, content=[thought, text])


@pytest.fixture
def cloud(keys, monkeypatch, tmp_path):
    """عميل وهمي مكان عميل الخدمة: يحفظ الطلب ويعيد ما يحدده الاختبار."""
    keys()
    seen = SimpleNamespace(answer=_reply(), client=None, request=None)

    def make(**options):
        seen.client = options

        def create(**request):
            seen.request = request
            if isinstance(seen.answer, Exception):
                raise seen.answer
            return seen.answer

        return SimpleNamespace(messages=SimpleNamespace(create=create))

    monkeypatch.setattr(anthropic, "Anthropic", make)
    path = tmp_path / "scan"
    path.write_bytes(PDF_BYTES)
    seen.read = lambda: providers.VisionApi().extract(str(path))
    seen.path = path
    return seen


def test_cloud_request_and_reply(cloud):
    found = cloud.read()
    assert found.fields == {"amount": Suggested("10.10", D("0.9"))}
    # العنوان والنموذج والمفتاح من البيئة وحدها.
    assert cloud.client["base_url"] == "http://ocr.test"
    assert cloud.client["api_key"] == "test-key"
    assert cloud.request["model"] == "test-model"
    assert cloud.request["messages"][0]["content"][0]["type"] == "document"
    cloud.path.write_bytes(b"\x89PNG\r\n\x1a\nrest")
    cloud.read()
    block = cloud.request["messages"][0]["content"][0]
    assert block["type"] == "image" and block["source"]["media_type"] == "image/png"


def _status(code: int) -> anthropic.APIStatusError:
    request = httpx2.Request("POST", "http://ocr.test/v1/messages")
    return anthropic.APIStatusError("x", response=httpx2.Response(code, request=request), body=None)


def test_cloud_failures(cloud):
    request = httpx2.Request("POST", "http://ocr.test/v1/messages")
    later = [anthropic.APIConnectionError(request=request), *map(_status, (429, 500, 529))]
    for answer in later:
        cloud.answer = answer
        with pytest.raises(providers.Unreachable):
            cloud.read()
    for answer in [*map(_status, (400, 401, 404, 413)), _reply("refusal"), _reply("max_tokens")]:
        cloud.answer = answer
        with pytest.raises(providers.Rejected):
            cloud.read()
    cloud.answer = _reply("schema_enforcement_failed")
    with pytest.raises(RuntimeError):
        cloud.read()


def test_local_reader_guesses_with_low_confidence():
    found = providers.Tesseract().read_fields(
        "فاتورة\nرقم الفاتورة: 123\nالتاريخ ٥/٣/٢٠٣١\nالإجمالي: ١٬٢٥٠٫٥٠"
    )
    assert {name: row.value for name, row in found.fields.items()} == {
        "date": "2031-03-05",
        "amount": "1250.50",
        "doc_no": "123",
    }
    assert all(row.confidence < services.LOW_CONFIDENCE for row in found.fields.values())
