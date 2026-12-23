"use client"

import * as React from "react"
import { Trash2Icon } from "lucide-react"

import { fieldErrors } from "@/api/client"
import { financeApi, useFinanceMutation, type DeductionRule } from "@/api/finance"
import { ActionDialog } from "@/components/action-dialog"
import { Code } from "@/components/amount"
import { AmountInput, DateInput } from "@/components/typed-inputs"
import { Button } from "@/components/ui/button"
import { InlineMessage } from "@/components/ui/feedback"
import { Checkbox, Field, Input } from "@/components/ui/field"
import {
  asMoney,
  formatDate,
  formatMoney,
  latinDigits,
  parseAmount,
  parseDate,
  parsePercent,
  voucherCount,
} from "@/lib/format"

type Bracket = { key: string; from: string; to: string; rate: string; fixed: string }

let serial = 0
const newBracket = (from = ""): Bracket => ({
  key: `bracket-${(serial += 1)}`,
  from,
  to: "",
  rate: "",
  fixed: "",
})

const shown = (value: string | null) => (value === null ? "" : formatMoney(asMoney(value)))

function draftOf(rule: DeductionRule) {
  // آخر نسخة هي ما يُبنى عليه، ولو لم يحن تاريخها.
  const latest = rule.next ?? rule.current
  return {
    date: "",
    active: rule.follows_policy || latest.is_active,
    rate: latest.rate ?? "",
    amount: shown(latest.amount),
    brackets:
      latest.brackets.length > 0
        ? latest.brackets.map((row) => ({
            ...newBracket(shown(row.from_amount)),
            to: shown(row.to_amount),
            rate: row.rate,
            fixed: shown(row.fixed_amount),
          }))
        : [newBracket()],
  }
}

function PercentInput({
  value,
  onChange,
  ...props
}: Omit<React.ComponentProps<"input">, "value" | "onChange"> & {
  value: string
  onChange: (text: string) => void
}) {
  return (
    <Input
      {...props}
      dir="ltr"
      inputMode="decimal"
      autoComplete="off"
      placeholder="0"
      value={value}
      onChange={(event) => onChange(latinDigits(event.target.value))}
    />
  )
}

