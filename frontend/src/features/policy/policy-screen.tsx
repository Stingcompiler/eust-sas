"use client"

import * as React from "react"
import Link from "next/link"

import { fieldErrors } from "@/api/client"
import {
  financeApi,
  useAccounts,
  useFinanceMutation,
  useFinancialPolicy,
  type FinancialPolicy,
  type PolicyChange,
} from "@/api/finance"
import { ActionDialog } from "@/components/action-dialog"
import { Code, DateText, DateTimeText } from "@/components/amount"
import { PageHeader } from "@/components/page"
import { QueryState } from "@/components/query-state"
import { useCanOpen } from "@/components/shell/app-shell"
import { Card } from "@/components/ui/card"
import { EmptyState, InlineMessage } from "@/components/ui/feedback"
import { Checkbox, Field, Input, Select, Textarea } from "@/components/ui/field"
import { Detail, RequestBadge } from "@/features/access-shared"
import { formatFraction, parseInteger } from "@/lib/format"

const INSURANCE = { STRUCTURE: "المرتب كاملاً", ACTUAL: "المستحق بعد خصم الغياب" } as const
const OVERTIME = { IN_PAYROLL: "ضمن كشف المرتبات", SEPARATE_VOUCHER: "بسند مستقل" } as const
const OFFLINE = { STOP: "يتوقف الصرف", PAPER_THEN_ENTER: "يُصرف ورقياً ثم يُدخل" } as const
const SETTLEMENT = { MEDIUM: "المسار المتوسط", FULL: "المسار الكامل" } as const

function useCashAccounts() {
  const accounts = useAccounts()
  return (accounts.data?.accounts ?? []).filter(
    (a) => a.is_active && !a.currency && ["BANK", "CASH", "RESERVE_FUND"].includes(a.kind)
  )
}

function options(labels: Record<string, string>) {
  return Object.entries(labels).map(([value, label]) => (
    <option key={value} value={value}>
      {label}
    </option>
  ))
}

function RequestChange({ policy }: { policy: FinancialPolicy }) {
  const cash = useCashAccounts()
  const initial = {
    budget_warning_threshold: policy.budget_warning_threshold,
    reserve_cash_account: String(policy.reserve_cash_account ?? ""),
    reserve_transfer_member_confirmation: policy.reserve_transfer_member_confirmation,
    insurance_base_on_absence: policy.insurance_base_on_absence,
    advance_stamp: policy.advance_stamp,
    advance_max_months: String(policy.advance_max_months ?? ""),
    overtime_mode: policy.overtime_mode,
    offline_payment_policy: policy.offline_payment_policy,
  }
  const [draft, setDraft] = React.useState(initial)
  const [note, setNote] = React.useState("")
  const request = useFinanceMutation(() =>
    financeApi.requestPolicyChange({
      ...draft,
      reserve_cash_account: parseInteger(draft.reserve_cash_account),
      advance_max_months: parseInteger(draft.advance_max_months),
      note: note.trim(),
    })
  )
  const errors = fieldErrors(request.error)
  const set = (patch: Partial<typeof draft>) => setDraft((old) => ({ ...old, ...patch }))
  return (
    <ActionDialog
      trigger="طلب تغيير"
      triggerVariant="primary"
      title="طلب تغيير السياسة المالية"
      description="يسري من لحظة تأكيد العميد على ما يُحسب بعدها، ولا يغيّر ما رُحِّل."
      confirmLabel="إرسال الطلب"
      mutation={request}
      canSubmit={JSON.stringify(draft) !== JSON.stringify(initial)}
      disabledReason={policy.pending ? "طلب سابق ينتظر تأكيد العميد." : null}
    >
      <Field
        label="حد التنبيه عند اقتراب السقف"
        error={errors.budget_warning_threshold?.[0]}
        hint="كسر من واحد: 0.80 تعني التنبيه عند 80% من سقف البند."
      >
        {(props) => (
          <Input
            {...props}
            dir="ltr"
            inputMode="decimal"
            value={draft.budget_warning_threshold}
            onChange={(e) => set({ budget_warning_threshold: e.target.value })}
          />
        )}
      </Field>
      <Field label="حساب مال الاحتياط" error={errors.reserve_cash_account?.[0]}>
        {(props) => (
          <Select
            {...props}
            value={draft.reserve_cash_account}
            onChange={(e) => set({ reserve_cash_account: e.target.value })}
          >
            <option value="">بلا حساب مستقل (ضمن الحسابات الجارية)</option>
            {cash.map((account) => (
              <option key={account.id} value={account.id}>
                {`\u2066${account.code}\u2069 ${account.name}`}
              </option>
            ))}
          </Select>
        )}
      </Field>
      <Field label="وعاء التأمين عند الغياب">
        {(props) => (
          <Select
            {...props}
            value={draft.insurance_base_on_absence}
            onChange={(e) =>
              set({ insurance_base_on_absence: e.target.value as keyof typeof INSURANCE })
            }
          >
            {options(INSURANCE)}
          </Select>
        )}
      </Field>
      <Field label="العمل الإضافي">
        {(props) => (
          <Select
            {...props}
            value={draft.overtime_mode}
            onChange={(e) => set({ overtime_mode: e.target.value as keyof typeof OVERTIME })}
          >
            {options(OVERTIME)}
          </Select>
        )}
      </Field>
      <Field label="الصرف عند انقطاع الإنترنت">
        {(props) => (
          <Select
            {...props}
            value={draft.offline_payment_policy}
            onChange={(e) =>
              set({ offline_payment_policy: e.target.value as keyof typeof OFFLINE })
            }
          >
            {options(OFFLINE)}
          </Select>
        )}
      </Field>
      <Field
        label="أقصى أشهر لسداد السلفة"
        error={errors.advance_max_months?.[0]}
        hint="اتركه فارغاً لعدم وضع حد."
      >
        {(props) => (
          <Input
            {...props}
            dir="ltr"
            inputMode="numeric"
            value={draft.advance_max_months}
            onChange={(e) => set({ advance_max_months: e.target.value })}
          />
        )}
      </Field>
      <Checkbox
        label="على السلفة دمغة يتحملها الموظف"
        checked={draft.advance_stamp}
        onChange={(e) => set({ advance_stamp: e.target.checked })}
      />
      <Checkbox
        label="المناقلة من الاحتياطي تنتظر تأكيد أعضاء اللجنة في النظام"
        checked={draft.reserve_transfer_member_confirmation}
        onChange={(e) => set({ reserve_transfer_member_confirmation: e.target.checked })}
      />
      <Field label="السبب (اختياري)">
        {(props) => <Textarea {...props} value={note} onChange={(e) => setNote(e.target.value)} />}
      </Field>
    </ActionDialog>
  )
}

