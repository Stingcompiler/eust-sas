"use client"

import * as React from "react"

import { accessApi, useAccessMutation, useOrg, type Org } from "@/api/access"
import { errorMessage, fieldErrors } from "@/api/client"
import { useOfflineReason } from "@/components/shell/connection"
import { Button } from "@/components/ui/button"
import { DisabledReason, InlineMessage, Skeleton } from "@/components/ui/feedback"
import { Field, Input } from "@/components/ui/field"
import { cn } from "@/lib/utils"

function Form({ org, wide }: { org: Org; wide: boolean }) {
  const offline = useOfflineReason()
  const [name, setName] = React.useState(org.name)
  const [currency, setCurrency] = React.useState(org.base_currency_label)
  const save = useAccessMutation(() =>
    accessApi.saveOrg({ name: name.trim(), base_currency_label: currency.trim() })
  )
  const errors = fieldErrors(save.error)
  return (
    <form
      className="flex flex-col gap-4"
      onSubmit={(event) => {
        event.preventDefault()
        save.mutate(undefined)
      }}
    >
      <div className={cn("grid items-start gap-4", wide && "md:grid-cols-2")}>
        <Field
          label="اسم المؤسسة"
          error={errors.name?.[0]}
          hint="يظهر في شاشة الدخول والشريط الجانبي والمطبوعات."
        >
          {(props) => (
            <Input {...props} required value={name} onChange={(e) => setName(e.target.value)} />
          )}
        </Field>
        <Field
          label="اسم العملة الأساسية"
          error={errors.base_currency_label?.[0]}
          hint="كما يُكتب بجانب المبالغ، مثل: جنيه."
        >
          {(props) => (
            <Input
              {...props}
              required
              value={currency}
              onChange={(e) => setCurrency(e.target.value)}
            />
          )}
        </Field>
      </div>
      {save.error ? <InlineMessage tone="danger">{errorMessage(save.error)}</InlineMessage> : null}
      {save.isSuccess ? <InlineMessage tone="success">حُفظت بيانات المؤسسة.</InlineMessage> : null}
      <div className="flex justify-end">
        <DisabledReason reason={offline}>
          <Button type="submit" loading={save.isPending}>
            حفظ بيانات المؤسسة
          </Button>
        </DisabledReason>
      </div>
    </form>
  )
}

/** بيانات المؤسسة (D8): لا اسم مكتوباً في الكود، يدخله مدير النظام هنا. */
export function OrgForm({ wide = false }: { wide?: boolean }) {
  const org = useOrg()
  if (org.data) return <Form org={org.data} wide={wide} />
  if (org.error) return <InlineMessage tone="danger">{errorMessage(org.error)}</InlineMessage>
  return <Skeleton className="h-side w-full" />
}
