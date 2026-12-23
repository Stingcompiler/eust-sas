"use client"

import * as React from "react"
import Link from "next/link"

import { accessApi, useAccessMutation, useSetupStatus, type AttachmentRef } from "@/api/access"
import { errorMessage, fieldErrors } from "@/api/client"
import { AttachmentInput } from "@/components/attachment"
import { PageHeader } from "@/components/page"
import { useOfflineReason } from "@/components/shell/connection"
import { Steps, type StepState } from "@/components/steps"
import { Button, buttonClass } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { DisabledReason, InlineMessage, Skeleton, StatusBadge } from "@/components/ui/feedback"
import { Field, Input } from "@/components/ui/field"
import { OrgForm } from "@/features/admin/org-form"
import { formatCount } from "@/lib/format"

function FirstDean() {
  const offline = useOfflineReason()
  const [username, setUsername] = React.useState("")
  const [fullName, setFullName] = React.useState("")
  const [password, setPassword] = React.useState("")
  const [attachment, setAttachment] = React.useState<AttachmentRef | null>(null)
  const create = useAccessMutation(() =>
    accessApi.firstDean({
      username: username.trim(),
      full_name: fullName.trim(),
      password,
      attachment: attachment?.id ?? 0,
    })
  )
  const errors = fieldErrors(create.error)
  return (
    <form
      className="flex flex-col gap-4"
      onSubmit={(event) => {
        event.preventDefault()
        create.mutate(undefined)
      }}
    >
      <p className="text-sm text-text-secondary">
        الإنشاء الأول يسري دون تأكيد، بقرار مرفق من مجلس الأمناء، ويُسجَّل في سجل التدقيق. بعده لا
        يتغير العميد إلا باستبدال يؤكده الوكيل والمدير المالي معاً.
      </p>
      <Field label="الاسم الكامل" error={errors.full_name?.[0]}>
        {(props) => (
          <Input
            {...props}
            required
            value={fullName}
            onChange={(e) => setFullName(e.target.value)}
          />
        )}
      </Field>
      <Field label="اسم المستخدم" error={errors.username?.[0]} hint="حروف لاتينية وأرقام.">
        {(props) => (
          <Input
            {...props}
            required
            dir="ltr"
            autoComplete="off"
            value={username}
            onChange={(e) => setUsername(e.target.value)}
          />
        )}
      </Field>
      <Field
        label="كلمة مرور مؤقتة"
        error={errors.password?.[0]}
        hint="12 حرفاً على الأقل، تجمع حروفاً وأرقاماً. يغيّرها العميد عند أول دخول."
      >
        {(props) => (
          <Input
            {...props}
            required
            dir="ltr"
            type="password"
            autoComplete="new-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
        )}
      </Field>
      <AttachmentInput
        label="قرار مجلس الأمناء"
        value={attachment}
        onChange={setAttachment}
        error={errors.attachment?.[0]}
      />
      {create.error ? (
        <InlineMessage tone="danger">{errorMessage(create.error)}</InlineMessage>
      ) : null}
      <div className="flex justify-end">
        <DisabledReason reason={offline ?? (attachment ? null : "أرفق قرار مجلس الأمناء أولاً.")}>
          <Button type="submit" loading={create.isPending}>
            إنشاء حساب العميد
          </Button>
        </DisabledReason>
      </div>
    </form>
  )
}

/**
 * معالج الإعداد، قسم مدير النظام (الشاشة 19، القالب هـ، القسم 19.1 من أمر العمل).
 * كل خطوة تُتخطّى وتُكمل لاحقاً. القسم المالي يبدأ بعد تأكيد العميد للأدوار.
 */
export function SetupScreen() {
  const status = useSetupStatus()
  const data = status.data
  if (!data) {
    return (
      <>
        <PageHeader title="معالج الإعداد" />
        {status.error ? (
          <InlineMessage tone="danger">{errorMessage(status.error)}</InlineMessage>
        ) : (
          <Skeleton className="h-side w-full" />
        )}
      </>
    )
  }
  const rolesDone = data.roles_requested > 0 && data.roles_pending === 0
  const order: boolean[] = [data.org_named, data.dean_created, rolesDone]
  const firstOpen = order.indexOf(false)
  const state = (index: number): StepState =>
    order[index] ? "done" : index === firstOpen ? "current" : "pending"
  return (
    <div className="mx-auto max-w-steps">
      <PageHeader
        title="معالج الإعداد"
        badge={<StatusBadge tone="outline">قسم مدير النظام</StatusBadge>}
        description="ثلاث خطوات لا تمس أي قيمة مالية. القسم المالي يبدأ بعد تأكيد العميد للأدوار."
      />
      <Steps
        steps={[
          { label: "1. بيانات المؤسسة", hint: "الاسم والعملة", state: state(0) },
          { label: "2. حساب العميد", hint: "بقرار مجلس الأمناء", state: state(1) },
          { label: "3. المستخدمون وأدوارهم", hint: "تنتظر تأكيد العميد", state: state(2) },
        ]}
      />
      <div className="flex flex-col gap-5">
        <Card title="1. بيانات المؤسسة">
          <OrgForm />
        </Card>
        <Card title="2. حساب العميد">
          {data.dean_created ? (
            <InlineMessage tone="success">
              أُنشئ حساب العميد. تغييره بعد الآن استبدال من شاشة الأدوار والصلاحيات.
            </InlineMessage>
          ) : (
            <FirstDean />
          )}
        </Card>
        <Card title="3. المستخدمون وأدوارهم">
          <div className="flex flex-col gap-4">
            <p className="text-sm text-text-secondary">
              أنشئ حساباً لكل مستخدم، ثم اطلب إسناد دوره. لكل منصب توقيع حساب أصيل وحساب نائب. الدور
              لا يسري قبل تأكيد العميد.
            </p>
            <dl className="flex flex-wrap gap-6 text-sm">
              <div>
                <dt className="text-text-muted">الحسابات</dt>
                <dd className="text-figure font-semibold">{formatCount(data.users)}</dd>
              </div>
              <div>
                <dt className="text-text-muted">طلبات الأدوار</dt>
                <dd className="text-figure font-semibold">{formatCount(data.roles_requested)}</dd>
              </div>
              <div>
                <dt className="text-text-muted">تنتظر تأكيد العميد</dt>
                <dd className="text-figure font-semibold">{formatCount(data.roles_pending)}</dd>
              </div>
            </dl>
            {data.dean_created ? null : (
              <InlineMessage tone="info">
                أنشئ حساب العميد أولاً: هو من يؤكد إسناد الأدوار.
              </InlineMessage>
            )}
            <div className="flex flex-wrap justify-end gap-2">
              <Link href="/admin/users/" className={buttonClass("secondary")}>
                المستخدمون
              </Link>
              <Link href="/admin/access/" className={buttonClass("secondary")}>
                الأدوار والصلاحيات
              </Link>
            </div>
          </div>
        </Card>
      </div>
    </div>
  )
}
