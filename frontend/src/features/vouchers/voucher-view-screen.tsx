"use client"

import * as React from "react"
import Link from "next/link"

import { useVoucher, useVoucherVersion, type Preview, type Voucher } from "@/api/vouchers"
import { Amount, Code, DateText, DateTimeText, MonthText } from "@/components/amount"
import { AssetCardList } from "@/features/registers/asset-cards"
import { ApprovalPath } from "@/components/approval-path"
import { AttachmentLink, AttachmentList } from "@/components/attachment"
import { JournalTable } from "@/components/journal-table"
import { ActionBar, PageHeader } from "@/components/page"
import { QueryState } from "@/components/query-state"
import { Button, buttonClass } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { EmptyState, InlineMessage } from "@/components/ui/feedback"
import { Detail } from "@/features/access-shared"
import { monthOf, reconciliationHref } from "@/features/banking/shared"
import { runHref } from "@/features/payroll/shared"
import { ReversalsCard } from "@/features/reversals/reversals-card"
import { hasOpeningTrail, OpeningTrail } from "@/features/setup/opening-changes"
import { SchedulePreview } from "@/features/vouchers/advance-fields"
import { BudgetCard, HoldNotice } from "@/features/vouchers/budget"
import {
  DeductionNote,
  FrozenDeductions,
  isYearRecheck,
  RecheckNotice,
} from "@/features/vouchers/deductions"
import { datedByPreparer, isTransfer, voucherNumber } from "@/features/vouchers/draft"
import { FcCard } from "@/features/vouchers/fc-card"
import {
  clearFlash,
  isShort,
  peekFlash,
  printHref,
  VoucherBadge,
  voucherHref,
  VoucherName,
} from "@/features/vouchers/shared"
import { VoucherActions } from "@/features/vouchers/voucher-actions"
import { entryTotal, Summary } from "@/features/vouchers/voucher-form"
import { formatRate, installmentCount } from "@/lib/format"
import { useQueryId } from "@/lib/use-query-id"

type Line = {
  line_no: number
  account: { code: string; name: string }
  payee: { name: string } | null
  description: string
  amount: string
  fc_amount?: string | null
  debit: string
  credit: string
  /** ما صار للسطر بعد الترحيل (R35). لا يوجد في نسخة سابقة. */
  bearing_account?: { code: string; name: string } | null
  reclassified?: boolean
  recovery?: Voucher["lines"][number]["recovery"]
  recovery_label?: string
  recovered_amount?: string
  /** عقد السطر وشهره، وبطاقات الأصل الثابت (القسم 16). */
  lease?: { tenant: string; premises: string } | null
  rent_month?: string | null
  assets?: React.ComponentProps<typeof AssetCardList>["cards"]
}

/** ما عُكس من السطر، والحساب الذي يحمله الآن إن انتقل. */
function LineTrack({ line }: { line: Line }) {
  const moved = line.reclassified && line.bearing_account
  const recovered = line.recovery !== undefined && line.recovery !== "NONE"
  if (!moved && !recovered) return null
  return (
    <span className="block font-semibold text-text-secondary">
      {moved ? (
        <span className="block">
          أُعيد تصنيفه إلى <Code>{line.bearing_account?.code ?? ""}</Code>{" "}
          {line.bearing_account?.name}
        </span>
      ) : null}
      {recovered ? (
        <span className="block">
          {line.recovery_label}: <Amount value={line.recovered_amount ?? NOTHING} />
        </span>
      ) : null}
    </span>
  )
}

const NOTHING = "0.00"

