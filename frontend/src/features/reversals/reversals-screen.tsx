"use client"

import * as React from "react"
import Link from "next/link"

import { useReversal, useReversals, type Reversal } from "@/api/reversals"
import { Amount, DateTimeText } from "@/components/amount"
import { DataTable, TwoLine, type Column } from "@/components/data-table"
import { PageHeader } from "@/components/page"
import { QueryState } from "@/components/query-state"
import { useCurrentUser } from "@/components/shell/app-shell"
import { Card } from "@/components/ui/card"
import { InlineMessage } from "@/components/ui/feedback"
import { Checkbox, Field, Select } from "@/components/ui/field"
import { ListWithPanel } from "@/features/access-shared"
import { ReversalActions } from "@/features/reversals/reversal-actions"
import { ReversalFacts, ReversalLines, ReversalSteps } from "@/features/reversals/reversal-parts"
import { REVERSAL_STATUS, ReversalBadge, reversalHref } from "@/features/reversals/shared"
import { VoucherName } from "@/features/vouchers/shared"

const STATIONS = new Set(["FINANCE_MANAGER", "INTERNAL_AUDITOR", "TREASURER"])

const columns: Column<Reversal>[] = [
  {
    key: "voucher",
    header: "السند",
    cell: (row) => (
      <TwoLine title={row.voucher.description} sub={<VoucherName voucher={row.voucher} />} />
    ),
  },
  {
    key: "case",
    header: "التصحيح",
    cell: (row) => <TwoLine title={row.case_label} sub={row.requested_by} />,
  },
  {
    key: "amount",
    header: "المبلغ",
    align: "end",
    cell: (row) => <Amount value={row.amount} />,
  },
  {
    key: "at",
    header: "قُدّم",
    cell: (row) => <DateTimeText value={row.requested_at} />,
  },
  {
    key: "status",
    header: "الحالة",
    cell: (row) => <ReversalBadge status={row.status} label={row.status_label} />,
  },
]

function ReversalPanel({ id }: { id: number }) {
  const query = useReversal(id)
  const [outcome, setOutcome] = React.useState<string | null>(null)
  const row = query.data
  if (!row) {
    return (
      <Card>
        <QueryState query={query} />
      </Card>
    )
  }
  return (
    <Card aria-label="طلب العكس المحدد">
      <div className="flex flex-col gap-4">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <h2 className="min-w-0 flex-1 text-lg font-bold">{row.case_label}</h2>
          <ReversalBadge status={row.status} label={row.status_label} />
        </div>
        {outcome ? <InlineMessage tone="success">{outcome}</InlineMessage> : null}
        <ReversalFacts reversal={row} />
        <ReversalLines reversal={row} />
        <div>
          <h3 className="pb-1 text-sm font-semibold text-text-secondary">خطوات الطلب</h3>
          <ReversalSteps reversal={row} />
        </div>
        <Link
          href={reversalHref(row.id)}
          className="self-start text-sm font-semibold text-primary-strong underline underline-offset-2"
        >
          {row.entry ? "عرض الطلب وقيده العكسي" : "عرض الطلب كاملاً"}
        </Link>
        {row.actions.length > 0 ? (
          <div className="flex flex-col gap-2 border-t border-border pt-4">
            <ReversalActions reversal={row} onOutcome={setOutcome} stacked />
          </div>
        ) : null}
      </div>
    </Card>
  )
}

/** طلبات العكس بعد الصرف (الشاشة 14، القالب ب). من عنده محطة يبدأ بما ينتظره. */
export function ReversalsScreen() {
  const me = useCurrentUser()
  const station = me.acting_role !== null && STATIONS.has(me.acting_role)
  const [waiting, setWaiting] = React.useState(station)
  const [status, setStatus] = React.useState("")
  const [selected, setSelected] = React.useState<number | null>(null)
  const query = useReversals({ status, waiting })
  return (
    <>
      <PageHeader
        title="العكس بعد الصرف"
        description="طلبات تصحيح السندات المرحَّلة: إعادة تصنيف، أو استرداد، أو تحميل ذمة. يُقدَّم الطلب من شاشة السند."
      />
      <ListWithPanel
        list={
          <Card>
            <div className="mb-4 grid gap-4 md:grid-cols-3">
              <Field label="الحالة">
                {(props) => (
                  <Select
                    {...props}
                    value={status}
                    onChange={(event) => {
                      setStatus(event.target.value)
                      setSelected(null)
                    }}
                  >
                    <option value="">كل الحالات</option>
                    {Object.entries(REVERSAL_STATUS).map(([value, label]) => (
                      <option key={value} value={value}>
                        {label}
                      </option>
                    ))}
                  </Select>
                )}
              </Field>
              {station ? (
                <div className="flex items-end">
                  <Checkbox
                    className="h-control"
                    label="ما ينتظرني وحده"
                    checked={waiting}
                    onChange={(event) => {
                      setWaiting(event.target.checked)
                      setSelected(null)
                    }}
                  />
                </div>
              ) : null}
            </div>
            <DataTable
              caption="طلبات العكس"
              columns={columns}
              query={query}
              rowKey={(row) => row.id}
              selected={selected}
              onSelect={(row) => setSelected(row.id)}
              empty={
                waiting
                  ? { title: "لا طلب ينتظرك", hint: "أزل «ما ينتظرني وحده» لترى بقية الطلبات." }
                  : {
                      title: "لا طلبات عكس",
                      hint: "افتح سنداً مرحَّلاً واختر «طلب عكس» لتصحيح خطأ فيه.",
                    }
              }
            />
          </Card>
        }
        panel={selected !== null ? <ReversalPanel key={selected} id={selected} /> : null}
      />
    </>
  )
}
