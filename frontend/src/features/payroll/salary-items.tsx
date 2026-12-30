"use client"

import * as React from "react"

import { fieldErrors } from "@/api/client"
import {
  payrollApi,
  usePayrollMutation,
  type AdminPosition,
  type Allowances,
  type ItemKind,
  type SalaryItem,
} from "@/api/payroll"
import { ActionDialog } from "@/components/action-dialog"
import { Amount } from "@/components/amount"
import { AmountInput } from "@/components/typed-inputs"
import { Card } from "@/components/ui/card"
import { EmptyState, StatusBadge } from "@/components/ui/feedback"
import { Checkbox, Field, Input, Select } from "@/components/ui/field"
import { td, tdEnd, th, thEnd } from "@/features/payroll/shared"
import { formatCount } from "@/lib/format"

/** أنواع البنود بترتيب عرضها، كما يسمّيها الكشف. */
export const KINDS: { value: ItemKind; label: string; hint: string }[] = [
  {
    value: "BASIC",
    label: "الراتب الأساسي",
    hint: "يكتب مبالغه معدّ الرواتب في الهيكل الراتبي، ويعتمدها المدير المالي.",
  },
  {
    value: "SOCIAL_ALLOWANCE",
    label: "العلاوات",
    hint: "يكتب مبالغها معدّ الرواتب، وتُصرف لمن يستحقها بحالته الاجتماعية.",
  },
  { value: "ALLOWANCE", label: "البدلات", hint: "يضع المدير المالي مبالغها بقرار." },
]

const ENTITLED = [
  { value: "ALL", label: "الكل" },
  { value: "MARRIED", label: "المتزوج" },
  { value: "PARENT", label: "من له أبناء" },
] as const

const SOURCES: Record<SalaryItem["amount_source"], string> = {
  GRADE: "مبلغ لكل درجة",
  POSITION: "حسب الوظيفة الإدارية",
  CASH: "محسوب من الراتب الأساسي",
}

type Draft = Pick<
  SalaryItem,
  "name" | "kind" | "entitled" | "in_cash_base" | "in_insurance_base" | "in_tax_base" | "is_active"
>

const NEW: Draft = {
  name: "",
  kind: "ALLOWANCE",
  entitled: "ALL",
  in_cash_base: false,
  in_insurance_base: false,
  in_tax_base: false,
  is_active: true,
}

