"""شكل الكشف والسلف والهيكل كما تُعرض وتُطبع وتُصدَّر. كل رقم مشتق يُحسب هنا أو في الحسبة (R64)."""

from decimal import Decimal

from core import authority, time
from core.models import OrgSettings, User
from core.roles import Role
from payroll import (
    advances,
    compute,
    entitlement,
    grades,
    matching,
    months,
    pay_requests,
    scale,
    sources,
    staff,
)
from payroll.extension import item_label
from payroll.models import (
    AbsenceRecord,
    AdvanceInstallment,
    AmountSource,
    ComponentKind,
    ItemKind,
    OvertimeOrder,
    PayRequestStatus,
    PayrollAdjustment,
    PayrollRun,
    SalaryComponent,
    SourceType,
    StaffAdvance,
    StaffCategory,
    StructureSource,
    VarianceKind,
    VarianceLevel,
)
from payroll.sources import ZERO
from vouchers import present as vouchers
from vouchers.models import EDITABLE, POSTED, WAITING


def employee_ref(employee) -> dict:
    return {
        "id": employee.pk,
        "payee": employee.payee_id,
        "staff_no": employee.staff_no,
        "name": employee.name,
    }


def category_label(category: str) -> str:
    return StaffCategory(category).label if category else "غير مصنَّف"


def _rank(category: str) -> int:
    """الموظفون، ثم هيئة التدريس، ثم من لم يُصنَّف."""
    known = StaffCategory.values
    return known.index(category) if category else len(known)


def employee_class(employee) -> dict:
    return {
        "category": employee.category,
        "category_label": category_label(employee.category),
        "grade": employee.grade_id,
        "grade_name": employee.grade_name,
        "family_status": employee.family_status,
        "family_status_label": employee.get_family_status_display(),
        "admin_position": employee.admin_position_id,
        "admin_position_name": employee.admin_position.name if employee.admin_position else "",
    }


# اسم كل مجموعة بنود في الكشف والهيكل.
_KIND_TITLES = {
    ComponentKind.BASIC: "الراتب الأساسي",
    ComponentKind.SOCIAL_ALLOWANCE: "العلاوات",
    ComponentKind.ALLOWANCE: "البدلات",
}


def by_kind(rows) -> list[dict]:
    """مجموع كل مجموعة بنود، ولو صفراً. `rows`: أزواج (البند، المبلغ)."""
    totals = dict.fromkeys(_KIND_TITLES, ZERO)
    for component, amount in rows:
        totals[component.kind] += amount
    return [
        {"kind": kind, "label": _KIND_TITLES[kind], "amount": amount}
        for kind, amount in totals.items()
    ]


def employee_row(employee) -> dict:
    return {
        **employee_ref(employee),
        **employee_class(employee),
        "hire_date": employee.hire_date,
        "is_active": employee.is_active,
        "salary_account": employee.salary_account,
    }


def _can_edit(user: User, run: PayrollRun) -> bool:
    voucher = run.voucher
    return (
        voucher.created_by_id == user.pk
        and voucher.status in EDITABLE
        and authority.capacity(user).role == Role.PAYROLL_CLERK
    )


def _live(run: PayrollRun) -> bool:
    return run.is_open and run.voucher.status in (*EDITABLE, *WAITING)


def run_summary(run: PayrollRun) -> dict:
    return {
        "id": run.pk,
        "year": run.year,
        "month": run.month,
        "label": months.label(run.period),
        "employees": run.lines.count(),
        "gross_total": run.voucher.gross_total,
        "deductions_total": run.voucher.deductions_total,
        "stale": _live(run) and sources.is_stale(run),
        "voucher": vouchers.summary(run.voucher),
    }


def pay_of(run: PayrollRun) -> compute.RunPay:
    """المسودة بقواعد اليوم، وما أُرسل بما حُفظ معه."""
    editable = run.voucher.status in EDITABLE and run.is_open
    return compute.pay_of(run, time.today(), stored=not editable)


