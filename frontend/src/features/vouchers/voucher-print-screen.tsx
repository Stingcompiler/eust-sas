"use client"

import Link from "next/link"

import { useVoucherPrint } from "@/api/vouchers"
import { Code, DateText, DateTimeText } from "@/components/amount"
import { stationName, stationTask } from "@/components/approval-path"
import { PageHeader } from "@/components/page"
import { QueryState } from "@/components/query-state"
import { Button, buttonClass } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { EmptyState } from "@/components/ui/feedback"
import { DeductionNote } from "@/features/vouchers/deductions"
import { isShort, VoucherName, voucherHref } from "@/features/vouchers/shared"
import { LinesView, VoucherFacts } from "@/features/vouchers/voucher-view-screen"
import { useQueryId } from "@/lib/use-query-id"

/**
 * السند المطبوع (DESIGN_SYSTEM 8.1): A4 من اليمين، بالوضع الفاتح دائماً. ترويسة، بيانات، سطور،
 * المجموع رقماً، ثم خانة توقيع لكل محطة في مساره باسم من وقّع وتاريخه.
 */
export function VoucherPrintScreen() {
  const id = useQueryId()
  const query = useVoucherPrint(id)
  if (!query.data) {
    return (
      <>
        <PageHeader title="طباعة السند" />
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
  const { org, voucher, printed_at, printed_by } = query.data
  const short = isShort(voucher.path)
  return (
    <>
      <div className="print:hidden">
        <PageHeader
          title="طباعة السند"
          description="ورقة A4 بالوضع الفاتح. ما تحت هذا السطر هو ما يُطبع."
          actions={
            <>
              <Link href={voucherHref(voucher.id)} className={buttonClass("quiet")}>
                رجوع إلى السند
              </Link>
              <Button onClick={() => window.print()}>طباعة</Button>
            </>
          }
        />
      </div>
      <article
        aria-label="السند المطبوع"
        className="mx-auto flex max-w-steps flex-col gap-6 rounded-lg bg-surface p-8 shadow-card dark:border dark:border-card-border dark:shadow-none print:max-w-full print:rounded-none print:p-0"
      >
        <header className="flex items-start justify-between gap-4 border-b-2 border-border-strong pb-4">
          <div className="flex items-center gap-3">
            {org.logo ? (
              // eslint-disable-next-line @next/next/no-img-element -- تصدير ثابت بلا تحسين صور
              <img src={org.logo} alt="" width={56} height={56} />
            ) : null}
            <p className="font-display text-md font-bold">{org.name}</p>
          </div>
          <div className="flex flex-col items-end gap-1">
            <h2 className="font-display text-xl font-bold">
              <VoucherName voucher={voucher} />
            </h2>
            <p className="text-sm">
              {voucher.status_label} · نسخة <Code>{String(voucher.version)}</Code>
            </p>
          </div>
        </header>
        <p className="text-base font-semibold">{voucher.description}</p>
        <VoucherFacts voucher={voucher} />
        <LinesView
          lines={voucher.lines}
          journal={voucher.type === "JOURNAL"}
          total={voucher.gross_total}
          returned={voucher.cash_returned}
          currency={voucher.cash_account?.currency}
          nets={voucher.type === "PAYMENT" || voucher.type === "ADVANCE" ? voucher.preview : null}
        />
        <DeductionNote preview={voucher.preview} />
        <section aria-label="التوقيعات" className="grid grid-cols-3 gap-3">
          {voucher.route.map((station, index) => (
            <div
              key={station.station}
              className="flex signature-box flex-col gap-1 border border-border-strong p-3 text-sm"
            >
              <p className="font-semibold">{stationName(station)}</p>
              <p className="text-text-muted">{stationTask(voucher.route, index, short)}</p>
              {station.state === "DONE" ? (
                <>
                  <p>{station.signer}</p>
                  {station.acting_for ? <p>بالإنابة عن {station.acting_for}</p> : null}
                  {station.at ? (
                    <p>
                      <DateTimeText value={station.at} />
                    </p>
                  ) : null}
                  {station.paper_signed_on ? (
                    <p>
                      على الورق <DateText value={station.paper_signed_on} />
                    </p>
                  ) : null}
                </>
              ) : null}
            </div>
          ))}
        </section>
        <footer className="border-t border-border pt-3 text-sm text-text-muted">
          طبعه {printed_by} في <DateTimeText value={printed_at} />.
          {voucher.entry ? (
            <>
              {" "}
              القيد <Code>{`${voucher.entry.number}/${voucher.entry.year}`}</Code> بتاريخ{" "}
              <DateText value={voucher.entry.date} />.
            </>
          ) : (
            " السند لم يُرحَّل بعد."
          )}
        </footer>
      </article>
    </>
  )
}
