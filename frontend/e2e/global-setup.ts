/**
 * حسابات الاختبار: تُنشأ قبل كل تشغيل في قاعدة بيانات فارغة (scripts/e2e.sh)، بكلمة مرور عشوائية
 * ومفتاح تحقق عشوائي لهذا التشغيل وحده. لا يُحفظان في ملف: يمران في متغيري بيئة إلى الاختبارات.
 */
import { randomBytes } from "node:crypto"

import { runPython } from "./seed"

const SCRIPT = `
import os
from django_otp.plugins.otp_totp.models import TOTPDevice
from core import time
from core.models import RequestStatus, RoleAssignment, User
from core.roles import Role

password = os.environ["E2E_PASSWORD"]
# e2e_admin بلا جهاز تحقق: اختبار المرحلة 0 يمر بإعداده. e2e_sysadmin بجهاز جاهز لبقية الاختبارات.
for username, role, name, device in [
    ("e2e_viewer", Role.VIEWER, "مستخدم الاختبار", False),
    ("e2e_admin", Role.SYS_ADMIN, "مدير الاختبار", False),
    ("e2e_sysadmin", Role.SYS_ADMIN, "مدير النظام", True),
]:
    user = User(username=username, full_name=name, role=role)
    user.set_password(password)
    user.save()
    RoleAssignment.objects.create(
        user=user, role=role, status=RequestStatus.ACTIVE, requested_by=user, decided_at=time.now()
    )
    if device:
        TOTPDevice.objects.create(
            user=user, name="default", confirmed=True, key=os.environ["E2E_TOTP_KEY"]
        )
`

export default function globalSetup() {
  process.env.E2E_PASSWORD = `E2e-${randomBytes(12).toString("hex")}`
  process.env.E2E_TOTP_KEY = randomBytes(20).toString("hex")
  runPython(SCRIPT)
}
