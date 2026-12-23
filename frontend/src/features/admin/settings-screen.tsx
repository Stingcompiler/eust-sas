"use client"

import { PageHeader } from "@/components/page"
import { Card } from "@/components/ui/card"
import { OcrForm } from "@/features/admin/ocr-form"
import { OrgForm } from "@/features/admin/org-form"

/** الإعدادات (الشاشة 21): بيانات المؤسسة، وقراءة المستندات. للنسخ الاحتياطي شاشته. */
export function SettingsScreen() {
  return (
    <>
      <PageHeader title="الإعدادات" description="إعدادات لا تمس أي قيمة مالية." />
      <div className="flex max-w-steps flex-col gap-5">
        <Card title="بيانات المؤسسة">
          <OrgForm />
        </Card>
        <Card title="قراءة المستندات">
          <OcrForm />
        </Card>
      </div>
    </>
  )
}
