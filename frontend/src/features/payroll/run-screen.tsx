"use client"

import * as React from "react"
import Link from "next/link"

import { errorMessage, fieldErrors } from "@/api/client"
import {
  payrollApi,
  usePayrollMutation,
  usePayrollOptions,
  useRun,
  type PayrollRun,
  type PayrollRunWrite,
} from "@/api/payroll"
import { useVoucherMutation, voucherApi } from "@/api/vouchers"
import { ActionDialog } from "@/components/action-dialog"
import { Amount, Code, DateText, DateTimeText, MonthText } from "@/components/amount"
import { ApprovalPath } from "@/components/approval-path"
import { AttachmentLink, AttachmentList } from "@/components/attachment"
import { JournalTable } from "@/components/journal-table"
import { ActionBar, PageHeader } from "@/components/page"
import { QueryState } from "@/components/query-state"
import { useCanOpen } from "@/components/shell/app-shell"
import { useOfflineReason } from "@/components/shell/connection"
import { Button, buttonClass } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { DisabledReason, EmptyState, InlineMessage } from "@/components/ui/feedback"
import { Field, Input, Select, Textarea } from "@/components/ui/field"
import { DeductionsTable, MatchingTable } from "@/features/payroll/matching"
import {
  insuranceHref,
  recordsHref,
  runPrintHref,
  StructureChanges,
} from "@/features/payroll/shared"
import { BudgetCard, HoldNotice } from "@/features/vouchers/budget"
import { RecheckNotice } from "@/features/vouchers/deductions"
import { clearFlash, peekFlash, VoucherBadge } from "@/features/vouchers/shared"
import { VoucherActions } from "@/features/vouchers/voucher-actions"
import { Summary } from "@/features/vouchers/voucher-form"
import { StepsCard, VersionsCard, VoucherFacts } from "@/features/vouchers/voucher-view-screen"
import { employeeCount, parseInteger } from "@/lib/format"
import { useQueryId } from "@/lib/use-query-id"
import { useUnsaved } from "@/lib/use-unsaved"

type Settings = {
  description: string
  cash: string
  method: PayrollRunWrite["payment_method"]
  reference: string
}

const settingsOf = ({ voucher }: PayrollRun): Settings => ({
  description: voucher.description,
  cash: voucher.cash_account ? String(voucher.cash_account.id) : "",
  method: voucher.payment_method,
  reference: voucher.reference_no,
})

/** بيان الكشف وحساب صرفه. بقية ما فيه مولَّد من الهيكل والسجلات. */
function SettingsForm({
  run,
  settings,
  errors,
  onChange,
}: {
  run: PayrollRun
  settings: Settings
  errors: Record<string, string[]>
  onChange: (patch: Partial<Settings>) => void
}) {
  const options = usePayrollOptions(true)
  const saved = run.voucher.cash_account
  const accounts = options.data?.cash_accounts ?? (saved ? [saved] : [])
  return (
    <div className="grid gap-4 md:grid-cols-2">
      <Field label="حساب الصرف" error={errors.cash_account?.[0]}>
        {(props) => (
          <Select
            {...props}
            value={settings.cash}
            onChange={(event) => onChange({ cash: event.target.value })}
          >
            <option value="">اختر الحساب</option>
            {accounts.map((account) => (
              <option key={account.id} value={account.id}>
                {`\u2066${account.code}\u2069 ${account.name}`}
              </option>
            ))}
          </Select>
        )}
      </Field>
      <Field label="طريقة الدفع" error={errors.payment_method?.[0]}>
        {(props) => (
          <Select
            {...props}
            value={settings.method}
            onChange={(event) => onChange({ method: event.target.value as Settings["method"] })}
          >
            <option value="">اختر الطريقة</option>
            {options.data?.payment_methods.map((method) => (
              <option key={method.value} value={method.value}>
                {method.label}
              </option>
            ))}
          </Select>
        )}
      </Field>
      <Field label="البيان" error={errors.description?.[0]}>
        {(props) => (
          <Textarea
            {...props}
            rows={2}
            maxLength={500}
            value={settings.description}
            onChange={(event) => onChange({ description: event.target.value })}
          />
        )}
      </Field>
      <Field label="مرجع المستند (اختياري)" error={errors.reference_no?.[0]}>
        {(props) => (
          <Input
            {...props}
            dir="auto"
            maxLength={64}
            value={settings.reference}
            onChange={(event) => onChange({ reference: event.target.value })}
          />
        )}
      </Field>
    </div>
  )
}