def _attachments(pay: compute.RunPay) -> dict[tuple[str, int], object]:
    """مرفق كل سجل دخل الكشف، ليُفتح من سطره."""
    wanted: dict[str, set[int]] = {}
    for person in pay.employees:
        for item in person.items:
            wanted.setdefault(item.source_type, set()).add(item.source_id)
    found = {}
    models = {
        SourceType.ABSENCE: AbsenceRecord,
        SourceType.OVERTIME: OvertimeOrder,
        SourceType.ADJUSTMENT: PayrollAdjustment,
    }
    for kind, model in models.items():
        rows = model.objects.select_related("attachment").filter(pk__in=wanted.get(kind, ()))
        for row in rows:
            found[(kind, row.pk)] = row.attachment
    return found


def _items(person: compute.EmployeePay, files: dict) -> list[dict]:
    rows = [
        {
            "id": item.pk,
            "kind": item.kind,
            "label": item_label(item),
            "reason": item.reason if item.component is not None else "",
            "account": item.account.code,
            "amount": item.amount,
            "base": None,
            "source_type": item.source_type,
            "source_label": SourceType(item.source_type).label,
            "generated_amount": item.original_amount,
            "edited": item.original_amount is not None,
            "editable": item.source_type == SourceType.STRUCTURE,
            "attachment": files.get((item.source_type, item.source_id)),
        }
        for item in person.items
    ]
    rows += [
        {
            "id": None,
            "kind": row.kind,
            "label": row.rule.name,
            "reason": "",
            "account": row.account.code,
            "amount": row.amount,
            "base": row.base,
            "source_type": SourceType.RULE,
            "source_label": SourceType.RULE.label,
            "generated_amount": None,
            "edited": False,
            "editable": False,
            "attachment": None,
        }
        for row in person.statutory
    ]
    return rows


def _names(person: compute.EmployeePay) -> dict[tuple[str, int | None], str]:
    """اسم كل بند بمصدره، ليُسمّى الفرق باسم خصمه لا بنوعه وحده."""
    names = {(item.source_type, item.source_id): item_label(item) for item in person.items}
    return names | {(SourceType.RULE, row.rule.pk): row.rule.name for row in person.statutory}


def _variance(row: matching.Variance, names: dict[tuple[str, int | None], str]) -> dict:
    return {
        "level": row.level,
        "level_label": VarianceLevel(row.level).label,
        "kind": row.kind,
        "kind_label": VarianceKind(row.kind).label,
        "name": names.get((row.source_type, row.source_id), ""),
        "amount": row.amount,
        "source_type": row.source_type,
        "source_label": SourceType(row.source_type).label if row.source_type else "",
        "explained": row.explained,
    }


def _unexplained(rows: list[matching.Variance], level: str) -> Decimal:
    """مجموع غير المفسَّر في المستوى. تعديلان متعادلان مجموعهما صفر، و`has_unexplained` يبقى."""
    return sum((r.amount for r in rows if r.level == level and not r.explained), ZERO)


def _earning_totals(person: compute.EmployeePay, *, grouped: bool = False) -> list[dict]:
    """أعمدة الاستحقاق: كل بند ناقصاً غيابه، أو كل مجموعة بنود، ثم الإضافي والإضافات."""
    titles = list(_KIND_TITLES)
    totals: dict[str, dict] = {}
    for item in person.items:
        if item.kind != ItemKind.EARNING:
            continue
        component, kind = item.component, ""
        if component is not None:
            kind = component.kind
            if grouped:
                key, label, order = kind, _KIND_TITLES[kind], (0, titles.index(kind), 0)
            else:
                key, label = f"C{component.pk}", component.name
                order = (0, component.position, component.pk)
        elif item.source_type == SourceType.OVERTIME:
            key, label, order = "OVERTIME", "عمل إضافي", (1, 0, 0)
        else:
            key, label, order = "ADDITION", "إضافات", (2, 0, 0)
        row = totals.setdefault(
            key, {"key": key, "label": label, "kind": kind, "order": order, "amount": ZERO}
        )
        row["amount"] += item.amount
    return list(totals.values())


