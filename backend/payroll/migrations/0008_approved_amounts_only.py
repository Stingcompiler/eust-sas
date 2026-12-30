"""مبالغ الدرجات صارت المعتمدة وحدها (السؤال 295). قبلها كان معدّ الرواتب يكتبها في الدرجة مباشرة.

مبلغ راتب أساسي أو علاوة لم يُعتمد مع مرتب أحد يُرفع عن الدرجة، ويُكتب من الهيكل الراتبي. والمعتمد يعود
إلى آخر ما اعتُمد. لا يمس مرتب أحد. وقرارات البدلات السابقة تظهر في تاريخ الهيكل بلا تفصيل درجاتها.
"""

from django.db import migrations


def forward(apps, schema_editor):
    db = schema_editor.connection.alias

    def rows(name):
        return apps.get_model("payroll", name).objects.using(db)

    amounts = rows("GradeAmount").exclude(component__kind="ALLOWANCE")
    for amount in amounts:
        approved = (
            rows("PayRequestLine")
            .filter(
                request__status="APPROVED",
                grade_id=amount.grade_id,
                component_id=amount.component_id,
                after__gt=0,
            )
            .order_by("-request_id")
            .first()
        )
        if approved is None:
            amount.delete()
        elif approved.after != amount.amount:
            amount.amount = approved.after
            amount.save(update_fields=["amount"])
    for change in rows("StructureChange").filter(allowances_only=True).order_by("id"):
        rows("ScaleDecision").create(
            kind="ALLOWANCES",
            decision_ref=change.decision_ref,
            attachment_id=change.attachment_id,
            effective_from=change.effective_from,
            note=change.note,
            created_by_id=change.created_by_id,
            created_at=change.created_at,
            status="APPROVED",
            decided_by_id=change.created_by_id,
            decided_at=change.created_at,
            change=change,
        )


class Migration(migrations.Migration):
    dependencies = [("payroll", "0007_scale_decisions")]

    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
