"""من يفتح كشف المرتبات وسجلاته ومرفقاتها (القسم 17.4، R52).

صلاحية المرتبات أسبق: `VIEWER` بصلاحية `VIEW_DETAILS` وحدها لا يفتح كشفاً ولا مرفقه ولا تصديره.
"""

from core import attachments, authority
from core.errors import AppError
from core.models import Attachment, User
from core.roles import FINANCIAL_ROLES
from payroll.models import PayrollRun
from vouchers import reading

_DENIED = "ليست لديك صلاحية لهذه الشاشة."


def require_reader(user: User) -> None:
    if not authority.can_open_payroll(user):
        raise AppError("PERMISSION_DENIED", _DENIED, status_code=403)


def require_records(user: User) -> None:
    """بيانات الموظفين وسجلات الشهر: من يقرأ المرتبات. أمين الخزينة يفتح الكشف والهيكل وحدهما."""
    if not authority.can_read_payroll(user):
        raise AppError("PERMISSION_DENIED", _DENIED, status_code=403)


def require_financial(user: User) -> None:
    """ما يحتاجه مُعدّ السند ليربطه: أسماء الموظفين، والسلف القائمة، والأوامر. بلا مرتب."""
    if authority.reading_role(user) not in FINANCIAL_ROLES:
        raise AppError("PERMISSION_DENIED", _DENIED, status_code=403)


def runs(user: User):
    require_reader(user)
    return PayrollRun.objects.filter(voucher__in=reading.visible(user)).select_related(
        "voucher__cash_account", "voucher__created_by", "voucher__fiscal_year"
    )


def run_for(user: User, run_id: int) -> PayrollRun:
    run = runs(user).filter(pk=run_id).first()
    if run is None:
        raise AppError("NOT_FOUND", "الكشف غير موجود.", status_code=404)
    return run


def _attachment_policy(user: User, attachment: Attachment) -> bool:
    return authority.can_open_payroll(user)


# قرار الهيكل، وسجل الغياب والعمل الإضافي والتسوية، ومستند التأجيل: كلها تدل على مرتب صاحبها.
for _label in (
    "payroll.structurechange",
    "payroll.payrequest",
    "payroll.scaledecision",
    "payroll.absencerecord",
    "payroll.overtimeorder",
    "payroll.payrolladjustment",
    "payroll.advanceinstallment",
):
    attachments.policy(_label)(_attachment_policy)
