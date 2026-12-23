"""الترقيم بلا فجوات (R7).

الرقم يؤخذ داخل معاملة الترحيل وصفّ السلسلة مقفل حتى تثبيتها: معاملتان لا تأخذان الرقم نفسه،
ومعاملة تتراجع تعيد رقمها فلا تترك فجوة. لهذا يؤخذ الرقم آخراً، بعد كل فحص قد يرفض.
"""

from django.db import connection

from ledger.models import Sequence


def entry_key(year: int) -> str:
    return f"JE-{year}"


def take(key: str) -> int:
    if not connection.in_atomic_block:
        raise RuntimeError("الرقم يؤخذ داخل معاملة الترحيل نفسها.")
    Sequence.objects.bulk_create([Sequence(key=key)], ignore_conflicts=True)
    sequence = Sequence.objects.select_for_update().get(key=key)
    sequence.last_value += 1
    sequence.save(update_fields=["last_value"])
    return sequence.last_value
