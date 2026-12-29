"use client"

import * as React from "react"
import Link from "next/link"
import { usePathname, useRouter, useSearchParams } from "next/navigation"

import {
  useClosingYear,
  useClosingYears,
  type ClosingDetail,
  type ClosingEntry,
  type ClosingRequest,
  type ClosingYear,
} from "@/api/closing"
import { Amount, Code, DateText, DateTimeText } from "@/components/amount"
import { AttachmentLink } from "@/components/attachment"
import { ActionBar, PageHeader } from "@/components/page"
import { QueryState } from "@/components/query-state"
import { useCanOpen } from "@/components/shell/app-shell"
import { Steps, type StepState } from "@/components/steps"
import { buttonClass } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { EmptyState, InlineMessage, StatusBadge } from "@/components/ui/feedback"
import { Select } from "@/components/ui/field"
import { Blockers } from "@/features/closing/blockers"
import { ClosingActions, useYearResult } from "@/features/closing/closing-actions"
import { Notes } from "@/features/closing/notes"
import { linkClass, RequestStatus, STAGE_NAME, YEAR_TONE } from "@/features/closing/shared"
import { td, tdEnd, th, thEnd } from "@/features/payroll/shared"
import { reportHref } from "@/features/reports/shared"
import { ReportTiles } from "@/features/reports/value"
import { parseInteger } from "@/lib/format"

/** السنة التي ينتظرها عمل: أقدم سنة انتهت ولم تُقفل مبدئياً، ثم ما ينتظر إقفالها النهائي، ثم الأحدث. */
function suggested(years: ClosingYear[]): ClosingYear | undefined {
  const oldest = [...years].reverse()
  return (
    oldest.find((row) => row.next_stage === "SOFT") ??
    oldest.find((row) => row.next_stage === "FINAL") ??
    years[0]
  )
}

function YearPicker({ years, year }: { years: ClosingYear[]; year: number }) {
  const router = useRouter()
  const pathname = usePathname()
  return (
    <div className="w-amount">
      <Select
        aria-label="السنة المالية"
        value={year}
        onChange={(event) => router.replace(`${pathname}?year=${event.target.value}`)}
      >
        {years.map((row) => (
          <option key={row.year} value={row.year}>
            السنة المالية {row.year}
          </option>
        ))}
      </Select>
    </div>
  )
}

/** أين يقف إقفال المرحلة: الطلب ثم المراجعة ثم التأكيد (D30). الحالة من الخادم. */
function stepStates(detail: ClosingDetail): [StepState, StepState, StepState] {
  if (detail.status === "CLOSED") return ["done", "done", "done"]
  if (detail.pending?.status === "PENDING_AUDITOR") return ["done", "current", "pending"]
  if (detail.pending?.status === "PENDING_DEAN") return ["done", "done", "current"]
  return [detail.next_stage ? "current" : "pending", "pending", "pending"]
}

function StageNote({ detail }: { detail: ClosingDetail }) {
  if (detail.status === "CLOSED") {
    return (
      <InlineMessage tone="info">
        السنة مقفلة نهائياً. خطأ يُكتشف فيها يُصحَّح بقيد في السنة المفتوحة.
      </InlineMessage>
    )
  }
  if (detail.status === "SOFT_CLOSED") {
    return (
      <InlineMessage tone="info">
        السنة مقفلة مبدئياً: لا يُقبل فيها إلا قيد تسوية نهاية السنة، ويتبعه قيد إقفال تكميلي بأثره.
        الإقفال النهائي بعد تقرير المراجع الخارجي.
      </InlineMessage>
    )
  }
  if (!detail.ended) {
    return (
      <InlineMessage tone="info">
        السنة جارية. تُقفل من أول يوم بعد <DateText value={detail.end_date} />.
      </InlineMessage>
    )
  }
  return null
}

