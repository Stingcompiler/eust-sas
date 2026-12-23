"use client"

import * as React from "react"
import Link from "next/link"

import { useCustodyStatement, type CustodyStatement } from "@/api/custody"
import { Amount, Code, DateText } from "@/components/amount"
import { PageHeader } from "@/components/page"
import { QueryState } from "@/components/query-state"
import { SummaryTile, SummaryTiles } from "@/components/summary-tile"
import { DateInput } from "@/components/typed-inputs"
import { Button, buttonClass } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { EmptyState, InlineMessage } from "@/components/ui/feedback"
import { td, tdEnd, th, thEnd } from "@/features/payroll/shared"
import { voucherHref } from "@/features/vouchers/shared"
import { isZero, parseDate } from "@/lib/format"
import { useQueryId } from "@/lib/use-query-id"

const shown = (value: string) => (isZero(value) ? null : <Amount value={value} />)

function Ages({ data }: { data: CustodyStatement }) {
  return (
    <Card title="أعمار الرصيد غير المسوّى">
      <div className="overflow-x-auto">
        <table className="w-full border-collapse text-sm">
          <caption className="sr-only">أعمار الرصيد غير المسوّى</caption>
          <thead>
            <tr className="bg-surface-alt text-text-muted">
              {data.buckets.map((bucket) => (
                <th key={bucket.key} scope="col" className={thEnd}>
                  {bucket.label}
                </th>
              ))}
              <th scope="col" className={thEnd}>
                المجموع
              </th>
            </tr>
          </thead>
          <tbody>
            <tr>
              {data.buckets.map((bucket) => (
                <td key={bucket.key} className={tdEnd}>
                  <Amount
                    value={bucket.amount}
                    className={isZero(bucket.amount) ? "text-text-muted" : undefined}
                    tone={bucket.key === "OVER" && !isZero(bucket.amount) ? "danger" : undefined}
                  />
                </td>
              ))}
              <td className={`${tdEnd} font-bold`}>
                <Amount value={data.unsettled} />
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <p className="pt-3 text-sm text-text-muted">
        العمر من تاريخ الصرف حتى <DateText value={data.date_to} />. المسوّى يُخصم من أقدم ما صُرف.
      </p>
    </Card>
  )
}