/** شرائح متصلة: بداية كل شريحة هي نهاية سابقتها، فلا فجوة ولا تداخل يُكتب. */
function BracketTable({
  rows,
  onChange,
}: {
  rows: Bracket[]
  onChange: (rows: Bracket[]) => void
}) {
  const patch = (key: string, change: Partial<Bracket>) =>
    onChange(rows.map((row) => (row.key === key ? { ...row, ...change } : row)))
  const head = "px-1 py-2 text-start font-semibold"
  return (
    <fieldset className="flex flex-col gap-2">
      <legend className="pb-1 text-sm font-semibold text-text-secondary">شرائح الضريبة</legend>
      <div className="overflow-x-auto">
        <table className="w-full border-collapse text-sm">
          <caption className="sr-only">شرائح الضريبة</caption>
          <thead>
            <tr className="bg-surface-alt text-text-muted">
              <th scope="col" className={head}>
                فوق
              </th>
              <th scope="col" className={head}>
                حتى
              </th>
              <th scope="col" className={head}>
                النسبة %
              </th>
              <th scope="col" className={head}>
                مبلغ ثابت
              </th>
              <th scope="col" className={head}>
                <span className="sr-only">حذف</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row, index) => {
              const at = `الشريحة ${index + 1}`
              const last = index === rows.length - 1
              const previous = rows[index - 1]
              return (
                <tr key={row.key} className="border-b border-border">
                  <td className="px-1 py-2">
                    <AmountInput
                      aria-label={`فوق، ${at}`}
                      disabled={previous !== undefined}
                      value={previous ? previous.to : row.from}
                      onChange={(from) => patch(row.key, { from })}
                    />
                  </td>
                  <td className="px-1 py-2">
                    <AmountInput
                      aria-label={`حتى، ${at}`}
                      placeholder={last ? "بلا حد" : "0.00"}
                      disabled={last}
                      value={last ? "" : row.to}
                      onChange={(to) => patch(row.key, { to })}
                    />
                  </td>
                  <td className="px-1 py-2">
                    <PercentInput
                      aria-label={`النسبة، ${at}`}
                      value={row.rate}
                      onChange={(rate) => patch(row.key, { rate })}
                    />
                  </td>
                  <td className="px-1 py-2">
                    <AmountInput
                      aria-label={`المبلغ الثابت، ${at}`}
                      value={row.fixed}
                      onChange={(fixed) => patch(row.key, { fixed })}
                    />
                  </td>
                  <td className="w-control py-2">
                    <button
                      type="button"
                      aria-label={`حذف ${at}`}
                      disabled={rows.length === 1}
                      className="inline-flex size-control items-center justify-center rounded-md text-text-secondary hover:bg-surface-alt hover:text-text disabled:text-text-muted"
                      onClick={() => {
                        const left = rows.filter((other) => other.key !== row.key)
                        // حذف الأولى يُبقي بداية الوعاء لما يليها.
                        const [first, ...rest] = left
                        onChange(
                          index === 0 && first ? [{ ...first, from: row.from }, ...rest] : left
                        )
                      }}
                    >
                      <Trash2Icon aria-hidden="true" className="size-icon" strokeWidth={1.8} />
                    </button>
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
      <Button
        variant="quiet"
        className="self-start"
        onClick={() => onChange([...rows, newBracket()])}
      >
        شريحة جديدة
      </Button>
      <p className="text-sm text-text-muted">
        الضريبة: المبلغ الثابت للشريحة، زائد نسبتها على ما فوق بدايتها. ما دون أول شريحة بلا ضريبة.
      </p>
    </fieldset>
  )
}

function bodyOfBrackets(rows: Bracket[]) {
  const found = []
  for (const [index, row] of rows.entries()) {
    const from = parseAmount(rows[index - 1]?.to ?? row.from)
    const last = index === rows.length - 1
    const to = last ? null : parseAmount(row.to)
    const rate = parsePercent(row.rate)
    const fixed = row.fixed.trim() ? parseAmount(row.fixed) : asMoney("0.00")
    if (!from || (!last && !to) || !rate || !fixed) return null
    found.push({ from_amount: from, to_amount: to, rate, fixed_amount: fixed })
  }
  return found
}

/** نسخة جديدة من القاعدة: قيمتها وتفعيلها وتاريخ سريانها، وأثرها مذكور قبل الحفظ (القالب و). */
export function ReviseRule({ rule, onDone }: { rule: DeductionRule; onDone: () => void }) {
  const [draft, setDraft] = React.useState(() => draftOf(rule))
  const change = (patch: Partial<typeof draft>) => {
    save.reset()
    setDraft((old) => ({ ...old, ...patch }))
  }
  const date = parseDate(draft.date)
  const rate = rule.calc === "PERCENT" ? parsePercent(draft.rate) : null
  const amount = rule.calc === "FIXED" ? parseAmount(draft.amount) : null
  const untouched = draft.brackets.every((row) => !row.from && !row.to && !row.rate && !row.fixed)
  const brackets =
    rule.calc !== "BRACKETS" ? undefined : untouched ? [] : bodyOfBrackets(draft.brackets)
  const valid =
    rule.calc === "PERCENT"
      ? rate !== null
      : rule.calc === "FIXED"
        ? amount !== null
        : brackets !== null
  const save = useFinanceMutation(() =>
    financeApi.reviseRule(rule.code, {
      based_on: (rule.next ?? rule.current).id,
      effective_from: date ?? "",
      is_active: draft.active,
      rate,
      amount,
      brackets: brackets ?? undefined,
    })
  )
  const errors = fieldErrors(save.error)
  return (
    <ActionDialog
      trigger="تعديل القاعدة"
      triggerVariant="primary"
      title={`تعديل ${rule.name}`}
      description="يُحفظ التعديل نسخة جديدة تسري من تاريخها. ما صُرف قبله لا يتغير."
      confirmLabel="حفظ النسخة"
      mutation={save}
      canSubmit={date !== null && valid}
      onOpenChange={(open) => {
        if (open) setDraft(draftOf(rule))
      }}
      onDone={onDone}
    >
      {rule.calc === "PERCENT" ? (
        <Field
          label="النسبة المئوية"
          error={
            errors.rate?.[0] ??
            (draft.rate.trim() && !rate ? "اكتب النسبة رقماً، مثل 8 أو 7.5." : undefined)
          }
        >
          {(props) => (
            <PercentInput
              {...props}
              value={draft.rate}
              onChange={(value) => change({ rate: value })}
            />
          )}
        </Field>
      ) : null}
      {rule.calc === "FIXED" ? (
        <Field label="المبلغ" error={errors.amount?.[0]}>
          {(props) => (
            <AmountInput
              {...props}
              value={draft.amount}
              onChange={(value) => change({ amount: value })}
            />
          )}
        </Field>
      ) : null}
      {rule.calc === "BRACKETS" ? (
        <BracketTable rows={draft.brackets} onChange={(rows) => change({ brackets: rows })} />
      ) : null}
      {rule.follows_policy ? null : (
        <Checkbox
          label="القاعدة مفعَّلة من تاريخ السريان"
          checked={draft.active}
          onChange={(event) => change({ active: event.target.checked })}
        />
      )}
      <Field
        label="تسري من"
        error={
          errors.effective_from?.[0] ??
          (draft.date.trim().length >= 10 && !date ? "اكتب التاريخ بصيغة يوم/شهر/سنة." : undefined)
        }
        hint={
          rule.last_posted
            ? `بعد \u2066${formatDate(rule.last_posted)}\u2069، تاريخ آخر سند مرحَّل تمسه القاعدة.`
            : "يوم/شهر/سنة."
        }
      >
        {(props) => (
          <DateInput {...props} value={draft.date} onChange={(value) => change({ date: value })} />
        )}
      </Field>
      {rule.waiting_vouchers > 0 ? (
        <InlineMessage tone="warning">
          في مسار الاعتماد الآن: {voucherCount(rule.waiting_vouchers)}. ما يُصرف منها من تاريخ
          السريان واختلفت حسبته يعود بأرقامه الجديدة إلى المدير المالي.
        </InlineMessage>
      ) : null}
      {rule.next?.effective_from ? (
        <InlineMessage tone="info">
          لهذه القاعدة نسخة تسري من <Code>{formatDate(rule.next.effective_from)}</Code>. النسخة
          الجديدة بعدها.
        </InlineMessage>
      ) : null}
    </ActionDialog>
  )
}
