"use client"

import Link from "next/link"

import { useOverruns, type OverrunItem, type OverrunVoucher } from "@/api/settlement"
import { Amount, Code, DateText } from "@/components/amount"
import { PageHeader } from "@/components/page"
import { QueryState } from "@/components/query-state"
import { Button, buttonClass } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { EmptyState } from "@/components/ui/feedback"
import { Detail } from "@/features/access-shared"
import { ReportLink } from "@/features/reports/shared"
import { voucherHref } from "@/features/vouchers/shared"

function Causes({ title, rows }: { title: string; rows: OverrunVoucher[] }) {
  if (rows.length === 0) return null
  return (
    <div>
      <h3 className="text-sm font-semibold text-text-secondary">{title}</h3>
      <ul className="flex flex-col divide-y divide-border text-sm">
        {rows.map((row) => (
          <li key={row.id} className="flex flex-wrap items-baseline justify-between gap-3 py-2">
            <span>
              <Link
                href={voucherHref(row.id)}
                className="font-semibold text-primary-strong underline-offset-2 hover:underline"
              >
                {row.type_label}
                {row.number !== null ? (
                  <>
                    {" "}
                    <Code>{String(row.number)}</Code>
                  </>
                ) : null}
              </Link>{" "}
              <span className="text-text-muted">
                <DateText value={row.date} /> · {row.status_label}
              </span>
            </span>
            <Amount value={row.amount} />
          </li>
        ))}
      </ul>
    </div>
  )
}

function Item({ row }: { row: OverrunItem }) {
  return (
    <Card title={`${row.item.code} ${row.item.name}`}>
      <div className="flex flex-col gap-4">
        <dl className="grid grid-cols-2 gap-4 md:grid-cols-4">
          <Detail label="الموازنة السارية">
            <Amount value={row.effective} />
          </Detail>
          <Detail label="المنصرف">
            <Amount value={row.actual} />
          </Detail>
          <Detail label="المحجوز">
            <Amount value={row.committed} />
          </Detail>
          <Detail label="التجاوز">
            <Amount value={row.deficit} tone="danger" className="font-bold" />
          </Detail>
        </dl>
        <Causes title="عمولات بنكية في السنة" rows={row.bank_charges} />
        <Causes title="تسويات عهد معلّقة" rows={row.held_settlements} />
        {row.bank_charges.length === 0 && row.held_settlements.length === 0 ? (
          <p className="text-sm text-text-muted">
            لا عمولة ولا تسوية وراءه: راجع حركات البند في الموازنة.
          </p>
        ) : null}
      </div>
    </Card>
  )
}

/** التجاوزات بعد الصرف (القسم 14.1، القالب ج): بنود صار متاحها سالباً، وما سبّبها. */
export function OverrunsScreen() {
  const query = useOverruns()
  const data = query.data
  return (
    <div className="page-report">
      <PageHeader
        title="التجاوزات بعد الصرف"
        description="بنود تجاوز منصرفها موازنتها لأن المال خرج فعلاً. تُغطّى بنقل بين البنود أو من الاحتياط."
        actions={
          <div className="flex flex-wrap gap-2 print:hidden">
            <Link href="/budget/" className={buttonClass("quiet")}>
              الموازنة
            </Link>
            <ReportLink report="overruns" />
            <Button variant="secondary" disabled={!data} onClick={() => window.print()}>
              طباعة
            </Button>
          </div>
        }
      />
      {!data ? (
        <Card>
          <QueryState query={query} />
        </Card>
      ) : data.years.length === 0 ? (
        <Card>
          <EmptyState title="لا تجاوزات">كل البنود داخل موازنتها.</EmptyState>
        </Card>
      ) : (
        <div className="flex flex-col gap-6">
          {data.years.map((year) => (
            <section
              key={year.year}
              aria-label={`تجاوزات ${year.year}`}
              className="flex flex-col gap-4"
            >
              <h2 className="flex flex-wrap items-baseline justify-between gap-3 text-lg font-bold">
                <span>
                  السنة المالية <Code>{String(year.year)}</Code>
                </span>
                {year.items.length > 0 ? (
                  <span className="text-base">
                    مجموع التجاوز <Amount value={year.deficit} tone="danger" />
                  </span>
                ) : null}
              </h2>
              {year.items.length === 0 ? (
                <Card>
                  <EmptyState title="لا تجاوزات">كل البنود داخل موازنتها.</EmptyState>
                </Card>
              ) : null}
              {year.items.map((row) => (
                <Item key={row.item.id} row={row} />
              ))}
            </section>
          ))}
        </div>
      )}
    </div>
  )
}