function Regenerate({ run, onDone }: { run: PayrollRun; onDone: (text: string) => void }) {
  const regenerate = usePayrollMutation(
    () => payrollApi.regenerate(run.id),
    () => onDone("أُعيد توليد الكشف من الهيكل والسجلات الحالية.")
  )
  return (
    <ActionDialog
      trigger="إعادة التوليد"
      title={`إعادة توليد كشف ${run.label}`}
      description="تُقرأ الهياكل والأقساط والسجلات من جديد، وتزول المبالغ المعدَّلة في الكشف. بيانه وحساب صرفه يبقيان."
      confirmLabel="إعادة التوليد"
      mutation={regenerate}
    />
  )
}

/** ما يستوقف قارئ الكشف قبل أن يوقّع: القِدم، والفروق، ومن خرج منه. */
function RunNotices({ run }: { run: PayrollRun }) {
  return (
    <>
      {run.stale ? (
        <InlineMessage tone="warning">
          الكشف قديم: تغيّر الهيكل أو سجل أو قسط أو سياسة بعد توليده.{" "}
          {run.can_edit
            ? "أعد توليده قبل إرساله."
            : "لا يُوافَق عليه ولا يُصرف حتى يُعاد إلى معدّ الرواتب فيولّده من جديد."}
        </InlineMessage>
      ) : null}
      {run.unexplained_count > 0 ? (
        <InlineMessage tone="danger">
          فرق غير مفسَّر عند {employeeCount(run.unexplained_count)}. لا يوافق المراجع الداخلي على
          الكشف حتى يُسجَّل سببه.
        </InlineMessage>
      ) : null}
      {run.left_out.length > 0 ? (
        <InlineMessage tone="warning">
          موظفون نشطون بلا هيكل راتبي في هذا الشهر، فليسوا في الكشف:{" "}
          {run.left_out
            .map((row) => (row.has_records ? `${row.name} (له سجلات في الشهر)` : row.name))
            .join("، ")}
          .
        </InlineMessage>
      ) : null}
    </>
  )
}

function DeferredCard({ run }: { run: PayrollRun }) {
  if (run.deferred.length === 0) return null
  return (
    <Card title="أقساط مؤجَّلة من هذا الشهر">
      <ul className="flex flex-col divide-y divide-border text-sm">
        {run.deferred.map((row) => (
          <li key={row.id} className="flex flex-col gap-1 py-2">
            <span className="flex flex-wrap items-baseline justify-between gap-2">
              <span className="font-semibold">
                {row.employee.name} · القسط <Code>{`${row.number}/${row.count}`}</Code>
              </span>
              <Amount value={row.amount} />
            </span>
            <span className="text-text-secondary">
              {row.deferred_to ? (
                <>
                  إلى <MonthText value={row.deferred_to} /> ·{" "}
                </>
              ) : null}
              {row.defer_reason}
            </span>
            {row.defer_attachment ? <AttachmentLink attachment={row.defer_attachment} /> : null}
          </li>
        ))}
      </ul>
    </Card>
  )
}

