"use client"

import * as React from "react"

import { useBudgetItems, type Account, type PaymentClass } from "@/api/finance"
import { Checkbox, Field, Select } from "@/components/ui/field"
import { parseInteger } from "@/lib/format"

export type AccountDraft = {
  payment_class: PaymentClass
  requires_payee: boolean
  requires_attachment: boolean
  /** معرّف البند، أو "exempt" للمعفى، أو فارغ لما لم يُختر. */
  link: string
}

export const newDraft: AccountDraft = {
  payment_class: "PURCHASE",
  requires_payee: false,
  requires_attachment: true,
  link: "",
}

export function draftOf(account: Account): AccountDraft {
  return {
    payment_class: account.payment_class,
    requires_payee: account.requires_payee,
    requires_attachment: account.requires_attachment,
    link: account.budget_exempt ? "exempt" : String(account.budget_item?.id ?? ""),
  }
}

/** جسم الطلب من المسودة. القواعد كلها يفحصها الخادم. */
export function bodyOf(draft: AccountDraft) {
  return {
    payment_class: draft.payment_class,
    requires_payee: draft.requires_payee,
    requires_attachment: draft.requires_attachment,
    budget_exempt: draft.link === "exempt",
    budget_item: parseInteger(draft.link),
  }
}

type Change = (patch: Partial<AccountDraft>) => void

/** البند النشط وحده يُربط به، وبند الاحتياطي يُصرف منه بمناقلة فلا يظهر. */
export function BudgetLinkField({
  draft,
  onChange,
  error,
  existing = false,
}: {
  draft: AccountDraft
  onChange: Change
  error?: string
  /** حساب قائم: ما ثبت له عند اعتماد موازنة السنة، بنداً كان أو إعفاءً، لا يتغير فيها (R49). */
  existing?: boolean
}) {
  const template = useBudgetItems()
  return (
    <Field
      label="بند الموازنة"
      error={error}
      hint={
        existing
          ? "إن اعتُمدت موازنة السنة بقي الحساب فيها على بنده أو إعفائه وقت الاعتماد، وسرى التغيير من موازنة السنة التالية."
          : "يسري على ما يُرحَّل بعد الحفظ."
      }
    >
      {(props) => (
        <Select {...props} value={draft.link} onChange={(e) => onChange({ link: e.target.value })}>
          <option value="">اختر البند</option>
          <option value="exempt">معفى من الموازنة</option>
          {template.data?.chapters.flatMap((chapter) =>
            chapter.sections.map((section) => (
              <optgroup key={section.id} label={`${chapter.name} — ${section.name}`}>
                {section.items
                  .filter((item) => item.is_active && !item.is_reserve)
                  .map((item) => (
                    <option key={item.id} value={item.id}>
                      {`\u2066${item.code}\u2069 ${item.name}`}
                    </option>
                  ))}
              </optgroup>
            ))
          )}
        </Select>
      )}
    </Field>
  )
}

export function SpendFields({
  draft,
  onChange,
  fixedAsset,
  payeeLocked = false,
  error,
}: {
  draft: AccountDraft
  onChange: Change
  fixedAsset: boolean
  payeeLocked?: boolean
  error?: string
}) {
  const personal = draft.payment_class === "PERSONAL"
  return (
    <>
      <Field
        label="فئة الصرف"
        error={error}
        hint="تحدد من يتحمل الدمغة والاستقطاع على ما يُصرف من هذا الحساب."
      >
        {(props) => (
          <Select
            {...props}
            value={draft.payment_class}
            onChange={(e) => onChange({ payment_class: e.target.value as PaymentClass })}
          >
            <option value="PURCHASE">مشتريات</option>
            {fixedAsset ? null : <option value="PERSONAL">مدفوعات للأفراد</option>}
            {fixedAsset ? null : <option value="SALARY">مرتبات (من كشف المرتبات وحده)</option>}
          </Select>
        )}
      </Field>
      <Checkbox
        label="يلزمه مستفيد مسجَّل في كل سطر"
        checked={personal || draft.requires_payee}
        disabled={personal || payeeLocked}
        onChange={(e) => onChange({ requires_payee: e.target.checked })}
      />
      <Checkbox
        label="يلزمه مرفق قبل الإرسال"
        checked={draft.requires_attachment}
        onChange={(e) => onChange({ requires_attachment: e.target.checked })}
      />
    </>
  )
}
