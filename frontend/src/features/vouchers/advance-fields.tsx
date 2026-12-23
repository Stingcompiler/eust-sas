"use client"

import { errorMessage } from "@/api/client"
import { useSchedulePreview } from "@/api/payroll"
import { Amount, MonthText } from "@/components/amount"
import { useCurrentUser } from "@/components/shell/app-shell"
import { AmountInput, MonthSelect } from "@/components/typed-inputs"
import { Card } from "@/components/ui/card"
import { Field, Input } from "@/components/ui/field"
import { StaffPicker } from "@/features/payroll/staff-picker"
import type { LineDraft, VoucherDraft } from "@/features/vouchers/draft"
import { latinDigits, parseAmount, parseInteger } from "@/lib/format"
import { useDebounced } from "@/lib/use-debounced"

const PREVIEW_DELAY_MS = 400

/** جدول الأقساط كما سيُنشأ عند الصرف، من حسبة الخادم (القسم 10.4). */
export function SchedulePreview({
  amount,
  installments,
  first,
}: {
  amount: string | null
  installments: number | null
  first: string | null
}) {
  const body =
    amount && installments && first
      ? JSON.stringify({ amount, installments, first_month: first })
      : null
  const settled = useDebounced(body, PREVIEW_DELAY_MS)
  const query = useSchedulePreview(settled === body ? settled : null)
  if (!body) {
    return (
      <p className="text-sm text-text-muted">
        يظهر جدول الأقساط حين تكتب المبلغ وعدد الأقساط وشهر أولها.
      </p>
    )
  }
  if (query.error) {
    return (
      <p className="text-sm text-danger dark:text-danger-strong">{errorMessage(query.error)}</p>
    )
  }
  return (
    <ol
      aria-label="جدول الأقساط"
      aria-busy={query.data === undefined || undefined}
      className="grid gap-x-6 text-sm md:grid-cols-2 xl:grid-cols-3"
    >
      {query.data?.map((row) => (
        <li key={row.month} className="flex justify-between gap-3 border-b border-border py-2">
          <MonthText value={row.month} />
          <Amount value={row.amount} />
        </li>
      ))}
    </ol>
  )
}

/** سلفة موظف: سطر واحد على حساب السلف، وعدد أقساطها وشهر أولها. */
export function AdvanceFields({
  draft,
  line,
  errorFor,
  onChange,
  onLine,
}: {
  draft: VoucherDraft
  line: LineDraft
  errorFor: (key: string) => string | undefined
  onChange: (patch: Partial<VoucherDraft>) => void
  onLine: (patch: Partial<LineDraft>) => void
}) {
  const { today } = useCurrentUser()
  return (
    <Card title="السلفة">
      <div className="flex flex-col gap-4">
        <div className="grid gap-4 md:grid-cols-2">
          <div data-field={`${line.key}.payee`}>
            <Field label="الموظف" error={errorFor(`${line.key}.payee`)}>
              {(props) => (
                <StaffPicker
                  {...props}
                  by="payee"
                  value={line.payee}
                  onChange={(payee) => onLine({ payee, payeeText: "" })}
                  onUnresolved={(payeeText) => onLine({ payeeText })}
                />
              )}
            </Field>
          </div>
          <div data-field={`${line.key}.amount`}>
            <Field label="مبلغ السلفة" error={errorFor(`${line.key}.amount`)}>
              {(props) => (
                <AmountInput
                  {...props}
                  value={line.amount}
                  onChange={(amount) => onLine({ amount })}
                />
              )}
            </Field>
          </div>
          <div data-field="advance_installments">
            <Field label="عدد الأقساط" error={errorFor("advance_installments")}>
              {(props) => (
                <Input
                  {...props}
                  dir="ltr"
                  inputMode="numeric"
                  autoComplete="off"
                  className="text-start"
                  value={draft.installments}
                  onChange={(event) => onChange({ installments: latinDigits(event.target.value) })}
                />
              )}
            </Field>
          </div>
          <div data-field="advance_first_month">
            <Field label="شهر أول قسط" error={errorFor("advance_first_month")}>
              {(props) => (
                <MonthSelect
                  {...props}
                  from={today}
                  count={24}
                  value={draft.firstMonth}
                  onChange={(firstMonth) => onChange({ firstMonth })}
                />
              )}
            </Field>
          </div>
        </div>
        <SchedulePreview
          amount={parseAmount(line.amount)}
          installments={parseInteger(draft.installments)}
          first={draft.firstMonth || null}
        />
      </div>
    </Card>
  )
}
