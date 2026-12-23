"use client"

import * as React from "react"

import { errorMessage } from "@/api/client"
import type { CustodyOption } from "@/api/custody"
import type { Voucher, VoucherOptions } from "@/api/vouchers"
import { Amount } from "@/components/amount"
import { AmountInput } from "@/components/typed-inputs"
import { Card } from "@/components/ui/card"
import { InlineMessage } from "@/components/ui/feedback"
import { Field, Select } from "@/components/ui/field"
import { Detail } from "@/features/access-shared"
import { withCustodian, type LineDraft, type VoucherDraft } from "@/features/vouchers/draft"
import { asMoney, formatMoney, isZero, parseAmount, parseInteger } from "@/lib/format"

type FieldsProps = {
  draft: VoucherDraft
  /** أمناء العهد النشطون كما أعادهم الخادم. */
  options: CustodyOption[] | undefined
  error: unknown
  /** السند المحفوظ: أمينه يبقى ظاهراً ولو عُطِّلت عهدته بعد الحفظ. */
  saved: Voucher | null
  errorFor: (key: string) => string | undefined
  onChange: (patch: Partial<VoucherDraft> | ((old: VoucherDraft) => Partial<VoucherDraft>)) => void
}

const shown = (value: string) => `\u2066${formatMoney(asMoney(value))}\u2069`

export const custodianOf = (options: CustodyOption[] | undefined, draft: VoucherDraft) =>
  options?.find((row) => String(row.id) === draft.custodian) ?? null

function CustodianSelect({ draft, options, error, saved, errorFor, onChange }: FieldsProps) {
  const known = custodianOf(options, draft)
  const former = saved?.custodian && String(saved.custodian.id) === draft.custodian && !known
  return (
    <div data-field="custodian">
      <Field
        label="أمين العهدة"
        error={errorFor("custodian") ?? errorMessage(error) ?? undefined}
        hint={
          options?.length === 0 ? "لا أمين عهدة مسجّل. يسجّله حامل صلاحية ضبط حدود العهد." : undefined
        }
      >
        {(props) => (
          <Select
            {...props}
            value={draft.custodian}
            onChange={(event) => {
              const id = parseInteger(event.target.value)
              const picked = options?.find((row) => row.id === id) ?? null
              onChange((old) => withCustodian(old, picked))
            }}
          >
            <option value="">اختر الأمين</option>
            {former && saved.custodian ? (
              <option value={saved.custodian.id}>{saved.custodian.name}</option>
            ) : null}
            {options?.map((row) => (
              <option key={row.id} value={row.id}>
                {`${row.name} · \u2066${row.account.code}\u2069`}
              </option>
            ))}
          </Select>
        )}
      </Field>
    </div>
  )
}