function ChangeLines({ change }: { change: PolicyChange }) {
  return (
    <ul className="flex flex-col gap-1 text-sm">
      {change.lines.map((line) => (
        <li key={line}>{line}</li>
      ))}
    </ul>
  )
}

/** السياسة المالية (القسم 4.1): القيم السارية، وطلب تغييرها، وتاريخ ما تغيّر. */
export function PolicyScreen() {
  const canOpen = useCanOpen()
  const query = useFinancialPolicy()
  const cash = useCashAccounts()
  const policy = query.data
  const reserve = cash.find((account) => account.id === policy?.reserve_cash_account)
  return (
    <>
      <PageHeader
        title="السياسة المالية"
        description="كل تغيير يطلبه حامل الصلاحية ولا يسري إلا بتأكيد العميد، ويُحفظ بتاريخه."
        actions={
          policy?.can_request ? (
            <RequestChange key={policy.history[0]?.id ?? 0} policy={policy} />
          ) : null
        }
      />
      {!policy ? (
        <Card>
          <QueryState query={query} />
        </Card>
      ) : (
        <div className="flex flex-col gap-5">
          {policy.pending ? (
            <Card title="طلب ينتظر تأكيد العميد">
              <div className="flex flex-col gap-3">
                <ChangeLines change={policy.pending} />
                <p className="text-sm text-text-muted">
                  طلبه {policy.pending.requested_by} في{" "}
                  <DateTimeText value={policy.pending.created_at} />
                </p>
              </div>
            </Card>
          ) : null}
          <Card title="القيم السارية">
            <dl className="grid gap-5 md:grid-cols-2 xl:grid-cols-3">
              <Detail label="تاريخ بدء التشغيل">
                {policy.go_live_date ? (
                  <DateText value={policy.go_live_date} />
                ) : canOpen("/setup/") ? (
                  <Link href="/setup/" className="font-semibold text-primary underline">
                    لم يُحدد بعد
                  </Link>
                ) : (
                  "لم يُحدد بعد"
                )}
              </Detail>
              <Detail label="حد التنبيه عند اقتراب السقف">
                <Code>{formatFraction(policy.budget_warning_threshold)}</Code> من سقف البند
              </Detail>
              <Detail label="حساب مال الاحتياط">
                {reserve ? (
                  <>
                    <Code>{reserve.code}</Code> {reserve.name}
                  </>
                ) : (
                  "بلا حساب مستقل"
                )}
              </Detail>
              <Detail label="وعاء التأمين عند الغياب">
                {INSURANCE[policy.insurance_base_on_absence]}
              </Detail>
              <Detail label="العمل الإضافي">{OVERTIME[policy.overtime_mode]}</Detail>
              <Detail label="الصرف عند انقطاع الإنترنت">
                {OFFLINE[policy.offline_payment_policy]}
              </Detail>
              <Detail label="دمغة السلفة">{policy.advance_stamp ? "مفعَّلة" : "معطَّلة"}</Detail>
              <Detail label="أقصى أشهر لسداد السلفة">
                {policy.advance_max_months ? <Code>{policy.advance_max_months}</Code> : "بلا حد"}
              </Detail>
              <Detail label="تأكيد أعضاء اللجنة للمناقلة">
                {policy.reserve_transfer_member_confirmation ? "مفعَّل" : "معطَّل"}
              </Detail>
              <Detail label="مسار تسوية العهدة">
                {SETTLEMENT[policy.custody_settlement_path]}
              </Detail>
            </dl>
          </Card>
          <Card title="تاريخ التغييرات">
            {policy.history.length === 0 ? (
              <EmptyState title="لم تتغير السياسة بعد">
                كل طلب بُتّ فيه يظهر هنا بقيمه قبل وبعد.
              </EmptyState>
            ) : (
              <ul className="flex flex-col divide-y divide-border">
                {policy.history.map((change) => (
                  <li key={change.id} className="flex flex-col items-start gap-2 py-4">
                    <RequestBadge status={change.status} label={change.status_label} />
                    <ChangeLines change={change} />
                    <p className="text-sm text-text-muted">
                      طلبه {change.requested_by}، وبتّ فيه {change.decided_by}
                      {change.decided_at ? (
                        <>
                          {" "}
                          في <DateTimeText value={change.decided_at} />
                        </>
                      ) : null}
                    </p>
                  </li>
                ))}
              </ul>
            )}
          </Card>
          {policy.can_request ? null : (
            <InlineMessage tone="info">
              طلب التغيير لحامل صلاحية تعديل السياسة المالية من المدير المالي أو الوكيل.
            </InlineMessage>
          )}
        </div>
      )}
    </>
  )
}