function RunView({ run }: { run: PayrollRun }) {
  const canOpen = useCanOpen()
  const offline = useOfflineReason()
  const { voucher } = run
  const [outcome, setOutcome] = React.useState(() => peekFlash(voucher.id))
  React.useEffect(() => clearFlash(), [])
  const announce = (text: string) => {
    setOutcome(text)
    window.scrollTo({ top: 0 })
  }

  const kept = settingsOf(run)
  // null: لم يُغيَّر شيء، فيُعرض ما في الخادم.
  const [edited, setEdited] = React.useState<Settings | null>(null)
  const settings = edited ?? kept
  const dirty = run.can_edit && JSON.stringify(settings) !== JSON.stringify(kept)
  useUnsaved("payroll-run", dirty)

  const write = () =>
    payrollApi.updateRun(run.id, {
      description: settings.description.trim(),
      cash_account: parseInteger(settings.cash),
      payment_method: settings.method,
      reference_no: settings.reference.trim(),
      revision: voucher.revision,
    })
  const save = usePayrollMutation(write, () => setEdited(null))
  const submit = useVoucherMutation(
    async () => {
      // المراجعة من الكشف المعروض، أو من رد حفظه الآن: ما تغيّر في نافذة أخرى لا يُرسل دون أن يُرى.
      let shown = voucher
      if (dirty) {
        shown = (await write()).voucher
        setEdited(null)
      }
      return voucherApi.submit(shown.id, shown.revision)
    },
    (sent) => announce(`أُرسل الكشف، وهو الآن عند: ${sent.current_station_label}.`)
  )
  const busy = save.isPending || submit.isPending
  const failure = submit.error ?? save.error
  const change = (patch: Partial<Settings>) => {
    save.reset()
    submit.reset()
    setEdited({ ...settings, ...patch })
  }

  const returned =
    voucher.status === "RETURNED"
      ? voucher.steps.findLast((step) => step.action === "RETURN")
      : undefined
  // ما يمنع الإرسال من معاينة الخادم. مع تغيير لم يُحفظ يفحصه الخادم عند الإرسال.
  const blocker = run.stale
    ? "أعد توليد الكشف أولاً."
    : dirty
      ? null
      : (voucher.preview.issues[0]?.message ?? null)
  const files = voucher.attachments.filter((file) => !file.removed)
  const entry = voucher.entry?.lines ?? voucher.preview.entry
  const mine = voucher.actions.some((action) => action !== "CANCEL" && action !== "REVERSE")
  const month = `${run.year}-${String(run.month).padStart(2, "0")}-01`

  return (
    <div className="flex flex-1 flex-col">
      <PageHeader
        title={`كشف مرتبات \u2066${run.label}\u2069`}
        badge={<VoucherBadge status={voucher.status} label={voucher.status_label} />}
        description={
          <>
            {employeeCount(run.employees.length)} · وُلّد في <DateTimeText value={run.generated_at} />{" "}
            · حُسب بقواعد <DateText value={run.computed_on} />
          </>
        }
        actions={
          <>
            {canOpen("/payroll/records/") ? (
              <Link href={recordsHref(month)} className={buttonClass("quiet")}>
                سجلات الشهر
              </Link>
            ) : null}
            <Link href={insuranceHref(run.id)} className={buttonClass("secondary")}>
              كشف التأمينات
            </Link>
            <Link href={runPrintHref(run.id)} className={buttonClass("secondary")}>
              طباعة وتصدير
            </Link>
          </>
        }
      />
      <div className="flex flex-col gap-5">
        {outcome ? <InlineMessage tone="success">{outcome}</InlineMessage> : null}
        {returned ? (
          <InlineMessage tone="warning">
            أعاده {returned.actor}: {returned.reason}
          </InlineMessage>
        ) : null}
        <RunNotices run={run} />
        <RecheckNotice voucher={voucher} />
        <HoldNotice voucher={voucher} />
        <ApprovalPath route={voucher.route} mine={mine} />
        {/* بعرض الصفحة: عمود الفروق أهم ما في الكشف (R29)، فلا يُخفيه تمرير أفقي. */}
        <Card
          title="المطابقة"
          actions={run.can_edit ? <Regenerate run={run} onDone={announce} /> : null}
        >
          <MatchingTable key={run.generated_at} run={run} />
          <p className="pt-3 text-sm text-text-muted">
            افتح اسم الموظف لترى بنود استحقاقه واستقطاعه ومصدر كل بند.
          </p>
        </Card>
        <Card title="تفصيل الاستقطاعات">
          <DeductionsTable run={run} />
          {run.can_edit && canOpen("/payroll/records/") ? (
            <p className="pt-3 text-sm text-text-muted">
              لخصم أو غياب جديد: سجّله بمرفقه في{" "}
              <Link
                href={recordsHref(month)}
                className="font-semibold text-primary-strong underline underline-offset-2"
              >
                سجلات الشهر
              </Link>
              ، ثم أعد توليد الكشف.
            </p>
          ) : null}
        </Card>
        <div className="flex flex-col items-start gap-5 xl:flex-row">
          <div className="flex w-full min-w-0 flex-1 flex-col gap-5">
            <Card title="بيانات الكشف">
              {run.can_edit ? (
                <SettingsForm
                  run={run}
                  settings={settings}
                  errors={fieldErrors(failure)}
                  onChange={change}
                />
              ) : (
                <VoucherFacts voucher={voucher} />
              )}
            </Card>
            {entry.length > 0 ? (
              <Card title={voucher.entry ? "القيد المرحَّل" : "القيد المتوقع"}>
                <JournalTable
                  caption="قيد الكشف"
                  lines={entry}
                  total={
                    voucher.entry || voucher.cash_account ? voucher.preview.college_cost : null
                  }
                />
                <p className="pt-3 text-sm text-text-muted">
                  {voucher.entry ? (
                    <>
                      القيد <Code>{`${voucher.entry.number}/${voucher.entry.year}`}</Code> بتاريخ{" "}
                      <DateText value={voucher.entry.date} />.
                    </>
                  ) : (
                    "معاينة يحسبها الخادم. تُعاد الحسبة يوم الصرف بالقواعد السارية وقتها."
                  )}
                </p>
              </Card>
            ) : null}
            <Card title="تغييرات الهيكل منذ آخر كشف">
              {run.structure_changes.length > 0 ? (
                <StructureChanges changes={run.structure_changes} />
              ) : (
                <p className="text-sm text-text-muted">لم يتغير الهيكل منذ آخر كشف صُرف.</p>
              )}
            </Card>
            <DeferredCard run={run} />
            <VersionsCard voucher={voucher} />
          </div>
          <div className="flex w-full shrink-0 flex-col gap-5 xl:w-side">
            <Card title="الملخص">
              <Summary type={voucher.type} preview={voucher.preview} />
            </Card>
            <BudgetCard rows={voucher.preview.budget} />
            {files.length > 0 ? (
              <Card title="المرفقات">
                <AttachmentList attachments={files} />
              </Card>
            ) : null}
            <StepsCard voucher={voucher} />
          </div>
        </div>
      </div>
      {voucher.actions.length > 0 ? (
        <ActionBar
          status={
            failure ? (
              <InlineMessage tone="danger">{errorMessage(failure)}</InlineMessage>
            ) : dirty ? (
              <p>في الكشف تغيير لم يُحفظ.</p>
            ) : voucher.current_station_label ? (
              <p>عند: {voucher.current_station_label}.</p>
            ) : null
          }
        >
          <VoucherActions voucher={voucher} onOutcome={announce} editing />
          {run.can_edit ? (
            <>
              <DisabledReason reason={offline}>
                <Button
                  variant="secondary"
                  loading={save.isPending}
                  disabled={busy || !dirty}
                  onClick={() => {
                    submit.reset()
                    save.mutate(undefined)
                  }}
                >
                  حفظ
                </Button>
              </DisabledReason>
              <DisabledReason reason={offline ?? blocker}>
                <Button
                  loading={submit.isPending}
                  disabled={busy}
                  onClick={() => {
                    save.reset()
                    submit.mutate(undefined)
                  }}
                >
                  إرسال للاعتماد
                </Button>
              </DisabledReason>
            </>
          ) : null}
        </ActionBar>
      ) : null}
    </div>
  )
}

/** كشف شهر (الشاشة 5، القالب أ): مطابقته وقيده ومساره وإجراءاته. */
export function PayrollRunScreen() {
  const id = useQueryId()
  const query = useRun(id)
  if (id !== null && query.data) return <RunView key={id} run={query.data} />
  return (
    <>
      <PageHeader title="كشف المرتبات" />
      <Card>
        {id === null ? (
          <EmptyState title="لا كشف بهذا العنوان">افتح الكشف من قائمة الكشوف.</EmptyState>
        ) : (
          <QueryState query={query} />
        )}
      </Card>
    </>
  )
}