/** سند صرف عهدة (القسم 11): إنشاء العهدة أو رفع سقفها، أو استعاضة بعد تسوية. سطر واحد. */
export function CustodyIssueFields({
  line,
  onLine,
  ...props
}: FieldsProps & { line: LineDraft; onLine: (patch: Partial<LineDraft>) => void }) {
  const { draft, options, errorFor, onChange } = props
  const custodian = custodianOf(options, draft)
  const refill = draft.issueFor === "REPLENISH"
  return (
    <Card title="العهدة">
      <div className="flex flex-col gap-4">
        <div className="grid gap-4 md:grid-cols-2">
          <CustodianSelect {...props} />
          <Field label="الغرض">
            {(field) => (
              <Select
                {...field}
                value={draft.issueFor}
                onChange={(event) =>
                  onChange({
                    issueFor: event.target.value as VoucherDraft["issueFor"],
                    ceiling: "",
                    replenishes: "",
                  })
                }
              >
                <option value="CEILING">إنشاء العهدة أو رفع سقفها</option>
                <option value="REPLENISH">استعاضة بعد تسوية</option>
              </Select>
            )}
          </Field>
          {refill ? (
            <div data-field="replenishes">
              <Field
                label="التسوية المستعاضة"
                error={errorFor("replenishes") ?? errorFor("new_custody_ceiling")}
              >
                {(field) => (
                  <Select
                    {...field}
                    value={draft.replenishes}
                    disabled={!custodian}
                    onChange={(event) => {
                      onChange({ replenishes: event.target.value })
                      // الاستعاضة تعيد العهدة إلى سقفها: المقترح ما يتسع له السقف، من الخادم.
                      if (custodian && event.target.value && !line.amount.trim()) {
                        onLine({ amount: formatMoney(asMoney(custodian.room)) })
                      }
                    }}
                  >
                    <option value="">
                      {!custodian
                        ? "اختر الأمين أولاً"
                        : custodian.open_settlements.length === 0
                          ? "لا تسوية تنتظر الاستعاضة"
                          : "اختر التسوية"}
                    </option>
                    {custodian?.open_settlements.map((row) => (
                      <option key={row.id} value={row.id}>
                        {`\u2066${row.number}/${row.year}\u2069 · ${shown(row.amount)} · ${row.description}`}
                      </option>
                    ))}
                  </Select>
                )}
              </Field>
            </div>
          ) : (
            <div data-field="new_custody_ceiling">
              <Field label="سقف العهدة الجديد" error={errorFor("new_custody_ceiling")}>
                {(field) => (
                  <AmountInput
                    {...field}
                    value={draft.ceiling}
                    onChange={(ceiling) => onChange({ ceiling })}
                  />
                )}
              </Field>
            </div>
          )}
          <div data-field={`${line.key}.amount`}>
            <Field
              label="المبلغ المصروف"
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
        {custodian ? (
          <dl className="grid grid-cols-2 gap-4 border-t border-border pt-4 md:grid-cols-3">
            <Detail label="رصيد العهدة">
              <Amount value={custodian.balance} />
            </Detail>
            <Detail label="السقف القائم">
              <Amount value={custodian.ceiling} />
            </Detail>
            {refill ? (
              <Detail label="المتاح حتى السقف">
                <Amount value={custodian.room} />
              </Detail>
            ) : null}
          </dl>
        ) : null}
        <p className="text-sm text-text-muted">
          {refill
            ? "الاستعاضة تعيد العهدة إلى سقفها ولا تتجاوزه، بمسار التسوية الساري."
            : "يمر بالمحطات السبع، ولا يسري السقف الجديد إلا عند صرف هذا السند."}
        </p>
      </div>
    </Card>
  )
}

/** تسوية العهدة: أمينها، والنقد الذي أعاده إن أعاد. سطور المصروفات في جدول السطور. */
export function CustodySettlementFields({
  cashAccounts,
  ...props
}: FieldsProps & { cashAccounts: VoucherOptions["cash_accounts"] }) {
  const { draft, options, errorFor, onChange } = props
  const custodian = custodianOf(options, draft)
  const returned = parseAmount(draft.returned)
  const withCash = returned !== null && !isZero(returned)
  return (
    <Card title="العهدة">
      <div className="flex flex-col gap-4">
        <div className="grid gap-4 md:grid-cols-2">
          <CustodianSelect {...props} />
          <div data-field="cash_returned">
            <Field
              label="نقد مُعاد (اختياري)"
              error={errorFor("cash_returned")}
              hint="ما ردّه الأمين نقداً، فوق فواتيره."
            >
              {(field) => (
                <AmountInput
                  {...field}
                  value={draft.returned}
                  onChange={(text) => onChange({ returned: text })}
                />
              )}
            </Field>
          </div>
          {withCash ? (
            <div data-field="cash_account">
              <Field label="الحساب الذي استلم النقد" error={errorFor("cash_account")}>
                {(field) => (
                  <Select
                    {...field}
                    value={draft.cash}
                    onChange={(event) => onChange({ cash: event.target.value })}
                  >
                    <option value="">اختر الحساب</option>
                    {cashAccounts.map((account) => (
                      <option key={account.id} value={account.id}>
                        {`\u2066${account.code}\u2069 ${account.name}`}
                      </option>
                    ))}
                  </Select>
                )}
              </Field>
            </div>
          ) : null}
        </div>
        {custodian ? (
          <dl className="grid grid-cols-2 gap-4 border-t border-border pt-4 md:grid-cols-3">
            <Detail label="غير المسوّى">
              <Amount value={custodian.unsettled} />
            </Detail>
            <Detail label="سقف العملية الواحدة">
              <Amount value={custodian.per_txn_limit} />
            </Detail>
          </dl>
        ) : null}
        <InlineMessage tone="info">
          المال صُرف فعلاً: التسوية تحجز أثرها على الموازنة كاملاً من لحظة إرسالها.
        </InlineMessage>
      </div>
    </Card>
  )
}