function Result({ detail }: { detail: ClosingDetail }) {
  const query = useYearResult(detail)
  return (
    <section aria-label="نتيجة السنة" className="flex flex-col gap-2">
      {query.data ? (
        <ReportTiles label={`نتيجة سنة ${detail.year}`} tiles={query.data.tiles} />
      ) : (
        <QueryState query={query} />
      )}
      <div className="flex flex-wrap gap-4 text-sm">
        <Link
          href={reportHref("income", { date_from: detail.start_date, date_to: detail.end_date })}
          className={linkClass}
        >
          قائمة الإيرادات والمصروفات
        </Link>
        <Link href={reportHref("position", { as_of: detail.end_date })} className={linkClass}>
          المركز المالي في آخر يوم
        </Link>
        <Link href={`/budget/reserve/?year=${detail.year}`} className={linkClass}>
          موقف الاحتياط
        </Link>
      </div>
    </section>
  )
}

const entryNo = (row: { number: number; year: number }) => `${row.number}/${row.year}`

function Entries({ entries }: { entries: ClosingEntry[] }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse text-sm">
        <caption className="sr-only">قيود الإقفال</caption>
        <thead>
          <tr className="bg-surface-alt text-text-muted">
            <th scope="col" className={th}>
              القيد
            </th>
            <th scope="col" className={th}>
              التاريخ
            </th>
            <th scope="col" className={th}>
              النوع
            </th>
            <th scope="col" className={thEnd}>
              مجموعه
            </th>
          </tr>
        </thead>
        <tbody>
          {entries.map((row) => (
            <tr key={row.id} className="border-b border-border">
              <td className={td}>
                <Link href={reportHref("entry", { entry: row.id })} className={linkClass}>
                  <Code>{entryNo(row)}</Code>
                </Link>
              </td>
              <td className={td}>
                <DateText value={row.date} />
              </td>
              <td className={td}>
                <span className="font-semibold">{row.kind_label}</span>
                {row.trigger ? (
                  <span className="block text-text-muted">
                    تكميلي بعد القيد{" "}
                    <Link
                      href={reportHref("entry", { entry: row.trigger.id })}
                      className={linkClass}
                    >
                      <Code>{entryNo(row.trigger)}</Code>
                    </Link>
                  </span>
                ) : null}
              </td>
              <td className={tdEnd}>
                <Amount value={row.total} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function Signed({ task, by, at }: { task: string; by: string; at: string | null }) {
  return (
    <li>
      {task} <span className="font-semibold">{by}</span>
      {at ? (
        <>
          {" "}
          في <DateTimeText value={at} />
        </>
      ) : null}
    </li>
  )
}

/** طلب واحد: من طلب وراجع وأكّد، وما اطّلع عليه المدير المالي لحظة طلبه (القسم 15.1). */
function RequestRow({ row }: { row: ClosingRequest }) {
  return (
    <li className="flex flex-col gap-2 py-3 text-sm">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <span className="font-semibold">{row.stage_label}</span>
        <RequestStatus row={row} />
      </div>
      <ul className="flex flex-col gap-1 text-text-secondary">
        <Signed task="طلبه" by={row.requested_by} at={row.requested_at} />
        {row.reviewed_by ? <Signed task="راجعه" by={row.reviewed_by} at={row.reviewed_at} /> : null}
        {row.decided_by ? (
          <Signed
            task={row.status === "RETURNED" ? "أعاده" : "أكّده"}
            by={row.decided_by}
            at={row.decided_at}
          />
        ) : null}
      </ul>
      {row.note ? <p>السبب: {row.note}</p> : null}
      {row.external_report ? (
        <p>
          تقرير المراجع الخارجي: <AttachmentLink attachment={row.external_report} />
        </p>
      ) : null}
      <details>
        <summary className="cursor-pointer font-semibold text-primary-strong">
          ما اطّلع عليه المدير المالي عند الطلب
        </summary>
        <div className="pt-3">
          <Notes notes={row.acknowledged} links={false} />
        </div>
      </details>
    </li>
  )
}

function waiting(detail: ClosingDetail): string {
  const { pending } = detail
  if (pending) return `طلب ${STAGE_NAME[pending.stage]}: ${pending.status_label}.`
  if (detail.blockers.length > 0) return "شروط الإقفال لم تكتمل."
  return detail.next_stage ? `${STAGE_NAME[detail.next_stage]} لم يُطلب بعد.` : ""
}

function ClosingView({ detail, picker }: { detail: ClosingDetail; picker: React.ReactNode }) {
  const canOpen = useCanOpen()
  const [outcome, setOutcome] = React.useState<string | null>(null)
  const stage = detail.pending?.stage ?? detail.next_stage
  const [first, second, third] = stepStates(detail)
  // آخر طلب أُعيد هو ما يعالجه المدير المالي الآن، ما دام لا طلب بعده.
  const [latest] = detail.requests
  const returned = latest?.status === "RETURNED" ? latest : null
  return (
    <div className="flex flex-1 flex-col">
      <div className="mx-auto w-full max-w-steps flex-1">
        <PageHeader
          title="الإقفال السنوي"
          badge={
            <StatusBadge tone={YEAR_TONE[detail.status]}>
              <Code>{detail.year}</Code> {detail.status_label}
            </StatusBadge>
          }
          description={
            detail.status === "CLOSED"
              ? "أُقفلت السنة بمرحلتيها."
              : stage
                ? `${STAGE_NAME[stage]}: يطلبه المدير المالي، ويراجعه المراجع الداخلي، ويؤكده العميد.`
                : "الإقفال بمرحلتين: مبدئي بقيوده، ثم نهائي بعد تقرير المراجع الخارجي."
          }
          actions={
            <>
              {canOpen("/years/") ? (
                <Link href="/years/" className={buttonClass("quiet")}>
                  السنوات والفترات
                </Link>
              ) : null}
              {picker}
            </>
          }
        />
        <Steps
          steps={[
            { label: "1. الشروط والطلب", hint: "المدير المالي", state: first },
            { label: "2. المراجعة", hint: "المراجع الداخلي", state: second },
            { label: "3. التأكيد", hint: "العميد", state: third },
          ]}
        />
        <div className="flex flex-col gap-5">
          {outcome ? <InlineMessage tone="success">{outcome}</InlineMessage> : null}
          {returned && !outcome ? (
            <InlineMessage tone="warning">
              أعاد {returned.decided_by} الطلب: {returned.note}
            </InlineMessage>
          ) : null}
          <StageNote detail={detail} />
          <Result detail={detail} />
          {stage ? (
            <Card title="ما يمنع الإقفال">
              <Blockers blockers={detail.blockers} year={detail.year} />
            </Card>
          ) : null}
          {detail.entries.length > 0 ? (
            <Card title="قيود الإقفال">
              <Entries entries={detail.entries} />
            </Card>
          ) : null}
          {detail.ended ? (
            <Card title="ما يُعرض ولا يمنع">
              <div className="flex flex-col gap-4">
                <p className="text-sm text-text-secondary">
                  الأرصدة في آخر يوم من السنة، <DateText value={detail.notes.as_of} />.
                  {stage ? " يُحفظ ما هنا مع طلب الإقفال." : null}
                </p>
                <Notes notes={detail.notes} />
              </div>
            </Card>
          ) : null}
          {detail.requests.length > 0 ? (
            <Card title="طلبات الإقفال">
              <ul className="flex flex-col divide-y divide-border">
                {detail.requests.map((row) => (
                  <RequestRow key={row.id} row={row} />
                ))}
              </ul>
            </Card>
          ) : null}
        </div>
      </div>
      {detail.actions.length > 0 ? (
        <ActionBar status={<p>{waiting(detail)}</p>}>
          <ClosingActions
            detail={detail}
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

/** الإقفال السنوي وشروطه (الشاشة 19، القالب هـ، القسم 15). الإشعار يفتح `?year=`. */
export function ClosingScreen() {
  const asked = parseInteger(useSearchParams().get("year") ?? "")
  const overview = useClosingYears()
  const years = overview.data?.years ?? []
  const year = years.find((row) => row.year === asked) ?? suggested(years)
  const detail = useClosingYear(year?.year ?? null)
  const picker = year ? <YearPicker years={years} year={year.year} /> : null
  if (year && detail.data) {
    return <ClosingView key={year.year} detail={detail.data} picker={picker} />
  }
  return (
    <div className="mx-auto w-full max-w-steps">
      <PageHeader title="الإقفال السنوي" actions={picker} />
      <Card>
        {overview.data && !year ? (
          <EmptyState title="لا سنة مالية بعد">
            تُنشأ السنة الأولى حين يحدد المدير المالي تاريخ بدء التشغيل في معالج الإعداد.
          </EmptyState>
        ) : (
          <QueryState query={overview.data ? detail : overview} />
        )}
      </Card>
    </div>
  )
}