/** سطور السند للقراءة: على الشاشة وفي نسخة سابقة وفي المطبوع. */
export function LinesView({
  lines,
  journal,
  total,
  nets,
  returned = NOTHING,
  currency = "",
}: {
  lines: Line[]
  journal: boolean
  total: string
  /** في سند الصرف: استقطاع كل سطر وصافيه من حسبة الخادم. */
  nets?: Preview | null
  /** في تسوية العهدة: النقد المُعاد، يدخل المجموع مع السطور. */
  returned?: string
  /** عملة حساب النقد الأجنبي: يُعرض مبلغ كل سطر بها قبل قيمته بالجنيه. */
  currency?: string
}) {
  const head = "px-3 py-2 font-semibold"
  const shown = (value: string) => (value === NOTHING ? null : <Amount value={value} />)
  return (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse text-sm">
        <caption className="sr-only">سطور السند</caption>
        <thead>
          <tr className="bg-surface-alt text-text-muted">
            <th scope="col" className={`${head} text-start`}>
              الحساب
            </th>
            <th scope="col" className={`${head} text-start`}>
              المستفيد
            </th>
            {currency ? (
              <th scope="col" className={`${head} text-end`}>
                بعملة <Code>{currency}</Code>
              </th>
            ) : null}
            {(journal ? ["مدين", "دائن"] : [currency ? "القيمة بالجنيه" : "المبلغ"]).map(
              (label) => (
                <th key={label} scope="col" className={`${head} text-end`}>
                  {label}
                </th>
              )
            )}
            {nets ? (
              <>
                <th scope="col" className={`${head} text-end`}>
                  استقطاع
                </th>
                <th scope="col" className={`${head} text-end`}>
                  الصافي
                </th>
              </>
            ) : null}
          </tr>
        </thead>
        <tbody>
          {lines.map((line) => {
            const share = nets?.lines.find((row) => row.line_no === line.line_no)
            return (
              <tr key={line.line_no} className="border-b border-border">
                <td className="px-3 py-2">
                  <Code>{line.account.code}</Code> {line.account.name}
                  {line.description ? (
                    <span className="block text-text-muted">{line.description}</span>
                  ) : null}
                  {line.lease ? (
                    <span className="block text-text-secondary">
                      {[line.lease.tenant, line.lease.premises].filter(Boolean).join("، ")}
                      {line.rent_month ? (
                        <>
                          {" "}
                          · إيجار <MonthText value={line.rent_month} />
                        </>
                      ) : null}
                    </span>
                  ) : null}
                  {line.assets && line.assets.length > 0 ? (
                    <AssetCardList cards={line.assets} />
                  ) : null}
                  <LineTrack line={line} />
                </td>
                <td className="px-3 py-2">{line.payee?.name}</td>
                {currency ? (
                  <td className="px-3 py-2 text-end">
                    {line.fc_amount ? <Amount value={line.fc_amount} /> : null}
                  </td>
                ) : null}
                {(journal ? [line.debit, line.credit] : [line.amount]).map((value, index) => (
                  <td key={index} className="px-3 py-2 text-end">
                    {shown(value)}
                  </td>
                ))}
                {nets ? (
                  <>
                    <td className="px-3 py-2 text-end">
                      {share ? <Amount value={share.deductions} tone="secondary" /> : null}
                    </td>
                    <td className="px-3 py-2 text-end">
                      {share ? <Amount value={share.net} /> : null}
                    </td>
                  </>
                ) : null}
              </tr>
            )
          })}
        </tbody>
        <tfoot>
          {returned === NOTHING ? null : (
            <tr className="border-b border-border">
              <th scope="row" colSpan={2} className="px-3 py-2 text-start font-regular">
                نقد مُعاد إلى الخزينة أو البنك
              </th>
              <td className="px-3 py-2 text-end">
                <Amount value={returned} />
              </td>
            </tr>
          )}
          <tr className="border-t-2 border-border-strong font-bold">
            <th scope="row" colSpan={currency ? 3 : 2} className="px-3 py-2 text-start font-bold">
              المجموع
            </th>
            {(journal ? [total, total] : [total]).map((value, index) => (
              <td key={index} className="px-3 py-2 text-end">
                <Amount value={value} />
              </td>
            ))}
            {nets ? (
              <>
                <td className="px-3 py-2 text-end">
                  <Amount value={nets.deductions_total} />
                </td>
                <td className="px-3 py-2 text-end">
                  <Amount value={nets.net_total} />
                </td>
              </>
            ) : null}
          </tr>
        </tfoot>
      </table>
    </div>
  )
}

