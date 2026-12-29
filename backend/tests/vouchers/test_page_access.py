"""القائمة والخادم يقولان شيئاً واحداً لكل حساب (17.1، 17.4، السؤال 290).

من كتب عنوان مسار ليس في قائمته يُرفض. وما يُقرأ من خارج القائمة مذكور هنا بسببه، فلا يُفتح مسار
لدور جديد دون أن يُكتب.
"""

import pytest

from core import nav
from core.roles import Permission, Role
from tests.factories import UserFactory, account, client_for, grant

OVERSEERS = {"dean", "vice", "fm", "auditor"}
CLERKS = {"treasurer", "clerk", "payroll", "revenue"}
VIEWERS = {"viewer", "details", "salaries"}
EVERYONE = OVERSEERS | CLERKS | VIEWERS | {"admin", "dormant", "nobody"}

# بند القائمة، ومسار القراءة الذي تفتحه شاشته.
READS = {
    "dashboard": "/api/dashboard/",
    "inbox": "/api/inbox/",
    "vouchers": "/api/vouchers/",
    "payroll": "/api/payroll/runs/",
    "payroll-records": "/api/payroll/records/",
    "advances": "/api/payroll/advances/",
    "custody": "/api/custody/custodians/",
    "confirmations": "/api/confirmations/",
    "delegations": "/api/delegations/",
    "reports": "/api/reports/catalog/",
    "ledger": "/api/ledger/accounts/{bank}/statement/",
    "budget": "/api/budgets/",
    "reserve": "/api/budgets/{year}/reserve/",
    "budget-report": "/api/budgets/{year}/report/",
    "overruns": "/api/reports/overruns/",
    "banking": "/api/banking/",
    "currency": "/api/reports/fc-treasury/",
    "reversals": "/api/reversals/",
    "receivables": "/api/reports/receivables/",
    "deductions-due": "/api/reports/deductions-due/",
    "payees": "/api/payees/",
    "leases": "/api/leases/",
    "assets": "/api/assets/",
    "staff-grades": "/api/payroll/grades/",
    "allowances": "/api/payroll/allowances/",
    "employees": "/api/payroll/employees/",
    "salary-structure": "/api/payroll/structure/",
    "financial-setup": "/api/financial-setup/",
    "accounts": "/api/accounts/",
    "budget-items": "/api/budget-items/",
    "deductions": "/api/deduction-rules/",
    "years": "/api/fiscal-years/",
    "closing": "/api/closing/",
    "history": "/api/history/",
    "financial-policy": "/api/financial-policy/",
    "setup": "/api/admin/setup/",
    "users": "/api/users/",
    "access": "/api/role-assignments/",
    "settings": "/api/admin/org/",
    "backups": "/api/admin/backups/",
    "audit": "/api/audit/",
}
# صلاحيات وثوابت شاشة الأدوار: لها صاحب الشاشة نفسه.
SAME_AS_ACCESS = ("/api/permission-grants/", "/api/access/catalog/")

# يُقرأ وليس في القائمة، بسببه.
BEYOND_MENU = {
    # لوحة الوكيل تقول ما بقي عليه من الإعداد، والعميد والمراجع يتابعانه.
    "financial-setup": {"dean", "vice", "auditor"},
    # قوائم الاختيار في السندات والتقارير (السؤال 41).
    "accounts": CLERKS | VIEWERS,
    "budget-items": CLERKS | VIEWERS,
}
# ما يخص القارئ وحده: مفتوح لكل حساب، وفارغ لمن لا شيء له.
OWN_ONLY = {
    "inbox": {"details"},
    "confirmations": EVERYONE,
    "delegations": EVERYONE,
    "reversals": EVERYONE,
    "reports": {"admin", "dormant", "nobody"},
}


@pytest.fixture
def accounts(office):
    def viewer(name, permission):
        user = UserFactory(username=name, role=Role.VIEWER)
        grant(user, permission)
        return user

    return {
        **{name: getattr(office, name) for name in OVERSEERS | CLERKS | {"admin", "viewer"}},
        "details": viewer("details", Permission.VIEW_DETAILS),
        "salaries": viewer("salaries", Permission.VIEW_PAYROLL),
        "dormant": office.fm_deputy,
        "nobody": UserFactory(username="nobody", role=None),
    }


def _rows(body) -> list:
    if isinstance(body, list):
        return body
    return [row for value in body.values() if isinstance(value, list) for row in value]


def test_R52_every_account_reads_what_its_menu_shows_and_no_more(office, accounts):
    clients = {name: client_for(user) for name, user in accounts.items()}
    menus = {
        name: {
            item["key"]
            for group in client.get("/api/auth/me/").json()["nav"]
            for item in group["items"]
        }
        for name, client in clients.items()
    }
    years = clients["dean"].get("/api/fiscal-years/").json()
    year = max(row["year"] for row in _rows(years))
    wrong = []
    for key, path in READS.items():
        path = path.format(bank=account("11104").pk, year=year)
        shown = {name for name, keys in menus.items() if key in keys}
        opened = {}
        for name, client in clients.items():
            response = client.get(path)
            assert response.status_code in (200, 403), (name, path, response.status_code)
            if response.status_code == 200:
                opened[name] = response.json()
        own = OWN_ONLY.get(key, set())
        expected = shown | BEYOND_MENU.get(key, set())
        for name in EVERYONE:
            if name in expected and name not in opened:
                wrong.append(f"{name} لا يفتح {path}")
            if name not in expected and name in opened and name not in own:
                wrong.append(f"{name} يفتح {path}")
            if name not in expected and name in own and name in opened and _rows(opened[name]):
                wrong.append(f"{name} يرى في {path} ما ليس له")
    assert wrong == []
    for path in SAME_AS_ACCESS:
        opened = {n for n, client in clients.items() if client.get(path).status_code == 200}
        assert opened == {"admin"}, path


def test_every_menu_item_is_checked():
    keys = {key for _, _, items in nav._CATALOG for key, *_ in items}
    assert keys == set(READS)