/** بند جديد، أو تعديل بند. ما استُعمل في مرتب ثابت الاسم ومن يستحقه: يُعطَّل ويُضاف غيره. */
function ItemDialog({ item }: { item?: SalaryItem }) {
  const [draft, setDraft] = React.useState<Draft>(item ?? NEW)
  const save = usePayrollMutation(() => {
    const body = {
      name: draft.name.trim(),
      entitled: draft.entitled,
      in_cash_base: draft.in_cash_base,
      in_insurance_base: draft.in_insurance_base,
      in_tax_base: draft.in_tax_base,
    }
    return item
      ? payrollApi.updateItemKind(item.id, { ...body, is_active: draft.is_active })
      : payrollApi.createItemKind({ ...body, kind: draft.kind })
  })
  const errors = fieldErrors(save.error)
  const change = (patch: Partial<Draft>) => {
    save.reset()
    setDraft((old) => ({ ...old, ...patch }))
  }
  const fixed = item?.in_use ?? false
  return (
    <ActionDialog
      trigger={item ? "تعديل" : "بند جديد"}
      triggerFor={item?.name}
      triggerVariant={item ? "quiet" : "secondary"}
      title={item ? `تعديل «${item.name}»` : "بند جديد"}
      description={
        fixed
          ? "البند في مرتبات أو درجات قائمة، فلا يتغير اسمه ولا من يستحقه. إن احتجت غيره فعطّله وأضف بنداً جديداً."
          : "بند في المرتب الشهري، يظهر باسمه في الكشف."
      }
      confirmLabel={item ? "حفظ البند" : "إضافة البند"}
      mutation={save}
      canSubmit={draft.name.trim() !== ""}
      onOpenChange={(open) => {
        if (open) setDraft(item ?? NEW)
      }}
    >
      <Field label="اسم البند" error={errors.name?.[0]}>
        {(props) => (
          <Input
            {...props}
            required
            maxLength={100}
            disabled={fixed}
            value={draft.name}
            onChange={(event) => change({ name: event.target.value })}
          />
        )}
      </Field>
      {item ? null : (
        <Field
          label="النوع"
          error={errors.kind?.[0]}
          hint={KINDS.find((row) => row.value === draft.kind)?.hint}
        >
          {(props) => (
            <Select
              {...props}
              value={draft.kind}
              onChange={(event) => {
                const kind = KINDS.find((row) => row.value === event.target.value)?.value
                if (!kind) return
                const based = kind !== "ALLOWANCE"
                change({
                  kind,
                  in_insurance_base: based,
                  in_tax_base: based,
                  in_cash_base: false,
                })
              }}
            >
              {KINDS.map((row) => (
                <option key={row.value} value={row.value}>
                  {row.label}
                </option>
              ))}
            </Select>
          )}
        </Field>
      )}
      {item && item.amount_source !== "GRADE" ? null : (
        <Field label="من يستحقه" error={errors.entitled?.[0]}>
          {(props) => (
            <Select
              {...props}
              disabled={fixed}
              value={draft.entitled}
              onChange={(event) =>
                change({
                  entitled:
                    ENTITLED.find((row) => row.value === event.target.value)?.value ?? "ALL",
                })
              }
            >
              {ENTITLED.map((row) => (
                <option key={row.value} value={row.value}>
                  {row.label}
                </option>
              ))}
            </Select>
          )}
        </Field>
      )}
      <Checkbox
        label="يدخل في حساب التأمين الاجتماعي"
        checked={draft.in_insurance_base}
        onChange={(event) => change({ in_insurance_base: event.target.checked })}
      />
      <Checkbox
        label="يدخل في حساب الضريبة"
        checked={draft.in_tax_base}
        onChange={(event) => change({ in_tax_base: event.target.checked })}
      />
      {draft.kind === "BASIC" ? (
        <Checkbox
          label="يدخل في حساب البديل النقدي"
          checked={draft.in_cash_base}
          disabled={fixed}
          onChange={(event) => change({ in_cash_base: event.target.checked })}
        />
      ) : null}
      {item?.amount_source === "GRADE" ? (
        <Checkbox
          label="مفعَّل: يُكتب له مبلغ في الدرجات"
          checked={draft.is_active}
          onChange={(event) => change({ is_active: event.target.checked })}
        />
      ) : null}
    </ActionDialog>
  )
}

const mark = (yes: boolean) => (yes ? "نعم" : <span className="text-text-muted">لا</span>)

export function SalaryItems({ data, locked }: { data: Allowances; locked: boolean }) {
  const edits = data.can_edit && !locked
  return (
    <Card title="بنود المرتب" actions={edits ? <ItemDialog /> : null}>
      <div className="overflow-x-auto">
        <table className="w-full table-wide border-collapse text-sm">
          <caption className="sr-only">بنود المرتب</caption>
          <thead>
            <tr className="bg-surface-alt text-text-muted">
              {["البند", "مبلغه", "من يستحقه", "في التأمين", "في الضريبة", "الحالة"].map(
                (label) => (
                  <th key={label} scope="col" className={th}>
                    {label}
                  </th>
                )
              )}
              {edits ? (
                <th scope="col" className={th}>
                  <span className="sr-only">تعديل</span>
                </th>
              ) : null}
            </tr>
          </thead>
          {KINDS.map((kind) => (
            <tbody key={kind.value}>
              <tr className="border-b border-border bg-surface-alt">
                <th
                  scope="rowgroup"
                  colSpan={edits ? 7 : 6}
                  className={`${td} text-start font-bold`}
                >
                  {kind.label}
                  <span className="block font-regular text-text-muted">{kind.hint}</span>
                </th>
              </tr>
              {data.items
                .filter((item) => item.kind === kind.value)
                .map((item) => (
                  <tr key={item.id} className="border-b border-border">
                    <th scope="row" className={`${td} text-start font-semibold`}>
                      {item.name}
                    </th>
                    <td className={td}>{SOURCES[item.amount_source]}</td>
                    <td className={td}>
                      {ENTITLED.find((row) => row.value === item.entitled)?.label}
                    </td>
                    <td className={td}>{mark(item.in_insurance_base)}</td>
                    <td className={td}>{mark(item.in_tax_base)}</td>
                    <td className={td}>
                      <StatusBadge tone={item.is_active ? "success" : "neutral"}>
                        {item.is_active ? "مفعَّل" : "معطَّل"}
                      </StatusBadge>
                    </td>
                    {edits ? (
                      <td className={tdEnd}>
                        <ItemDialog item={item} />
                      </td>
                    ) : null}
                  </tr>
                ))}
            </tbody>
          ))}
        </table>
      </div>
    </Card>
  )
}

