"use client"

import Link from "next/link"

import { useBanking } from "@/api/banking"
import { errorMessage } from "@/api/client"
import type { Voucher } from "@/api/vouchers"
import { AmountInput } from "@/components/typed-inputs"
import { Card } from "@/components/ui/card"
import { InlineMessage } from "@/components/ui/feedback"
import { Field, Select } from "@/components/ui/field"
import { monthOf } from "@/features/banking/shared"
import type { LineDraft, VoucherDraft } from "@/features/vouchers/draft"

/** العمولة البنكية (القسم 14.1): مبلغها، ومطابقة الشهر الذي ظهرت في كشفه. سطر واحد. */
export function ChargeFields({
  draft,
  line,
  saved,
  errorFor,
  onChange,
  onLine,
}: {
  draft: VoucherDraft
  line: LineDraft
  saved: Voucher | null
  errorFor: (key: string) => string | undefined
  onChange: (patch: Partial<VoucherDraft>) => void
  onLine: (patch: Partial<LineDraft>) => void
}) {
  const query = useBanking()
  const months =
    query.data?.accounts
      .find((row) => String(row.account.id) === draft.cash)
      ?.months.filter((month) => month.reconciliation !== null) ?? []
  const kept = saved?.reconciliation
  const missing =
    kept &&
    String(kept.id) === draft.reconciliation &&
    !months.some((month) => month.reconciliation === kept.id)
  const none = Boolean(draft.cash) && query.data !== undefined && months.length === 0
  return (
    <Card title="العمولة">
      <div className="flex flex-col gap-4">
        <div className="grid gap-4 md:grid-cols-2">
          <div data-field="reconciliation">
            <Field
              label="مطابقة الشهر"
              error={errorFor("reconciliation") ?? errorMessage(query.error) ?? undefined}
              hint="الشهر الذي ظهرت العمولة في كشفه."
            >
              {(field) => (
                <Select
                  {...field}
                  value={draft.reconciliation}
                  disabled={!draft.cash}
                  onChange={(event) => onChange({ reconciliation: event.target.value })}
                >
                  <option value="">{!draft.cash ? "اختر حساب البنك أولاً" : "اختر المطابقة"}</option>
                  {missing ? (
                    <option value={kept.id}>{`${monthOf(kept)} · ${kept.status_label}`}</option>
                  ) : null}
                  {months.map((month) => (
                    <option key={month.period} value={month.reconciliation ?? ""}>
                      {`${monthOf(month)} · ${month.status_label}`}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
          </div>
          <div data-field={`${line.key}.amount`}>
            <Field
              label="مبلغ العمولة"
              error={errorFor(`${line.key}.amount`) ?? errorFor(`${line.key}.account`)}
            >
              {(field) => (
                <AmountInput
                  {...field}
                  value={line.amount}
                  onChange={(amount) => onLine({ amount })}
                />
              )}
            </Field>
          </div>
        </div>
        {none ? (
          <InlineMessage tone="warning">
            لم تبدأ مطابقة لهذا الحساب بعد. ابدأ مطابقة الشهر من{" "}
            <Link href="/banking/" className="font-bold underline underline-offset-2">
              شاشة مطابقة البنك
            </Link>{" "}
            ثم سجّل العمولة منها.
          </InlineMessage>
        ) : null}
        <p className="text-sm text-text-muted">
          خصمها البنك فعلاً، فتُرحَّل عند تأكيد المدير المالي ولو تجاوز بندها المتاح. ربطها بمطابقة
          معتمدة يعيدها مسودة عند الترحيل.
        </p>
      </div>
    </Card>
  )
}