def _deduction_totals(person: compute.EmployeePay) -> list[dict]:
    totals: dict[str, dict] = {}
    for row in person.statutory:
        if row.kind == ItemKind.DEDUCTION:
            kept = totals.setdefault(
                row.rule.code,
                {"key": row.rule.code, "label": row.rule.name, "kind": "", "amount": ZERO},
            )
            kept["amount"] += row.amount
    for item in person.items:
        if item.kind != ItemKind.DEDUCTION:
            continue
        advance = item.source_type == SourceType.INSTALLMENT
        key, label = ("INSTALLMENT", "أقساط سلف") if advance else ("OTHER", "خصوم أخرى")
        kept = totals.setdefault(key, {"key": key, "label": label, "kind": "", "amount": ZERO})
        kept["amount"] += item.amount
    return list(totals.values())


def _columns(people: list[dict], field: str) -> list[dict]:
    """اتحاد أعمدة الموظفين ومجموع كل عمود: البنود بترتيبها، والخصوم بترتيب ظهورها."""
    found: dict[str, dict] = {}
    for person in people:
        for row in person[field]:
            kept = found.setdefault(row["key"], {**row, "amount": ZERO})
            kept["amount"] += row["amount"]
    return sorted(found.values(), key=lambda column: column.get("order", ()))


def _totals(people: list[dict]) -> dict:
    keys = {"structure": "structure_total"} | {
        key: key for key in ("gross", "deductions", "net", "employer")
    }
    return {key: sum((p[source] for p in people), ZERO) for key, source in keys.items()}


# عنوان القسم وعنوان مجموعه.
_GROUP_TITLES = {
    StaffCategory.STAFF: ("الموظفون", "مجموع الموظفين"),
    StaffCategory.FACULTY: ("هيئة التدريس", "مجموع هيئة التدريس"),
    "": ("غير مصنَّفين", "مجموع غير المصنَّفين"),
}


def _groups(people: list[dict]) -> list[dict]:
    """قسم لكل تصنيف في الكشف بمجاميعه (السؤال 293)، بترتيب ظهوره."""
    found: dict[str, list[dict]] = {}
    for person in people:
        found.setdefault(person["category"], []).append(person)
    return [
        {
            "category": category,
            "label": _GROUP_TITLES[category][0],
            "total_label": _GROUP_TITLES[category][1],
            "employees": len(rows),
            "earning_columns": _columns(rows, "earnings_by_component"),
            "kind_columns": _columns(rows, "earnings_by_kind"),
            "deduction_columns": _columns(rows, "deductions_by_kind"),
            "totals": _totals(rows),
        }
        for category, rows in found.items()
    ]


def run_detail(user: User, run: PayrollRun) -> dict:
    pay = pay_of(run)
    source = sources.load(run.period)
    live = _live(run)
    variances = matching.of_run(pay, source) if live else matching.stored(pay)
    files = _attachments(pay)
    people = []
    for person in pay.employees:
        rows = variances[person.line.pk]
        names = _names(person)
        people.append(
            {
                "employee": employee_ref(person.line.employee),
                "category": person.line.category,
                "category_label": category_label(person.line.category),
                "grade_name": person.line.grade_name,
                "structure_total": person.line.structure_total,
                "gross": person.gross,
                "deductions": person.deductions,
                "net": person.net,
                "employer": person.employer,
                "earnings_by_component": _earning_totals(person),
                "earnings_by_kind": _earning_totals(person, grouped=True),
                "deductions_by_kind": _deduction_totals(person),
                "items": _items(person, files),
                "variances": [_variance(row, names) for row in rows],
                "unexplained_gross": _unexplained(rows, VarianceLevel.GROSS),
                "unexplained_net": _unexplained(rows, VarianceLevel.NET),
                "has_unexplained": any(not row.explained for row in rows),
            }
        )
    people.sort(key=lambda row: _rank(row["category"]))
    editable = _can_edit(user, run)
    return {
        "id": run.pk,
        "year": run.year,
        "month": run.month,
        "label": months.label(run.period),
        "generated_at": run.generated_at,
        "computed_on": pay.on_date if pay.fresh else run.computed_on,
        "stale": live and source.fingerprint() != run.sources_sha256,
        "can_edit": editable,
        "employees": people,
        "earning_columns": _columns(people, "earnings_by_component"),
        "kind_columns": _columns(people, "earnings_by_kind"),
        "deduction_columns": _columns(people, "deductions_by_kind"),
        "groups": _groups(people),
        "totals": _totals(people),
        "unexplained_count": sum(1 for p in people if p["has_unexplained"]),
        "left_out": [
            {**employee_ref(row.employee), "has_records": row.has_records}
            for row in source.left_out
        ]
        if live
        else [],
        "deferred": [installment(row) for row in advances.deferred_past(run.period)],
        "structure_changes": [
            structure_change(row) for row in staff.changes_since_last_run(run.period)
        ],
        "voucher": vouchers.detail(user, run.voucher),
    }