function PositionDialog({ position }: { position?: AdminPosition }) {
  const [name, setName] = React.useState(position?.name ?? "")
  const [active, setActive] = React.useState(position?.is_active ?? true)
  const save = usePayrollMutation(() =>
    position
      ? payrollApi.updatePosition(position.id, { name: name.trim(), is_active: active })
      : payrollApi.createPosition({ name: name.trim() })
  )
  return (
    <ActionDialog
      trigger={position ? "تعديل" : "وظيفة جديدة"}
      triggerFor={position?.name}
      triggerVariant={position ? "quiet" : "secondary"}
      title={position ? `تعديل «${position.name}»` : "وظيفة جديدة"}
      description="يختارها معدّ الرواتب لمن يشغلها. مبلغها يُكتب من «تعديل البدلات»."
      confirmLabel={position ? "حفظ الوظيفة" : "إضافة الوظيفة"}
      mutation={save}
      canSubmit={name.trim() !== ""}
      onOpenChange={(open) => {
        if (!open) return
        setName(position?.name ?? "")
        setActive(position?.is_active ?? true)
      }}
    >
      <Field label="اسم الوظيفة" error={fieldErrors(save.error).name?.[0]}>
        {(props) => (
          <Input
            {...props}
            required
            maxLength={100}
            value={name}
            onChange={(event) => {
              save.reset()
              setName(event.target.value)
            }}
          />
        )}
      </Field>
      {position ? (
        <Checkbox
          label="مفعَّلة: تُختار لمن يشغلها"
          checked={active}
          onChange={(event) => {
            save.reset()
            setActive(event.target.checked)
          }}
        />
      ) : null}
    </ActionDialog>
  )
}

/** الوظائف الإدارية ومبلغ أعبائها. `amounts` ما كُتب في وضع التعديل. */
export function Positions({
  data,
  amounts,
  onChange,
}: {
  data: Allowances
  amounts: Record<string, string> | null
  onChange: (key: string, value: string) => void
}) {
  const edits = data.can_edit && amounts === null
  return (
    <Card title="الأعباء الإدارية" actions={edits ? <PositionDialog /> : null}>
      {data.positions.length === 0 ? (
        <EmptyState title="لا وظائف إدارية بعد">
          مثل: عميد، وكيل، رئيس قسم. لكل وظيفة مبلغ أعباء شهري لمن يشغلها.
        </EmptyState>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-sm">
            <caption className="sr-only">الأعباء الإدارية بالوظائف</caption>
            <thead>
              <tr className="bg-surface-alt text-text-muted">
                <th scope="col" className={th}>
                  الوظيفة
                </th>
                <th scope="col" className={thEnd}>
                  المبلغ الشهري
                </th>
                <th scope="col" className={thEnd}>
                  من يشغلها
                </th>
                {edits ? (
                  <th scope="col" className={th}>
                    <span className="sr-only">تعديل</span>
                  </th>
                ) : null}
              </tr>
            </thead>
            <tbody>
              {data.positions.map((row) => (
                <tr key={row.id} className="border-b border-border">
                  <th scope="row" className={`${td} text-start font-semibold`}>
                    {row.name}
                    {row.is_active ? null : (
                      <span className="block font-regular text-text-muted">معطَّلة</span>
                    )}
                  </th>
                  <td className={tdEnd}>
                    {amounts ? (
                      <AmountInput
                        aria-label={`أعباء ${row.name}`}
                        value={amounts[`p${row.id}`] ?? ""}
                        onChange={(value) => onChange(`p${row.id}`, value)}
                      />
                    ) : (
                      <Amount value={row.amount} />
                    )}
                  </td>
                  <td className={tdEnd}>{formatCount(row.holders)}</td>
                  {edits ? (
                    <td className={tdEnd}>
                      <PositionDialog position={row} />
                    </td>
                  ) : null}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  )
}