/** بيانات السند المشتركة بين الشاشة والمطبوع. ما لا قيمة له لا يظهر. */
export function VoucherFacts({ voucher }: { voucher: Voucher }) {
  const paid = !datedByPreparer(voucher.type)
  const charge = voucher.type === "BANK_CHARGE"
  const settlement = voucher.type === "CUSTODY_SETTLEMENT"
  return (
    <dl className="grid grid-cols-2 gap-4 md:grid-cols-3 print:grid-cols-3">
      <Detail label="تاريخ الإعداد">
        <DateText value={voucher.date} />
      </Detail>
      {voucher.effective_date ? (
        <Detail
          label={
            settlement
              ? "تاريخ الترحيل"
              : paid
                ? "تاريخ الصرف"
                : charge
                  ? "تاريخ العمولة"
                  : "تاريخ القيد"
          }
        >
          <DateText value={voucher.effective_date} />
        </Detail>
      ) : null}
      {voucher.payment_order_no !== null ? (
        <Detail label="إذن الصرف">
          <Code>{`${voucher.payment_order_no}/${voucher.payment_order_year}`}</Code>
        </Detail>
      ) : null}
      {voucher.cash_account ? (
        <Detail
          label={
            voucher.type === "RECEIPT"
              ? "حساب القبض"
              : charge
                ? "حساب البنك"
                : isTransfer(voucher.type)
                  ? "الحساب المحوَّل منه"
                  : settlement
                    ? "حساب النقد المُعاد"
                    : "حساب الصرف"
          }
        >
          <Code>{voucher.cash_account.code}</Code> {voucher.cash_account.name}
        </Detail>
      ) : null}
      {voucher.fx_rate ? (
        <Detail label="سعر الصرف">
          <Code>{formatRate(voucher.fx_rate)}</Code> جنيه لكل{" "}
          <Code>{`1 ${voucher.cash_account?.currency ?? ""}`}</Code>
        </Detail>
      ) : null}
      {voucher.reconciliation ? (
        <Detail label="مطابقة البنك">
          <Link
            href={reconciliationHref(voucher.reconciliation.id)}
            className="font-semibold text-primary-strong underline-offset-2 hover:underline"
          >
            {monthOf(voucher.reconciliation)}
          </Link>{" "}
          · {voucher.reconciliation.status_label}
        </Detail>
      ) : null}
      {voucher.payment_method_label ? (
        <Detail label={voucher.type === "RECEIPT" ? "طريقة القبض" : "طريقة الدفع"}>
          {voucher.payment_method_label}
        </Detail>
      ) : null}
      {voucher.custodian ? (
        <Detail label="أمين العهدة">
          {voucher.custodian.name} · <Code>{voucher.custodian.account.code}</Code>
        </Detail>
      ) : null}
      {voucher.new_custody_ceiling ? (
        <Detail label="سقف العهدة الجديد">
          <Amount value={voucher.new_custody_ceiling} />
        </Detail>
      ) : null}
      {voucher.replenishes ? (
        <Detail label="استعاضة عن">
          <Link
            href={voucherHref(voucher.replenishes.id)}
            className="font-semibold text-primary-strong underline-offset-2 hover:underline"
          >
            <VoucherName voucher={voucher.replenishes} />
          </Link>
        </Detail>
      ) : null}
      {voucher.advance_installments !== null && voucher.advance_first_month ? (
        <Detail label="الأقساط">
          {installmentCount(voucher.advance_installments)} من{" "}
          <MonthText value={voucher.advance_first_month} />
        </Detail>
      ) : null}
      {voucher.journal_purpose_label ? (
        <Detail label="غرض القيد">{voucher.journal_purpose_label}</Detail>
      ) : null}
      {voucher.corrects_voucher ? (
        <Detail label="السند الأصلي">
          <Link
            href={voucherHref(voucher.corrects_voucher.id)}
            className="font-semibold text-primary-strong underline-offset-2 hover:underline"
          >
            <VoucherName voucher={voucher.corrects_voucher} />
          </Link>
        </Detail>
      ) : null}
      {voucher.reference_no ? (
        <Detail label="مرجع المستند">
          <Code>{voucher.reference_no}</Code>
        </Detail>
      ) : null}
      {voucher.party ? (
        <Detail label={voucher.type === "RECEIPT" ? "استُلم من" : "الجهة"}>{voucher.party}</Detail>
      ) : null}
      {voucher.approval_ref ? (
        <Detail label="رقم التصديق الورقي">
          <Code>{voucher.approval_ref}</Code>
        </Detail>
      ) : null}
      {voucher.late_entry ? (
        <Detail label="إدخال متأخر">
          {voucher.late_entry_reason} · <Code>{voucher.paper_ref}</Code>
        </Detail>
      ) : null}
      <Detail label="أعدّه">{voucher.created_by}</Detail>
    </dl>
  )
}

