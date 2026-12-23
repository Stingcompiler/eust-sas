"use client"

import * as React from "react"
import Link from "next/link"

import { useReversal, type Reversal } from "@/api/reversals"
import { Amount, Code, DateText } from "@/components/amount"
import { JournalTable } from "@/components/journal-table"
import { ActionBar, PageHeader } from "@/components/page"
import { Paper, Signatures } from "@/components/paper"
import { QueryState } from "@/components/query-state"
import { Button, buttonClass } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { EmptyState, InlineMessage } from "@/components/ui/feedback"
import { Detail } from "@/features/access-shared"
import { ReversalActions } from "@/features/reversals/reversal-actions"
import { ReversalFacts, ReversalLines, ReversalSteps } from "@/features/reversals/reversal-parts"
import { CASE_EFFECT, ReversalBadge } from "@/features/reversals/shared"
import { VoucherName } from "@/features/vouchers/shared"
import { useQueryId } from "@/lib/use-query-id"

/** إيصال استلام المبلغ المسترد (القسم 14.3)، من القيد العكسي المرحَّل. */
function Receipt({ reversal: row }: { reversal: Reversal }) {
  if (!row.entry || row.net_amount === null) return null
  return (
    <Paper
      label="إيصال الاستلام المطبوع"
      title="إيصال استلام"
      note={
        <>
          القيد <Code>{`${row.entry.number}/${row.entry.year}`}</Code>
        </>
      }
    >
      <p className="text-base">
        استُلم مبلغ <Amount value={row.net_amount} className="text-figure font-bold" /> جنيه، مسترداً
        من <VoucherName voucher={row.voucher} />.
      </p>
      <dl className="grid grid-cols-3 gap-4">
        <Detail label="تاريخ الاستلام">
          <DateText value={row.entry.date} />
        </Detail>
        <Detail label="أُودع في">
          <Code>{row.recovered_to_account?.code ?? ""}</Code> {row.recovered_to_account?.name}
        </Detail>
        <Detail label="المبلغ المعكوس">
          <Amount value={row.amount} />
        </Detail>
        <Detail label="بيان السند">{row.voucher.description}</Detail>
        <Detail label="سبب الاسترداد">{row.reason}</Detail>
      </dl>
      <ReversalLines reversal={row} />
      <Signatures
        rows={[
          { task: "سلّم المبلغ", by: null },
          { task: "استلمه أمين الخزينة", by: row.received_by },
        ]}
      />
    </Paper>
  )
}

function ReversalView({ reversal: row }: { reversal: Reversal }) {
  const [outcome, setOutcome] = React.useState<string | null>(null)
  const receipt = row.case === "RECOVERED" && row.status === "POSTED"
  return (
    <>
      <div className="flex flex-1 flex-col print:hidden">
        <PageHeader
          title={row.case_label}
          badge={<ReversalBadge status={row.status} label={row.status_label} />}
          description={
            <>
              <VoucherName voucher={row.voucher} /> · {row.voucher.description}
            </>
          }
          actions={
            <>
              <Link href="/reversals/" className={buttonClass("quiet")}>
                كل طلبات العكس
              </Link>
              {receipt ? (
                <Button variant="secondary" onClick={() => window.print()}>
                  طباعة إيصال الاستلام
                </Button>
              ) : null}
            </>
          }
        />
        <div className="flex flex-col gap-5">
          {outcome ? <InlineMessage tone="success">{outcome}</InlineMessage> : null}
          <div className="flex flex-col items-start gap-5 xl:flex-row">
            <div className="flex w-full min-w-0 flex-1 flex-col gap-5">
              <Card title="بيانات الطلب">
                <div className="flex flex-col gap-4">
                  <ReversalFacts reversal={row} />
                  <p className="text-sm text-text-muted">{CASE_EFFECT[row.case]}</p>
                </div>
              </Card>
              <Card title="ما يُعكس">
                <ReversalLines reversal={row} />
              </Card>
              <Card title="القيد العكسي">
                {row.entry ? (
                  <>
                    <JournalTable caption="القيد العكسي" lines={row.entry.lines} />
                    <p className="pt-3 text-sm text-text-muted">
                      القيد <Code>{`${row.entry.number}/${row.entry.year}`}</Code> بتاريخ{" "}
                      <DateText value={row.entry.date} />.
                    </p>
                  </>
                ) : (
                  <p className="text-sm text-text-muted">
                    {row.status === "REJECTED"
                      ? "انتهى الطلب بلا قيد."
                      : row.case === "RECOVERED"
                        ? "يُرحَّل حين يؤكد أمين الخزينة استلام النقد."
                        : "يُرحَّل عند موافقة المراجع الداخلي."}
                  </p>
                )}
              </Card>
            </div>
            <div className="flex w-full shrink-0 flex-col gap-5 xl:w-side">
              <Card title="خطوات الطلب">
                <ReversalSteps reversal={row} />
              </Card>
            </div>
          </div>
        </div>
        {row.actions.length > 0 ? (
          <ActionBar status={<p>{row.status_label}.</p>}>
            <ReversalActions
              reversal={row}
              onOutcome={(text) => {
                setOutcome(text)
                window.scrollTo({ top: 0 })
              }}
            />
          </ActionBar>
        ) : null}
      </div>
      {receipt ? <Receipt reversal={row} /> : null}
    </>
  )
}

/** طلب عكس كامل (الشاشة 14، القالب أ): ما يُعكس، ومن وافق، والقيد العكسي، وإيصال الاستلام. */
export function ReversalScreen() {
  const id = useQueryId()
  const query = useReversal(id)
  if (id !== null && query.data) return <ReversalView key={id} reversal={query.data} />
  return (
    <>
      <PageHeader title="طلب العكس" />
      <Card>
        {id === null ? (
          <EmptyState title="لا طلب بهذا العنوان">افتحه من قائمة طلبات العكس.</EmptyState>
        ) : (
          <QueryState query={query} />
        )}
      </Card>
    </>
  )
}
