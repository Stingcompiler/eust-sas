"""ما يضيفه تطبيق فوق السندات إلى مسارها، فلا تستورده السندات.

كشف المرتبات والسلف (المرحلة 7) سندات بالمسار نفسه: الإرسال والاعتماد والصرف في `services` وحدها.
ما يخصهما من حسبة وفحص وأثر يُسجَّل هنا، ويُستدعى داخل معاملة الإجراء نفسها.
"""

import datetime


class Extension:
    """كل دالة اختيارية، وافتراضها لا شيء."""

    def compute(self, draft, on_date: datetime.date, stored: bool):
        """حسبة سند لا تكفيه سطوره (كشف المرتبات). None: الحسبة العادية.

        `stored`: بالاستقطاعات المحفوظة مع السند، لا بقواعد `on_date`.
        """
        return None

    def problems(self, draft) -> list:
        """مخالفات تُضاف إلى `rules.problems`."""
        return []

    def net_problems(self, draft_type: str, computed) -> list | None:
        """بدل `rules.net_problems` لهذا النوع. None: القاعدة العادية."""
        return None

    def gate(self, voucher, station: str) -> None:
        """يرفع خطأ إن كان السند لا يُرسل أو لا يُوافَق عليه أو لا يُصرف عند هذه المحطة."""

    def written(self, voucher, draft) -> None:
        """بعد حفظ المسودة وسطورها الجديدة. سطورها القديمة حُذفت بما تعلّق بها."""

    def store(self, voucher, computed) -> None:
        """بعد حفظ سطور الحسبة الجديدة: عند الإرسال وإعادة الحسبة والترحيل."""

    def posted(self, voucher) -> None:
        """بعد القيد والرقم، في المعاملة نفسها."""

    def replaced(self, original, voucher) -> None:
        """بدل `posted` لتصحيح أرصدة افتتاحية رُحّل: `original` عُكس كله و`voucher` حل محله.

        ما أنشأه ترحيل الأصل (سلف قائمة، بطاقات أصول) يبقى إن لم يتغير، ويُستبدل إن تغيّر.
        """
        self.posted(voucher)

    def cancelled(self, voucher) -> None:
        """بعد إلغاء سند أُرسل ولم يُرحَّل."""

    def snapshot(self, voucher, computed) -> dict:
        """ما يُضاف إلى لقطة النسخة (R48)."""
        return {}

    def reversal_handler(self, voucher):
        """من يعكس سنداً لا تكفي سطوره (كشف المرتبات يُعكس لموظف بعينه). None: العكس بالسطور.

        يعيد كائناً له: `units` و`amount_of` و`lock` و`build` و`apply` و`all_reversed`
        (`vouchers.reversal`).
        """
        return None


_registered: list[Extension] = []


def register(extension: Extension) -> None:
    _registered.append(extension)


def compute(draft, on_date, stored):
    for item in _registered:
        found = item.compute(draft, on_date, stored)
        if found is not None:
            return found
    return None


def problems(draft) -> list:
    return [problem for item in _registered for problem in item.problems(draft)]


def net_problems(draft_type, computed) -> list | None:
    for item in _registered:
        found = item.net_problems(draft_type, computed)
        if found is not None:
            return found
    return None


def gate(voucher, station) -> None:
    for item in _registered:
        item.gate(voucher, station)


def written(voucher, draft) -> None:
    for item in _registered:
        item.written(voucher, draft)


def store(voucher, computed) -> None:
    for item in _registered:
        item.store(voucher, computed)


def posted(voucher) -> None:
    for item in _registered:
        item.posted(voucher)


def replaced(original, voucher) -> None:
    for item in _registered:
        item.replaced(original, voucher)


def cancelled(voucher) -> None:
    for item in _registered:
        item.cancelled(voucher)


def snapshot(voucher, computed) -> dict:
    extra = {}
    for item in _registered:
        extra.update(item.snapshot(voucher, computed))
    return extra


def reversal_handler(voucher):
    for item in _registered:
        found = item.reversal_handler(voucher)
        if found is not None:
            return found
    return None
