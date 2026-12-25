"use client"

import { ImageIcon } from "lucide-react"

import { accessApi, useAccessMutation, useOrg, type Org } from "@/api/access"
import { errorMessage } from "@/api/client"
import { ActionDialog } from "@/components/action-dialog"
import { AttachButton } from "@/components/attachment"
import { OrgLogo } from "@/components/org-logo"
import { InlineMessage, Skeleton } from "@/components/ui/feedback"
import { LogoUnreadable, prepareLogo } from "@/lib/logo-file"

/** أيقونة التطبيق كما يرسمها الخادم من الشعار (السؤال 273). رقم الشعار في الرابط، فتتبدّل معه. */
function AppIcon({ logo }: { logo: string }) {
  return (
    <div className="flex items-center gap-4 rounded-md bg-surface-alt p-3">
      {/* eslint-disable-next-line @next/next/no-img-element -- تصدير ثابت بلا تحسين صور */}
      <img
        src={`/icons/icon-192.png?${logo.split("?")[1] ?? "default"}`}
        alt="أيقونة التطبيق الحالية"
        className="size-logo-page shrink-0"
      />
      <p className="flex min-w-0 flex-col gap-1 text-sm">
        <span className="font-semibold">أيقونة التطبيق</span>
        <span className="text-text-secondary">
          {logo
            ? "تُرسم من الشعار لمن يثبّت التطبيق. على iPhone يُزال التطبيق ويُضاف من جديد لتظهر."
            : "الأيقونة الافتراضية. تُرسم من الشعار بعد رفعه."}
        </span>
      </p>
    </div>
  )
}

function Form({ org }: { org: Org }) {
  const save = useAccessMutation(async (file: File) => accessApi.saveLogo(await prepareLogo(file)))
  const remove = useAccessMutation(() => accessApi.removeLogo())
  return (
    <div className="flex flex-col items-start gap-5 md:flex-row">
      {org.logo ? (
        <OrgLogo src={org.logo} size="preview" className="border border-border-strong" />
      ) : (
        <span className="inline-flex size-logo-preview shrink-0 flex-col items-center justify-center gap-2 rounded-md border border-dashed border-border-strong text-sm text-text-muted">
          <ImageIcon aria-hidden="true" className="size-icon" strokeWidth={1.8} />
          لا شعار بعد
        </span>
      )}
      <div className="flex w-full min-w-0 flex-1 flex-col gap-3">
        <p className="text-sm text-text-secondary">
          يظهر في شاشة الدخول والقائمة الجانبية وترويسة المطبوعات. الأنسب صورة مربعة بخلفية بيضاء أو
          شفافة، وتُصغَّر وحدها إن كانت كبيرة.
        </p>
        <div className="flex flex-wrap items-start gap-2">
          <div className="min-w-amount flex-1">
            <AttachButton
              label={org.logo ? "استبدال الشعار" : "رفع الشعار"}
              accept="image/png,image/jpeg"
              pending={save.isPending}
              error={
                save.error instanceof LogoUnreadable ? save.error.message : errorMessage(save.error)
              }
              onFile={(file) => save.mutate(file)}
            />
          </div>
          {org.logo ? (
            <ActionDialog
              trigger="إزالة الشعار"
              title="إزالة الشعار"
              description="يختفي من شاشة الدخول والقائمة والمطبوعات، ويبقى اسم المؤسسة. يمكنك رفعه ثانية."
              confirmLabel="إزالة الشعار"
              mutation={remove}
            />
          ) : null}
        </div>
        <AppIcon logo={org.logo} />
        {save.isSuccess && org.logo ? (
          <InlineMessage tone="success">حُفظ الشعار.</InlineMessage>
        ) : null}
      </div>
    </div>
  )
}

/** شعار المؤسسة (D8، السؤال 271): يرفعه مدير النظام من هنا، ولا صورة له في الكود. */
export function LogoForm() {
  const org = useOrg()
  if (org.data) return <Form org={org.data} />
  if (org.error) return <InlineMessage tone="danger">{errorMessage(org.error)}</InlineMessage>
  return <Skeleton className="h-logo-preview w-full" />
}
