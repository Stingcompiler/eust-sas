"use client"

import * as React from "react"
import Link from "next/link"

import { fieldErrors } from "@/api/client"
import {
  registersApi,
  useLease,
  useLeases,
  useRegistersMutation,
  type Lease,
  type LeaseRow,
  type LeaseStatus,
} from "@/api/registers"
import { ActionDialog } from "@/components/action-dialog"
import { Amount, Code, DateText, DateTimeText, MonthText } from "@/components/amount"
import { AttachmentLink } from "@/components/attachment"
import { DataTable, onePage, TwoLine, type Column } from "@/components/data-table"
import { PageHeader } from "@/components/page"
import { QueryState } from "@/components/query-state"
import { SummaryTile, SummaryTiles } from "@/components/summary-tile"
import { Card } from "@/components/ui/card"
import { StatusBadge, type Tone } from "@/components/ui/feedback"
import { Field, Input, Select, Textarea } from "@/components/ui/field"
import { Detail, ListWithPanel } from "@/features/access-shared"
import { td, tdEnd, th, thEnd } from "@/features/payroll/shared"
import { LeaseForm } from "@/features/registers/lease-form"
import { ReportLink } from "@/features/reports/shared"
import { VoucherName, voucherHref } from "@/features/vouchers/shared"
import { matchesSearch } from "@/lib/arabic"
import { isZero, monthCount } from "@/lib/format"
import { useQueryId } from "@/lib/use-query-id"

const STATUS_TONE: Record<LeaseStatus, Tone> = {
  PENDING_FM: "info",
  ACTIVE: "success",
  ENDED: "neutral",
  REJECTED: "danger",
}
const MIN_REASON = 5

function LeaseBadge({ lease }: { lease: Pick<Lease, "status" | "status_label"> }) {
  return <StatusBadge tone={STATUS_TONE[lease.status]}>{lease.status_label}</StatusBadge>
}

const columns: Column<LeaseRow>[] = [
  {
    key: "tenant",
    header: "المستأجر والمكان",
    cell: (row) => <TwoLine title={row.tenant.name} sub={row.premises.name} />,
  },
  { key: "due", header: "المستحق", align: "end", cell: (row) => <Amount value={row.due} /> },
  { key: "paid", header: "المدفوع", align: "end", cell: (row) => <Amount value={row.paid} /> },
  {
    key: "overdue",
    header: "المتأخر",
    align: "end",
    cell: (row) =>
      isZero(row.overdue) ? (
        <Amount value={row.overdue} tone="secondary" />
      ) : (
        <TwoLine
          title={<Amount value={row.overdue} tone="danger" />}
          sub={monthCount(row.overdue_months)}
        />
      ),
  },
  {
    key: "deposit",
    header: "التأمين المودَع",
    align: "end",
    cell: (row) => <Amount value={row.deposit_held} />,
  },
  {
    key: "end",
    header: "نهاية العقد",
    cell: (row) => (
      <div className="flex flex-col items-start gap-1">
        <DateText value={row.ended_on ?? row.end_date} />
        <LeaseBadge lease={row} />
      </div>
    ),
  },
]

function LeaseActions({
  lease,
  onSelect,
}: {
  lease: Lease
  onSelect: (id: number | null) => void
}) {
  const [reason, setReason] = React.useState("")
  const confirm = useRegistersMutation(() => registersApi.confirmLease(lease.id))
  const reject = useRegistersMutation(() => registersApi.rejectLease(lease.id, reason.trim()))
  const withdraw = useRegistersMutation(
    () => registersApi.withdrawLease(lease.id),
    () => onSelect(null)
  )
  if (lease.actions.length === 0) return null
  return (
    <div className="flex flex-wrap justify-end gap-2">
      {lease.actions.includes("WITHDRAW") ? (
        <ActionDialog
          trigger="سحب العقد"
          title="سحب العقد"
          description="يُحذف العقد قبل تأكيده، وتُدخله من جديد مصحَّحاً. أثره باقٍ في سجل التدقيق."
          confirmLabel="أسحب العقد"
          mutation={withdraw}
        />
      ) : null}
      {lease.actions.includes("REJECT") ? (
        <ActionDialog
          trigger="رفض"
          title="رفض العقد"
          description="يصل السبب إلى من أدخله، ويُدخل عقداً مصحَّحاً."
          confirmLabel="أرفض العقد"
          mutation={reject}
          canSubmit={reason.trim().length >= MIN_REASON}
        >
          <Field label="سبب الرفض" error={fieldErrors(reject.error).reason?.[0]}>
            {(props) => (
              <Textarea
                {...props}
                required
                maxLength={500}
                value={reason}
                onChange={(event) => setReason(event.target.value)}
              />
            )}
          </Field>
        </ActionDialog>
      ) : null}
      {lease.actions.includes("CONFIRM") ? (
        <ActionDialog
          trigger="تأكيد العقد"
          triggerVariant="primary"
          title="تأكيد عقد الإيجار"
          description={
            <>
              عقد {lease.tenant.name} في {lease.premises.name} بإيجار شهري{" "}
              <Amount value={lease.monthly_rent} />. بعد تأكيده لا يُعدَّل، ويتغير بعقد جديد يُلغيه.
              {lease.supersedes ? " وينتهي العقد السابق قبل بدايته بيوم." : null}
            </>
          }
          confirmLabel="أؤكد العقد"
          mutation={confirm}
        />
      ) : null}
      {lease.actions.includes("SUPERSEDE") ? (
        <LeaseForm previous={lease} onCreated={(row) => onSelect(row.id)} />
      ) : null}
    </div>
  )
}

