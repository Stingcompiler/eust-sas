"""سلاسل ترقيم السندات (R7، R20): لكل نوع سلسلة داخل سنة قيده، ولأوامر الدفع سلسلتها."""

from ledger import numbering
from vouchers.models import VoucherType

_PREFIX = {
    VoucherType.PAYMENT: "PAY",
    VoucherType.PAYROLL: "PRL",
    VoucherType.RECEIPT: "REC",
    VoucherType.TRANSFER: "TRF",
    VoucherType.ADVANCE: "ADV",
    VoucherType.CUSTODY_ISSUE: "CUI",
    VoucherType.CUSTODY_SETTLEMENT: "CUS",
    VoucherType.BANK_CHARGE: "BCH",
    VoucherType.FC_CONVERSION: "FCC",
    VoucherType.JOURNAL: "JV",
}


def voucher_key(kind: str, year: int) -> str:
    return f"{_PREFIX[kind]}-{year}"


def order_key(year: int) -> str:
    return f"PO-{year}"


def take_number(kind: str, year: int) -> int:
    return numbering.take(voucher_key(kind, year))


def take_order(year: int) -> int:
    return numbering.take(order_key(year))