def printable(user: User, run: PayrollRun) -> dict:
    org = OrgSettings.load()
    return {
        "org": {"name": org.name, "logo": org.logo_url},
        "printed_at": time.now(),
        "printed_by": user.full_name,
        "run": run_detail(user, run),
    }


# ---------- كشف التأمينات ----------


def insurance(run: PayrollRun) -> dict:
    """وعاء كل موظف وحصته وحصة الكلية ومجموعهما: ما يُورَّد من 21103 عن الشهر."""
    rows = []
    for person in pay_of(run).employees:
        own = [r for r in person.statutory if "INSURANCE_BASE" in r.rule.base_components]
        if not own:
            continue
        employee = sum((r.amount for r in own if r.kind == ItemKind.DEDUCTION), ZERO)
        college = sum((r.amount for r in own if r.kind == ItemKind.EMPLOYER), ZERO)
        rows.append(
            {
                "employee": employee_ref(person.line.employee),
                "base": own[0].base,
                "employee_share": employee,
                "college_share": college,
                "total": employee + college,
            }
        )
    return {
        "run": run.pk,
        "label": months.label(run.period),
        "status_label": run.voucher.get_status_display(),
        "posted": run.voucher.status in POSTED,
        "rows": rows,
        "totals": {
            key: sum((row[key] for row in rows), ZERO)
            for key in ("base", "employee_share", "college_share", "total")
        },
    }


# ---------- الهيكل ----------


def structure_line(line) -> dict:
    return {
        "id": line.pk,
        "component": line.component,
        "amount": line.amount,
        "effective_from": line.effective_from,
        "effective_to": line.effective_to,
    }


def _prepared_by(change) -> str:
    """من أعدّ الطلب. فارغ لقرار سُجّل قبل طلبات الاعتماد."""
    request = getattr(change, "request", None) or getattr(change, "scale", None)
    if request is None or change.allowances_only:
        return ""
    return request.created_by.full_name


def structure_change(change) -> dict:
    return {
        "id": change.pk,
        "decision_ref": change.decision_ref,
        "source": _source(change),
        "effective_from": change.effective_from,
        "note": change.note,
        "created_by": change.created_by.full_name,
        "prepared_by": _prepared_by(change),
        "created_at": change.created_at,
        "attachment": change.attachment,
        "lines": [
            {**row, "employee": employee_ref(row["employee"])} for row in staff.change_rows(change)
        ],
    }


def _pay_change(employee, category: str, grade_name: str, rows) -> dict:
    """مرتب موظف كله قبل وبعد. `rows`: كل مكوّناته، ما تغيّر منها وما لم يتغير."""
    before = sum((row.before for row in rows), ZERO)
    after = sum((row.after for row in rows), ZERO)
    return {
        "employee": employee_ref(employee),
        "category_label": category_label(category),
        "grade_name": grade_name,
        "family_status_label": employee.get_family_status_display(),
        "admin_position_name": employee.admin_position.name if employee.admin_position else "",
        "before": before,
        "after": after,
        "difference": after - before,
        "groups": [
            {**was, "before": was["amount"], "after": will["amount"]}
            for was, will in zip(
                by_kind((row.component, row.before) for row in rows),
                by_kind((row.component, row.after) for row in rows),
                strict=True,
            )
        ],
        "lines": [
            {"component": row.component, "before": row.before, "after": row.after} for row in rows
        ],
    }


