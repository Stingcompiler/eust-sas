"use client"

import * as React from "react"

import { accessApi, useAccessMutation, useOrg, type Org } from "@/api/access"
import { errorMessage } from "@/api/client"
import { useOfflineReason } from "@/components/shell/connection"
import { Button } from "@/components/ui/button"
import { DisabledReason, InlineMessage, Skeleton } from "@/components/ui/feedback"
import { Field, Select } from "@/components/ui/field"

const NOTE: Record<Org["ocr_active"], string> = {
  vision_api:
    "صورة المستند تُرسل إلى خدمة خارج خادم المؤسسة لتُقرأ. لا تُفعَّل إلا بموافقة على خروج المستندات.",
  tesseract: "تُقرأ الصورة على الخادم نفسه، ولا تخرج منه. القراءة أقل دقة، فراجع كل حقل.",
  manual: "لا تُقرأ الصورة. تُعرض بجانب النموذج، ويكتب المستخدم ما فيها.",
}

const AUTOMATIC =
  "يُستعمل ما ضبطه من يدير الخادم، وإلا فالخدمة السحابية حين تُعَدّ مفاتيحها، وإلا فاليدوي. الخدمة السحابية تُرسل إليها صورة المستند خارج خادم المؤسسة."

function Form({ org }: { org: Org }) {
  const offline = useOfflineReason()
  const [provider, setProvider] = React.useState(org.ocr_provider)
  const save = useAccessMutation(() =>
    accessApi.saveOrg({
      name: org.name,
      base_currency_label: org.base_currency_label,
      ocr_provider: provider,
    })
  )
  const active = org.ocr_options.find((option) => option.value === org.ocr_active)
  return (
    <form
      className="grid items-start gap-4 xl:grid-cols-2 xl:gap-8"
      onSubmit={(event) => {
        event.preventDefault()
        save.mutate(undefined)
      }}
    >
      <Field
        label="طريقة القراءة"
        hint="ما يُقرأ اقتراح: لا يدخل السند إلا بضغط المستخدم على الحقل."
      >
        {(props) => (
          <Select
            {...props}
            value={provider}
            onChange={(event) => setProvider(event.target.value as Org["ocr_provider"])}
          >
            <option value="">تلقائي: كما ضُبط على الخادم</option>
            {org.ocr_options.map((option) => (
              <option
                key={option.value}
                value={option.value}
                disabled={!option.configured && option.value !== org.ocr_provider}
              >
                {option.label}
                {option.configured ? "" : " (غير مُعَدّ على الخادم)"}
              </option>
            ))}
          </Select>
        )}
      </Field>
      <div className="flex flex-col gap-4">
        <p className="text-sm">
          المستعمل الآن: <span className="font-semibold">{active?.label}</span>
        </p>
        <p className="text-sm text-text-secondary">{provider ? NOTE[provider] : AUTOMATIC}</p>
        {save.error ? (
          <InlineMessage tone="danger">{errorMessage(save.error)}</InlineMessage>
        ) : null}
        {save.isSuccess ? <InlineMessage tone="success">حُفظت طريقة القراءة.</InlineMessage> : null}
        <div className="flex justify-end">
          <DisabledReason reason={offline}>
            <Button type="submit" loading={save.isPending}>
              حفظ طريقة القراءة
            </Button>
          </DisabledReason>
        </div>
      </div>
    </form>
  )
}

/** مزود قراءة المستندات (القسم 19.3). مفاتيح الخدمة في بيئة الخادم، ولا تظهر هنا. */
export function OcrForm() {
  const org = useOrg()
  if (org.data) return <Form org={org.data} />
  if (org.error) return <InlineMessage tone="danger">{errorMessage(org.error)}</InlineMessage>
  return <Skeleton className="h-side w-full" />
}