export function StepsCard({ voucher }: { voucher: Voucher }) {
  return (
    <Card title="خطوات السند">
      {voucher.steps.length === 0 ? (
        <p className="text-sm text-text-muted">لم يُرسل السند بعد.</p>
      ) : (
        <ol className="flex flex-col divide-y divide-border text-sm">
          {voucher.steps.map((step) => (
            <li key={step.id} className="flex flex-col gap-1 py-2">
              <span className="flex flex-wrap items-baseline justify-between gap-2">
                <span className="font-semibold">
                  {isYearRecheck(step) ? "إعادة فحص بعد تغيّر السنة" : step.action_label} ·{" "}
                  {step.station_label}
                </span>
                <span className="text-text-muted">
                  نسخة <Code>{String(step.version)}</Code>
                </span>
              </span>
              <span className="text-text-secondary">
                {step.actor}
                {step.acting_for ? <> بالإنابة عن {step.acting_for}</> : null} ·{" "}
                <DateTimeText value={step.at} />
              </span>
              {step.station === "INTERNAL_AUDITOR" && step.budget_year !== null ? (
                <span className="text-text-secondary">
                  فُحص على موازنة سنة <Code>{step.budget_year}</Code>
                </span>
              ) : null}
              {step.paper_signed_on ? (
                <span className="text-text-secondary">
                  وُقّع على الورق في <DateText value={step.paper_signed_on} />
                </span>
              ) : null}
              {step.reason ? <span>{step.reason}</span> : null}
            </li>
          ))}
        </ol>
      )}
    </Card>
  )
}