def pay_request(request) -> dict:
    """الطلب بما أُرسل، ولو تغيّرت الدرجات بعده."""
    waiting = request.status == PayRequestStatus.PENDING
    grouped: dict[int, list] = {}
    for line in request.lines.select_related(
        "employee__payee", "employee__admin_position", "grade", "component"
    ):
        grouped.setdefault(line.employee_id, []).append(line)
    people = [
        _pay_change(lines[0].employee, lines[0].grade.category, lines[0].grade.name, lines)
        for lines in grouped.values()
    ]
    return {
        "id": request.pk,
        "status": request.status,
        "status_label": request.get_status_display(),
        "decision_ref": request.decision_ref,
        "effective_from": request.effective_from,
        "note": request.note,
        "attachment": request.attachment,
        "created_by": request.created_by.full_name,
        "created_at": request.created_at,
        "decided_by": request.decided_by.full_name if request.decided_by else "",
        "reason": request.reason,
        # تغيّرت درجة أو مبالغها بعد الإرسال: يُرجع ولا يُعتمد.
        "stale": waiting and not pay_requests.is_current(request),
        "people": people,
        "difference": sum((row["difference"] for row in people), ZERO),
    }


def _source(change) -> str:
    """من أين جاء القرار: بدلات، أو هيكل الدرجات، أو أسماء أُرسلت للاعتماد."""
    if change.allowances_only:
        return StructureSource.ALLOWANCES
    return StructureSource.SCALE if hasattr(change, "scale") else StructureSource.PEOPLE


def scale_decision(decision, current: entitlement.Scale | None = None) -> dict:
    """قرار في الهيكل بالدرجات. `current`: الهيكل المعتمد الآن، لطلب ينتظر."""
    rows: dict[tuple, dict] = {}
    items: dict[int, object] = {}
    for line in decision.lines.all():
        items[line.component_id] = line.component
        holder = line.grade or line.admin_position
        row = rows.setdefault(
            (line.grade_id, line.admin_position_id),
            {
                "grade": line.grade_id,
                "name": holder.name,
                "category_label": line.grade.get_category_display()
                if line.grade
                else "وظيفة إدارية",
                "cells": [],
            },
        )
        row["cells"].append(
            {"component": line.component_id, "before": line.before, "after": line.after}
        )
    waiting = decision.status == PayRequestStatus.PENDING
    if current is not None and waiting:
        effect = entitlement.effect(current, scale.proposed(decision, current))
        people, difference, left_out = effect.employees, effect.difference, len(effect.left_out)
    elif decision.change is not None:
        changed = staff.change_rows(decision.change)
        people = len({row["employee"].pk for row in changed})
        difference = sum((row["after"] - row["before"] for row in changed), ZERO)
        left_out = 0
    else:
        people, difference, left_out = 0, ZERO, 0
    return {
        "id": decision.pk,
        "kind": decision.kind,
        "kind_label": decision.get_kind_display(),
        "status": decision.status,
        "status_label": decision.get_status_display(),
        "decision_ref": decision.decision_ref,
        "effective_from": decision.effective_from,
        "note": decision.note,
        "attachment": decision.attachment,
        "created_by": decision.created_by.full_name,
        "created_at": decision.created_at,
        "decided_by": decision.decided_by.full_name if decision.decided_by else "",
        "decided_at": decision.decided_at,
        "reason": decision.reason,
        "stale": current is not None and waiting and not scale.is_current(decision, current),
        "cash_substitute": decision.cash_substitute,
        "items": sorted(items.values(), key=lambda item: (item.position, item.pk)),
        "rows": list(rows.values()),
        "employees": people,
        "difference": difference,
        "left_out": left_out,
    }


def structure() -> dict:
    """الهيكل الراتبي: مبالغ كل درجة المعتمدة، بلا أسماء (السؤال 295)."""
    last, waiting = sources.last_paid_before(), scale.shown()
    return {
        "version": scale.version(allowances=False),
        "last_paid_month": months.first_day(last) if last is not None else None,
        "earliest_month": staff.earliest_open_month(),
        "items": SalaryComponent.objects.filter(
            is_active=True, amount_source=AmountSource.GRADE
        ).exclude(kind=ComponentKind.ALLOWANCE),
        "grades": [
            {
                "id": grade.pk,
                "category": grade.category,
                "name": grade.name,
                "is_active": grade.is_active,
                "holders": grade.holders,
                "amounts": grade.amounts.all(),
                "lines": [
                    {"component": row.component, "amount": row.amount}
                    for row in grade.amounts.all()
                ],
                "groups": by_kind((row.component, row.amount) for row in grade.amounts.all()),
                "total": sum((row.amount for row in grade.amounts.all()), ZERO),
            }
            for grade in grades.catalog()
        ],
        "request": scale_decision(waiting, entitlement.current_scale())
        if waiting is not None
        else None,
    }