function Movements({ data }: { data: CustodyStatement }) {
  return (
    <Card title="الحركات">
      <div className="overflow-x-auto">
        <table className="w-full table-wide border-collapse text-sm">
          <caption className="sr-only">حركات العهدة</caption>
          <thead>
            <tr className="bg-surface-alt text-text-muted">
              {["التاريخ", "السند", "البيان"].map((label) => (
                <th key={label} scope="col" className={th}>
                  {label}
                </th>
              ))}
              {["مصروف", "مسوّى", "الرصيد"].map((label) => (
                <th key={label} scope="col" className={thEnd}>
                  {label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            <tr className="border-b border-border">
              <th scope="row" colSpan={5} className={`${td} font-regular text-start`}>
                رصيد أول المدى
              </th>
              <td className={tdEnd}>
                <Amount value={data.opening} />
              </td>
            </tr>
            {data.lines.map((line) => (
              <tr key={line.line_id} className="border-b border-border">
                <td className={td}>
                  <DateText value={line.date} />
                </td>
                <td className={td}>
                  {line.voucher !== null ? (
                    <Link
                      href={voucherHref(line.voucher)}
                      className="font-semibold text-primary-strong underline-offset-2 hover:underline"
                    >
                      {line.source_label}
                    </Link>
                  ) : (
                    line.source_label
                  )}
                  <span className="block text-text-muted">
                    قيد <Code>{`${line.entry_number}/${line.entry_year}`}</Code>
                  </span>
                </td>
                <td className={td}>{line.description}</td>
                <td className={tdEnd}>{shown(line.issued)}</td>
                <td className={tdEnd}>{shown(line.settled)}</td>
                <td className={tdEnd}>
                  <Amount value={line.balance} className="font-semibold" />
                </td>
              </tr>
            ))}
          </tbody>
          <tfoot>
            <tr className="border-t-2 border-border-strong font-bold">
              <th scope="row" colSpan={3} className={`${td} text-start`}>
                مجموع المدى ورصيد آخره
              </th>
              <td className={tdEnd}>
                <Amount value={data.movement_debit} />
              </td>
              <td className={tdEnd}>
                <Amount value={data.movement_credit} />
              </td>
              <td className={tdEnd}>
                <Amount value={data.closing} />
              </td>
            </tr>
          </tfoot>
        </table>
      </div>
    </Card>
  )
}

/** كشف العهدة وأعمارها (القسم 11، القالب ج). كل رقم فيه من الخادم (R64). */
export function CustodyStatementScreen() {
  const id = useQueryId()
  const [from, setFrom] = React.useState("")
  const [to, setTo] = React.useState("")
  const dateFrom = parseDate(from)
  const dateTo = parseDate(to)
  // تاريخ كُتب نصفه لا يُسأل عنه الخادم. الفارغ يختاره الخادم: أول السنة إلى اليوم.
  const waiting = Boolean((from.trim() && !dateFrom) || (to.trim() && !dateTo))
  const query = useCustodyStatement(
    id,
    { ...(dateFrom ? { date_from: dateFrom } : {}), ...(dateTo ? { date_to: dateTo } : {}) },
    !waiting
  )
  const data = query.data
  return (
    <div className="page-report">
      <PageHeader
        title={data ? `كشف عهدة ${data.custodian.name}` : "كشف العهدة"}
        description={
          data ? (
            <>
              <Code>{data.custodian.account.code}</Code> {data.custodian.account.name} · من{" "}
              <DateText value={data.date_from} /> إلى <DateText value={data.date_to} />
            </>
          ) : (
            "المصروف والمسوّى والرصيد غير المسوّى بأعماره."
          )
        }
        actions={
          <div className="flex flex-wrap items-center gap-2 print:hidden">
            <div className="w-amount">
              <DateInput aria-label="من تاريخ" value={from} onChange={setFrom} />
            </div>
            <div className="w-amount">
              <DateInput aria-label="إلى تاريخ" value={to} onChange={setTo} />
            </div>
            <Link href="/custody/" className={buttonClass("quiet")}>
              كل العهد
            </Link>
            <Button variant="secondary" disabled={!data} onClick={() => window.print()}>
              طباعة
            </Button>
          </div>
        }
      />
      {waiting ? (
        <p role="status" className="mb-4 text-sm text-text-secondary print:hidden">
          اكتب التاريخ كاملاً ليُحسب المدى.
        </p>
      ) : null}
      {id === null ? (
        <Card>
          <EmptyState title="لا عهدة بهذا العنوان">افتح الكشف من قائمة العهد.</EmptyState>
        </Card>
      ) : !data ? (
        waiting ? null : (
          <Card>
            <QueryState query={query} />
          </Card>
        )
      ) : (
        <div className="flex flex-col gap-5">
          <SummaryTiles label="ملخص العهدة">
            <SummaryTile
              label="المصروف"
              value={<Amount value={data.issued} />}
              hint="منذ إنشاء العهدة"
            />
            <SummaryTile
              label="المسوّى"
              value={<Amount value={data.settled} />}
              hint="بفواتير أو بنقد مُعاد"
            />
            <SummaryTile
              label="الرصيد غير المسوّى"
              value={<Amount value={data.unsettled} />}
              hint={
                <>
                  السقف <Amount value={data.custodian.ceiling} />
                </>
              }
            />
          </SummaryTiles>
          {isZero(data.pending_settlements) ? null : (
            <InlineMessage tone="info">
              تسويات قُدّمت ولم تُرحَّل: <Amount value={data.pending_settlements} />. تبقى في الرصيد حتى
              ترحيلها.
            </InlineMessage>
          )}
          <Ages data={data} />
          <Movements data={data} />
        </div>
      )}
    </div>
  )
}