/** ما اعتُمد في نسخة كما ثُبّت عند إرسالها (R48). */
function VersionDetails({ voucher, version }: { voucher: Voucher; version: number }) {
  const query = useVoucherVersion(voucher.id, version)
  if (!query.data) return <QueryState query={query} />
  const { snapshot } = query.data
  return (
    <div className="flex flex-col gap-3 border-t border-border pt-4">
      <p className="text-sm font-semibold">{snapshot.description}</p>
      <LinesView
        lines={snapshot.lines.map((line) => {
          const rent = snapshot.leases?.find((row) => row.line_no === line.line_no)
          return {
            ...line,
            lease: rent ? { tenant: rent.label, premises: "" } : null,
            rent_month: rent?.rent_month,
            assets: snapshot.assets?.filter((row) => row.line_no === line.line_no),
          }
        })}
        journal={snapshot.type === "JOURNAL"}
        total={snapshot.totals.gross}
        returned={snapshot.custody?.cash_returned}
      />
      <FrozenDeductions rows={snapshot.deductions} />
      <p className="text-sm text-text-secondary">
        الصافي <Amount value={snapshot.totals.net} /> · حُسبت في{" "}
        <DateText value={snapshot.computed_on} />
      </p>
      {snapshot.attachments.length > 0 ? (
        <ul aria-label="مرفقات النسخة" className="flex flex-col gap-1 text-sm">
          {snapshot.attachments.map((file) => (
            <li key={file.id}>
              <AttachmentLink attachment={{ id: file.id, original_name: file.name }} />
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  )
}

export function VersionsCard({ voucher }: { voucher: Voucher }) {
  const [open, setOpen] = React.useState<number | null>(null)
  if (voucher.versions.length === 0) return null
  return (
    <Card title="نسخ السند">
      <div className="flex flex-col gap-4">
        <ul className="flex flex-col divide-y divide-border text-sm">
          {voucher.versions.map((row) => (
            <li key={row.version} className="flex items-center justify-between gap-3 py-1">
              <span>
                <span className="font-semibold">
                  نسخة <Code>{String(row.version)}</Code>
                </span>{" "}
                <span className="text-text-muted">
                  أُرسلت <DateTimeText value={row.submitted_at} />
                </span>
              </span>
              <Button
                variant="quiet"
                aria-expanded={open === row.version}
                onClick={() => setOpen(open === row.version ? null : row.version)}
              >
                {open === row.version ? "إخفاء" : "عرض"}
              </Button>
            </li>
          ))}
        </ul>
        {open !== null ? <VersionDetails key={open} voucher={voucher} version={open} /> : null}
      </div>
    </Card>
  )
}

/** إجراءات لا تعني أن السند ينتظر المستخدم. */
export const AFTERTHOUGHTS: ReadonlySet<Voucher["actions"][number]> = new Set(["CANCEL", "REVERSE"])

function VoucherView({ voucher }: { voucher: Voucher }) {
  // نتيجة ما نفّذه المستخدم للتو، هنا أو في النموذج الذي جاء منه.
  const [outcome, setOutcome] = React.useState(() => peekFlash(voucher.id))
  React.useEffect(() => clearFlash(), [])
  const number = voucherNumber(voucher)
  const journal = voucher.type === "JOURNAL"
  const short = isShort(voucher.path)
  const mine = voucher.actions.some((action) => !AFTERTHOUGHTS.has(action))
  const files = voucher.attachments.filter((file) => !file.removed)
  const older = voucher.attachments.filter((file) => file.removed)
  const returned =
    voucher.status === "RETURNED"
      ? voucher.steps.findLast((step) => step.action === "RETURN")
      : undefined
  const entry = voucher.entry?.lines ?? voucher.preview.entry
  const printable = voucher.versions.length > 0 && voucher.status !== "CANCELLED"
  return (
    <div className="flex flex-1 flex-col">
      <PageHeader
        title={number ? `${voucher.type_label} \u2066${number}\u2069` : voucher.type_label}
        badge={<VoucherBadge status={voucher.status} label={voucher.status_label} />}
        description={voucher.description}
        actions={
          <>
            {printable ? (
              <Link href={printHref(voucher.id)} className={buttonClass("secondary")}>
                نسخة للطباعة
              </Link>
            ) : null}
            {voucher.payroll_run !== null ? (
              <Link href={runHref(voucher.payroll_run)} className={buttonClass("primary")}>
                فتح كشف المرتبات
              </Link>
            ) : null}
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
        <RecheckNotice voucher={voucher} />
        <HoldNotice voucher={voucher} />
        <ApprovalPath route={voucher.route} confirms={short} mine={mine} />
        <div className="flex flex-col items-start gap-5 xl:flex-row">
          <div className="flex w-full min-w-0 flex-1 flex-col gap-5">
            <Card title="بيانات السند">
              <VoucherFacts voucher={voucher} />
            </Card>
            {hasOpeningTrail(voucher) ? (
              <OpeningTrail
                voucher={voucher}
                frame={(title, content) => <Card title={title}>{content}</Card>}
              />
            ) : null}
            <Card title="السطور">
              {voucher.lines.length > 0 || voucher.cash_returned !== NOTHING ? (
                <div className="flex flex-col gap-3">
                  <LinesView
                    lines={voucher.lines}
                    journal={journal}
                    total={voucher.gross_total}
                    returned={voucher.cash_returned}
                    currency={voucher.cash_account?.currency}
                    nets={
                      voucher.type === "PAYMENT" || voucher.type === "ADVANCE"
                        ? voucher.preview
                        : null
                    }
                  />
                  <DeductionNote preview={voucher.preview} />
                </div>
              ) : (
                <EmptyState title="لا سطور بعد" />
              )}
            </Card>
            {voucher.type === "ADVANCE" ? (
              <Card title="جدول الأقساط عند الصرف">
                <SchedulePreview
                  amount={voucher.gross_total}
                  installments={voucher.advance_installments}
                  first={voucher.advance_first_month}
                />
              </Card>
            ) : null}
            {entry.length > 0 ? (
              <Card title={voucher.entry ? "القيد المرحَّل" : "القيد المتوقع"}>
                <JournalTable
                  caption="قيد السند"
                  lines={entry}
                  total={
                    voucher.entry || voucher.in_approval
                      ? entryTotal(voucher.preview, voucher.type)
                      : null
                  }
                />
                <p className="pt-3 text-sm text-text-muted">
                  {voucher.entry ? (
                    <>
                      القيد <Code>{`${voucher.entry.number}/${voucher.entry.year}`}</Code> بتاريخ{" "}
                      <DateText value={voucher.entry.date} />.
                    </>
                  ) : (
                    `معاينة يحسبها الخادم.${["PAYMENT", "ADVANCE", "PAYROLL", "CUSTODY_SETTLEMENT", "FC_CONVERSION"].includes(voucher.type) ? ` تُعاد الحسبة يوم ${voucher.type === "CUSTODY_SETTLEMENT" ? "الترحيل" : "الصرف"} بالقواعد السارية وقتها.` : ""}${voucher.late_entry && voucher.preview.fc ? " سعر الخروج يُحسب على رصيد العملة في يوم خروجها الفعلي." : ""}`
                  )}
                </p>
              </Card>
            ) : null}
            <VersionsCard voucher={voucher} />
          </div>
          <div className="flex w-full shrink-0 flex-col gap-5 xl:w-side">
            <Card title="الملخص">
              <Summary type={voucher.type} preview={voucher.preview} />
            </Card>
            {voucher.preview.fc ? <FcCard move={voucher.preview.fc} /> : null}
            <BudgetCard rows={voucher.preview.budget} />
            <Card title="المرفقات">
              {files.length > 0 ? (
                <AttachmentList attachments={files} />
              ) : (
                <p className="text-sm text-text-muted">لا مرفقات.</p>
              )}
              {older.length > 0 ? (
                <div className="pt-4">
                  <h3 className="text-sm font-semibold text-text-secondary">من نسخ سابقة</h3>
                  <AttachmentList attachments={older} />
                </div>
              ) : null}
            </Card>
            <ReversalsCard voucher={voucher} />
            <StepsCard voucher={voucher} />
          </div>
        </div>
      </div>
      {voucher.actions.length > 0 ? (
        <ActionBar
          status={
            voucher.current_station_label ? <p>عند: {voucher.current_station_label}.</p> : null
          }
        >
          <VoucherActions
            voucher={voucher}
            onOutcome={(text) => {
              setOutcome(text)
              window.scrollTo({ top: 0 })
            }}
          />
        </ActionBar>
      ) : null}
    </div>
  )
}

/** السند كاملاً (الشاشة 6، القالب أ): مساره وخطواته ونسخه ومرفقاته وإجراءاته. */
export function VoucherViewScreen() {
  const id = useQueryId()
  const query = useVoucher(id)
  if (id !== null && query.data) return <VoucherView key={id} voucher={query.data} />
  return (
    <>
      <PageHeader title="السند" />
      <Card>
        {id === null ? (
          <EmptyState title="لا سند بهذا العنوان">افتح السند من قائمة السندات.</EmptyState>
        ) : (
          <QueryState query={query} />
        )}
      </Card>
    </>
  )
}