def people_pay() -> dict:
    """المرتب الساري هذا الشهر لكل اسم نشط، وما لم يُعتمد منها، وما تغيّر منذ آخر كشف."""
    month = months.of(time.today())
    employees = list(staff.search(active=True))
    lines = staff.current_structure(employees, month)
    standings = {row.employee.pk: row for row in pay_requests.standings(employees)}
    employees.sort(key=lambda row: _rank(row.category))
    rows, proposals = [], []
    for employee in employees:
        standing = standings[employee.pk]
        if standing.state == pay_requests.PayState.DIFFERS:
            proposals.append(
                _pay_change(employee, employee.category, employee.grade_name, standing.parts)
            )
        own = lines.get(employee.pk, [])
        rows.append(
            {
                "employee": employee_ref(employee),
                **employee_class(employee),
                "state": standing.state,
                "state_label": pay_requests.PayState(standing.state).label,
                "salary_account": employee.salary_account.code,
                "groups": by_kind((line.component, line.amount) for line in own),
                "lines": [structure_line(line) for line in own],
                "total": sum((line.amount for line in own), ZERO),
            }
        )
    last = sources.last_paid_before()
    return {
        "month": months.first_day(month),
        "last_paid_month": months.first_day(last) if last is not None else None,
        # أقرب شهر يسري فيه قرار جديد.
        "earliest_month": staff.earliest_open_month(),
        "rows": rows,
        "total": sum((row["total"] for row in rows), ZERO),
        # من يختلف مرتبه عن درجته ولم يُرسل بعد، وما ينتظر المدير المالي أو أرجعه.
        "proposals": proposals,
        "requests": [pay_request(row) for row in pay_requests.shown()],
        "changes": [
            structure_change(row) for row in staff.that_moved_pay(staff.changes_since_last_run())
        ],
    }


# ---------- السلف ----------


def installment(row: AdvanceInstallment) -> dict:
    return {
        "id": row.pk,
        "advance": row.advance_id,
        "employee": employee_ref(row.advance.employee),
        "number": row.number,
        "count": row.advance.installments,
        "month": months.first_day((row.year, row.month)),
        "amount": row.amount,
        "original_amount": row.original_amount,
        "status": row.status,
        "status_label": row.get_status_display(),
        "deferred_to": months.first_day(row.period) if row.deferred_year is not None else None,
        "defer_reason": row.defer_reason,
        "defer_attachment": row.defer_attachment,
    }


def advance_summary(advance: StaffAdvance, balance: Decimal) -> dict:
    voucher = advance.voucher
    return {
        "id": advance.pk,
        "employee": employee_ref(advance.employee),
        "amount": advance.amount,
        "balance": balance,
        "installments": advance.installments,
        "first_month": advance.first_month,
        "status": advance.status,
        "status_label": advance.get_status_display(),
        "opening": advance.opening,
        "voucher": voucher.pk if voucher is not None else None,
        "voucher_number": voucher.number if voucher is not None else None,
        "voucher_year": voucher.fiscal_year.year if voucher is not None else None,
        "paid_on": voucher.effective_date if voucher is not None else None,
    }


def advance_detail(advance: StaffAdvance) -> dict:
    rows = advance.schedule.select_related("advance__employee__payee", "defer_attachment")
    return {
        **advance_summary(advance, advances.outstanding(advance)),
        "schedule": [installment(row) for row in rows],
    }


def record(row) -> dict:
    return {
        "id": row.pk,
        "employee": employee_ref(row.employee),
        "month": months.first_day(row.period),
        "amount": row.amount,
        "attachment": row.attachment,
        "entered_by": row.entered_by.full_name,
        "created_at": row.created_at,
    }
