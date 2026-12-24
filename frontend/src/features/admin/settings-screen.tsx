"use client"

import { PageHeader } from "@/components/page"
import { Card } from "@/components/ui/card"
import { LogoForm } from "@/features/admin/logo-form"
import { OcrForm } from "@/features/admin/ocr-form"
import { OrgForm } from "@/features/admin/org-form"

/** الإعدادات (الشاشة 21): بيانات المؤسسة وشعارها، وقراءة المستندات. للنسخ الاحتياطي شاشته. */
export function SettingsScreen() {
  return (
    <>
      <PageHeader title="الإعدادات" description="إعدادات لا تمس أي قيمة مالية." />
      <div className="card-grid">
        <Card title="بيانات المؤسسة">
          <OrgForm />
        </Card>
        <Card title="شعار المؤسسة">
          <LogoForm />
        </Card>
        <Card title="قراءة المستندات">
          <OcrForm />
        </Card>
      </div>
    </>
  )
}
