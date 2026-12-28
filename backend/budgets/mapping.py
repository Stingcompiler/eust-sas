"""بند الموازنة الذي يحمله حساب في سنة (R49).

لكل موازنة خريطتها (`BudgetAccountMap`): تُنسخ من ربط الحسابات عند إنشائها وتتبعه حتى اعتمادها،
ثم تثبت. بعد الاعتماد يُضاف إليها حساب جديد فقط، ولا يُغيَّر ربط حساب قائم: تغيير
`Account.budget_item` يسري على موازنة السنة التالية (القسم 12.1).

الحساب القائم إما في الخريطة ببنده، وإما معفى عند الاعتماد فيُسجَّل إعفاؤه (`BudgetExemptAccount`)
ويبقى بلا بند في سنتها ولو رُبط بعدها. الجديد ما ليس في أيهما: استُحدث بعد الاعتماد، أو كان
محجوزاً معطَّلاً بلا ربط ولا إعفاء وفُعّل بعده.

سنة بلا موازنة معتمدة: البند هو الربط الحالي للحساب مؤقتاً (القسم 15.5). لا صرف فيها على بند
قبل اعتماد موازنتها (R45)، فلا يثبت على سطر قيد إلا ما في خريطة معتمدة.
"""

from django.db.models import Q

from accounts.models import Account, AccountKind, AccountType
from budgets.models import (
    Budget,
    BudgetAccountMap,
    BudgetExemptAccount,
    BudgetItem,
    BudgetStatus,
)


def approved_budget(fiscal_year) -> Budget | None:
    if fiscal_year is None:
        return None
    return Budget.objects.filter(fiscal_year=fiscal_year, status=BudgetStatus.APPROVED).first()


def _current(account: Account) -> int | None:
    if not account.budget_linkable or account.budget_exempt:
        return None
    return account.budget_item_id


def item_ids_for(accounts, fiscal_year) -> dict[int, int | None]:
    """بند كل حساب في السنة، بمعرّف الحساب. None: الحساب لا يحمل بنداً."""
    accounts = list(accounts)
    budget = approved_budget(fiscal_year)
    if budget is None:
        return {account.pk: _current(account) for account in accounts}
    mapped = dict(
        BudgetAccountMap.objects.filter(
            budget=budget, account_id__in=[a.pk for a in accounts]
        ).values_list("account_id", "item_id")
    )
    return {account.pk: mapped.get(account.pk) for account in accounts}


def item_for(account, fiscal_year) -> BudgetItem | None:
    item_id = item_ids_for([account], fiscal_year)[account.pk]
    return BudgetItem.objects.get(pk=item_id) if item_id is not None else None


def _linked_accounts():
    """الحسابات المربوطة ببند الآن: مصروف أو أصل ثابت، غير معفى (R25)."""
    return Account.objects.filter(
        Q(type=AccountType.EXPENSE) | Q(kind=AccountKind.FIXED_ASSET),
        is_postable=True,
        budget_exempt=False,
        budget_item__isnull=False,
    )


def resync(budget: Budget) -> None:
    """خريطة موازنة لم تُعتمد تطابق ربط الحسابات الحالي. تُستدعى عند الإنشاء والإرسال والاعتماد."""
    if budget.status == BudgetStatus.APPROVED:
        raise ValueError("خريطة الموازنة المعتمدة ثابتة (R49).")
    budget.account_map.all().delete()
    forget_exemptions(budget)
    BudgetAccountMap.objects.bulk_create(
        BudgetAccountMap(budget=budget, account_id=account_id, item_id=item_id)
        for account_id, item_id in _linked_accounts().values_list("pk", "budget_item_id")
    )


def record_exemptions(budget: Budget) -> None:
    """يسجّل الحسابات المعفاة الآن وليست في خريطة الموازنة. تُستدعى لحظة الاعتماد."""
    exempt = (
        Account.objects.filter(
            Q(type=AccountType.EXPENSE) | Q(kind=AccountKind.FIXED_ASSET),
            is_postable=True,
            budget_exempt=True,
        )
        .exclude(pk__in=budget.account_map.values("account_id"))
        .exclude(pk__in=budget.exempt_accounts.values("account_id"))
    )
    BudgetExemptAccount.objects.bulk_create(
        BudgetExemptAccount(budget=budget, account_id=pk)
        for pk in exempt.values_list("pk", flat=True)
    )


def forget_exemptions(budget: Budget) -> None:
    """موازنة لم تُعتمد لا إعفاء مثبَّتاً لها: يُسجَّل من جديد عند اعتمادها."""
    budget.exempt_accounts.all().delete()


def account_changed(account: Account) -> None:
    """بعد إضافة حساب أو تعديل ربطه: الموازنات غير المعتمدة تتبعه، والمعتمدة تأخذ الجديد وحده."""
    item_id = _current(account)
    for budget in Budget.objects.exclude(fiscal_year__status="CLOSED"):
        rows = BudgetAccountMap.objects.filter(budget=budget, account=account)
        if budget.status == BudgetStatus.APPROVED:
            exempt = BudgetExemptAccount.objects.filter(budget=budget, account=account)
            if item_id is not None and not rows.exists() and not exempt.exists():
                BudgetAccountMap.objects.create(budget=budget, account=account, item_id=item_id)
            continue
        if item_id is None:
            rows.delete()
        else:
            BudgetAccountMap.objects.update_or_create(
                budget=budget, account=account, defaults={"item_id": item_id}
            )
