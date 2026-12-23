"""I7 (القسم 22.1، R61): بطاقات كل حساب أصل ثابت تساوي رصيده. فحص البطاقات من I10 في `recovery`."""

from core.invariants import Violation, invariant
from registers import assets


@invariant("I7")
def asset_cards_match_ledger(using: str) -> list[Violation]:
    return [
        Violation(
            "I7",
            f"Account#{row.account.code}",
            f"رصيد الحساب {row.account.code} {row.ledger}، ومجموع بطاقاته {row.cards}.",
        )
        for row in assets.match(using)
        if row.difference
    ]