/** شهور حل موعدها أو دُفع عنها. ما لم يحل يُذكر عدده. */
function LeaseMonths({ lease }: { lease: Lease }) {
  const shown = lease.months.filter((row) => row.is_due || !isZero(row.paid))
  const rest = lease.months.length - shown.length
  return (
    <section className="flex flex-col gap-2">
      <h3 className="text-sm font-semibold text-text-secondary">الشهور</h3>
      {shown.length > 0 ? (
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-sm">
            <caption className="sr-only">شهور العقد المستحقة</caption>
            <thead>
              <tr className="bg-surface-alt text-text-muted">
                <th scope="col" className={th}>
                  الشهر
                </th>
                <th scope="col" className={thEnd}>
                  المدفوع
                </th>
                <th scope="col" className={thEnd}>
                  المتأخر
                </th>
              </tr>
            </thead>
            <tbody>
              {shown.map((row) => (
                <tr key={row.month} className="border-b border-border">
                  <td className={td}>
                    <MonthText value={row.month} />
                  </td>
                  <td className={tdEnd}>
                    <Amount value={row.paid} />
                  </td>
                  <td className={tdEnd}>
                    <Amount
                      value={row.overdue}
                      tone={isZero(row.overdue) ? "secondary" : "danger"}
                    />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
      {rest > 0 ? (
        <p className="text-sm text-text-muted">لم يحل موعد {monthCount(rest)} بعد.</p>
      ) : null}
    </section>
  )
}

function LeasePanel({ id, onSelect }: { id: number; onSelect: (id: number | null) => void }) {
  const query = useLease(id)
  const lease = query.data
  if (!lease) {
    return (
      <Card title="العقد">
        <QueryState query={query} />
      </Card>
    )
  }
  // عقد لم يُؤكَّد أو رُفض لا يستحق به شيء، فلا شهور تُعرض.
  const running = lease.status === "ACTIVE" || lease.status === "ENDED"
  const link = "font-semibold text-primary-strong underline-offset-2 hover:underline"
  const other = (target: number, text: string) => (
    <button type="button" className={link} onClick={() => onSelect(target)}>
      {text}
    </button>
  )
  return (
    <Card title={lease.tenant.name} actions={<LeaseBadge lease={lease} />}>
      <div className="flex flex-col gap-5">
        {lease.rejection_reason ? (
          <p className="text-sm">
            <span className="font-semibold">سبب الرفض:</span> {lease.rejection_reason}
          </p>
        ) : null}
        <dl className="grid grid-cols-2 gap-4">
          <Detail label="المكان" wide>
            {[lease.premises.name, lease.premises.location].filter(Boolean).join("، ")}
          </Detail>
          <Detail label="من">
            <DateText value={lease.start_date} />
          </Detail>
          <Detail label="إلى">
            <DateText value={lease.end_date} />
          </Detail>
          {lease.ended_on ? (
            <Detail label="انتهى قبل موعده في" wide>
              <DateText value={lease.ended_on} />
            </Detail>
          ) : null}
          <Detail label="الإيجار الشهري">
            <Amount value={lease.monthly_rent} />
          </Detail>
          <Detail label="يوم الاستحقاق">
            <Code>{lease.due_day}</Code>
          </Detail>
          <Detail label="التأمين في العقد">
            <Amount value={lease.deposit_amount} />
          </Detail>
          <Detail label="التأمين المودَع">
            <Amount value={lease.deposit_held} />
          </Detail>
          {isZero(lease.prepaid) ? null : (
            <Detail label="مدفوع مقدماً" wide>
              <Amount value={lease.prepaid} />
            </Detail>
          )}
          <Detail label="صورة العقد" wide>
            <AttachmentLink attachment={lease.attachment} />
          </Detail>
        </dl>
        {isZero(lease.overdue) ? null : (
          <section className="flex flex-col gap-2">
            <h3 className="text-sm font-semibold text-text-secondary">أعمار المتأخر</h3>
            <dl className="flex flex-col divide-y divide-border text-sm">
              {lease.ages
                .filter((age) => !isZero(age.amount))
                .map((age) => (
                  <div key={age.key} className="flex justify-between gap-4 py-2">
                    <dt>{age.label}</dt>
                    <dd>
                      <Amount value={age.amount} />
                    </dd>
                  </div>
                ))}
            </dl>
          </section>
        )}
        {running ? <LeaseMonths lease={lease} /> : null}
        {lease.movements.length > 0 ? (
          <section className="flex flex-col gap-2">
            <h3 className="text-sm font-semibold text-text-secondary">السندات</h3>
            <ul className="flex flex-col divide-y divide-border text-sm">
              {lease.movements.map((row) => (
                <li key={row.id} className="flex items-baseline justify-between gap-4 py-2">
                  <span>
                    <Link href={voucherHref(row.voucher.id)} className={link}>
                      <VoucherName voucher={row.voucher} />
                    </Link>
                    <span className="block text-text-muted">
                      {row.rent_month ? (
                        <>
                          إيجار <MonthText value={row.rent_month} />
                        </>
                      ) : (
                        row.account.name
                      )}
                    </span>
                  </span>
                  <Amount value={row.amount} />
                </li>
              ))}
            </ul>
          </section>
        ) : null}
        <p className="text-sm text-text-muted">
          أدخله {lease.entered_by}
          {lease.confirmed_by && lease.confirmed_at ? (
            <>
              . {lease.status === "REJECTED" ? "رفضه" : "أكّده"} {lease.confirmed_by} في{" "}
              <DateTimeText value={lease.confirmed_at} />
            </>
          ) : null}
          .
        </p>
        {lease.supersedes || lease.superseded_by ? (
          <p className="flex flex-wrap gap-4 text-sm">
            {lease.supersedes ? other(lease.supersedes, "العقد السابق") : null}
            {lease.superseded_by ? other(lease.superseded_by, "العقد الذي يُلغيه") : null}
          </p>
        ) : null}
        <LeaseActions key={lease.id} lease={lease} onSelect={onSelect} />
      </div>
    </Card>
  )
}

/** عقود الإيجار وتقريرها (الشاشة 15، القالب ب). كل رقم من الخادم، ولا شيء منه مُرحَّل. */
export function LeasesScreen() {
  const query = useLeases()
  const linked = useQueryId()
  // إشعار يفتح عقداً آخر والشاشة مفتوحة: الرابط الجديد يغلب ما اختير قبله.
  const [picked, setPicked] = React.useState<{ from: number | null; id: number | null }>()
  const selected = picked && picked.from === linked ? picked.id : linked
  const select = (id: number | null) => setPicked({ from: linked, id })
  const [status, setStatus] = React.useState<LeaseStatus | "">("")
  const [search, setSearch] = React.useState("")
  const report = query.data
  const rows = report?.rows.filter(
    (row) =>
      (status === "" || row.status === status) &&
      matchesSearch(`${row.tenant.name} ${row.premises.name}`, search)
  )
  // حالات في القائمة نفسها، بتسمياتها من الخادم.
  const statuses = [...new Map(report?.rows.map((row) => [row.status, row.status_label]))]
  return (
    <>
      <PageHeader
        title="عقود الإيجار"
        description={
          report ? (
            <>
              المستحق والمدفوع والمتأخر حتى <DateText value={report.today} />.
            </>
          ) : (
            "كل مستأجر وعقده وما عليه."
          )
        }
        actions={
          <>
            <ReportLink report="leases" />
            {report?.can_create ? <LeaseForm onCreated={(row) => select(row.id)} /> : null}
          </>
        }
      />
      <div className="flex flex-col gap-5">
        {report && report.rows.length > 0 ? (
          <SummaryTiles label="مجاميع الإيجار">
            <SummaryTile label="المستحق" value={<Amount value={report.totals.due} />} />
            <SummaryTile label="المدفوع" value={<Amount value={report.totals.paid} />} />
            <SummaryTile label="المتأخر" value={<Amount value={report.totals.overdue} />} />
            <SummaryTile
              label="التأمين المودَع"
              value={<Amount value={report.totals.deposit_held} />}
            />
          </SummaryTiles>
        ) : null}
        <ListWithPanel
          list={
            <Card>
              {report && report.rows.length > 0 ? (
                <div className="mb-4 flex flex-wrap gap-4">
                  <Field label="بحث">
                    {(props) => (
                      <Input
                        {...props}
                        type="search"
                        placeholder="المستأجر أو المكان"
                        value={search}
                        onChange={(event) => setSearch(event.target.value)}
                      />
                    )}
                  </Field>
                  <Field label="الحالة">
                    {(props) => (
                      <Select
                        {...props}
                        value={status}
                        onChange={(event) => setStatus(event.target.value as LeaseStatus | "")}
                      >
                        <option value="">كل الحالات</option>
                        {statuses.map(([value, label]) => (
                          <option key={value} value={value}>
                            {label}
                          </option>
                        ))}
                      </Select>
                    )}
                  </Field>
                </div>
              ) : null}
              <DataTable
                caption="عقود الإيجار"
                columns={columns}
                query={onePage(query, rows)}
                rowKey={(row) => row.id}
                selected={selected}
                onSelect={(row) => select(row.id)}
                empty={
                  report && report.rows.length > 0
                    ? { title: "لا عقد بهذا البحث", hint: "غيّر الاسم أو الحالة." }
                    : {
                        title: "لا عقود بعد",
                        hint: "يُدخلها كاتب الإيرادات، ويؤكدها المدير المالي.",
                      }
                }
              />
            </Card>
          }
          panel={
            selected !== null ? <LeasePanel key={selected} id={selected} onSelect={select} /> : null
          }
        />
      </div>
    </>
  )
}
