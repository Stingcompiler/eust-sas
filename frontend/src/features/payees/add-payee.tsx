"use client"

import * as React from "react"

import { ApiError, fieldErrors } from "@/api/client"
import { financeApi, useFinanceMutation, type Payee, type PayeeKind } from "@/api/finance"
import { ActionDialog } from "@/components/action-dialog"
import { Checkbox, Field, Input, Select } from "@/components/ui/field"

export const KIND_LABELS: Record<PayeeKind, string> = {
  STAFF: "موظف",
  PART_TIME: "متعاون",
  SUPPLIER: "مورّد",
  TENANT: "مستأجر",
  STUDENT: "طالب",
  OTHER: "أخرى",
}

/** ما يسجّله كل دور (القسم 17.1). الخادم يفحصه، وهذه القائمة لا تعرض ما سيُرفض. */
export function kindsFor(role: string | null): PayeeKind[] {
  if (role === "EXPENSE_CLERK") return Object.keys(KIND_LABELS) as PayeeKind[]
  if (role === "REVENUE_CLERK") return ["TENANT"]
  if (role === "PAYROLL_CLERK") return ["STAFF", "PART_TIME"]
  return []
}

export type PayeeDraft = { name: string; kind: PayeeKind; staff_no: string; phone: string }

export function PayeeFields({
  draft,
  onChange,
  kinds,
  errors,
}: {
  draft: PayeeDraft
  onChange: (patch: Partial<PayeeDraft>) => void
  kinds: PayeeKind[]
  errors: Record<string, string[]>
}) {
  return (
    <>
      <Field label="الاسم" error={errors.name?.[0]}>
        {(props) => (
          <Input
            {...props}
            required
            value={draft.name}
            onChange={(e) => onChange({ name: e.target.value })}
          />
        )}
      </Field>
      <Field label="النوع" error={errors.kind?.[0]}>
        {(props) => (
          <Select
            {...props}
            value={draft.kind}
            onChange={(e) => onChange({ kind: e.target.value as PayeeKind })}
          >
            {kinds.map((kind) => (
              <option key={kind} value={kind}>
                {KIND_LABELS[kind]}
              </option>
            ))}
          </Select>
        )}
      </Field>
      <Field label="الرقم الوظيفي (اختياري)" error={errors.staff_no?.[0]}>
        {(props) => (
          <Input
            {...props}
            dir="ltr"
            value={draft.staff_no}
            onChange={(e) => onChange({ staff_no: e.target.value })}
          />
        )}
      </Field>
      <Field label="الهاتف (اختياري)" error={errors.phone?.[0]}>
        {(props) => (
          <Input
            {...props}
            dir="ltr"
            inputMode="tel"
            value={draft.phone}
            onChange={(e) => onChange({ phone: e.target.value })}
          />
        )}
      </Field>
    </>
  )
}

function similarNames(error: unknown): { id: number; name: string }[] {
  if (!(error instanceof ApiError) || error.code !== "PAYEE_SIMILAR") return []
  return (error.details.similar as { id: number; name: string }[] | undefined) ?? []
}

/**
 * إضافة مستفيد، من سجل المستفيدين أو من سطر في السند (القسم 20). الأسماء المتشابهة تُعرض قبل
 * الإضافة، ومن السند يُختار أحدها مباشرة بدل تسجيله مرتين.
 */
export function AddPayee({
  kinds,
  name = "",
  open,
  onOpenChange,
  onCreated,
  onPickSimilar,
}: {
  kinds: PayeeKind[]
  name?: string
  open?: boolean
  onOpenChange?: (open: boolean) => void
  onCreated?: (payee: Payee) => void
  onPickSimilar?: (payee: { id: number; name: string }) => void
}) {
  const empty: PayeeDraft = { name, kind: kinds[0] ?? "OTHER", staff_no: "", phone: "" }
  const [draft, setDraft] = React.useState(empty)
  const [different, setDifferent] = React.useState(false)
  const create = useFinanceMutation(
    () => financeApi.createPayee({ ...draft, name: draft.name.trim(), confirm_similar: different }),
    onCreated
  )
  const similar = similarNames(create.error)
  return (
    <ActionDialog
      trigger={onOpenChange ? undefined : "مستفيد جديد"}
      triggerVariant="primary"
      open={open}
      onOpenChange={onOpenChange}
      title="مستفيد جديد"
      description="يُستعمل اسمه في السندات والكشوف. ابحث عنه أولاً حتى لا يُسجَّل مرتين."
      confirmLabel="إضافة المستفيد"
      mutation={create}
      canSubmit={draft.name.trim() !== "" && (similar.length === 0 || different)}
      onDone={() => {
        setDraft(empty)
        setDifferent(false)
      }}
    >
      <PayeeFields
        draft={draft}
        kinds={kinds}
        errors={fieldErrors(create.error)}
        onChange={(patch) => {
          if (patch.name !== undefined) {
            create.reset()
            setDifferent(false)
          }
          setDraft((old) => ({ ...old, ...patch }))
        }}
      />
      {similar.length > 0 ? (
        <div className="flex flex-col gap-2">
          <p className="text-sm font-semibold">أسماء متشابهة في السجل:</p>
          <ul className="flex flex-col gap-1 text-sm">
            {similar.map((payee) => (
              <li key={payee.id}>
                {onPickSimilar ? (
                  <button
                    type="button"
                    className="font-semibold text-primary-strong underline underline-offset-2"
                    onClick={() => onPickSimilar(payee)}
                  >
                    {payee.name}
                  </button>
                ) : (
                  payee.name
                )}
              </li>
            ))}
          </ul>
          <Checkbox
            label="ليس أياً من هؤلاء، هذا شخص آخر"
            checked={different}
            onChange={(e) => setDifferent(e.target.checked)}
          />
        </div>
      ) : null}
    </ActionDialog>
  )
}
