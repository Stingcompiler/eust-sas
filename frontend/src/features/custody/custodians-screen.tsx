"use client"

import * as React from "react"
import Link from "next/link"

import {
  custodyApi,
  useCustodians,
  useCustodyMutation,
  useCustodyPath,
  type Custodian,
  type Custodians,
  type CustodyPath,
  type PathDecision,
  type SettlementPath,
} from "@/api/custody"
import { ActionDialog } from "@/components/action-dialog"
import { Amount, Code, DateTimeText } from "@/components/amount"
import { DataTable, onePage, TwoLine, type Column } from "@/components/data-table"
import { PageHeader } from "@/components/page"
import { QueryState } from "@/components/query-state"
import { buttonClass } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { StatusBadge } from "@/components/ui/feedback"
import { Field, Textarea } from "@/components/ui/field"
import { Detail, ListWithPanel, RequestBadge } from "@/features/access-shared"
import { EditLimits, NewCustodian, ToggleCustodian } from "@/features/custody/custodian-form"
import { countsHref, statementHref } from "@/features/custody/shared"
import { ReportLink } from "@/features/reports/shared"
import { isZero } from "@/lib/format"

const columns: Column<Custodian>[] = [
  {
    key: "name",
    header: "الأمين",
    cell: (row) => (
      <TwoLine
        title={row.name}
        sub={
          <>
            <Code>{row.account.code}</Code> {row.account.name}
          </>
        }
      />
    ),
  },
  {
    key: "status",
    header: "الحالة",
    cell: (row) =>
      row.is_active ? (
        <StatusBadge tone="success">نشطة</StatusBadge>
      ) : (
        <StatusBadge tone="neutral">منتهية</StatusBadge>
      ),
  },
  {
    key: "ceiling",
    header: "السقف",
    align: "end",
    cell: (row) => <Amount value={row.ceiling} />,
  },
  {
    key: "balance",
    header: "الرصيد",
    align: "end",
    cell: (row) => <Amount value={row.balance} className="font-semibold" />,
  },
]

function CustodianPanel({ row, data }: { row: Custodian; data: Custodians }) {
  return (
    <Card title={`عهدة ${row.name}`}>
      <div className="flex flex-col gap-4">
        <dl className="grid grid-cols-2 gap-4">
          <Detail label="الرصيد غير المسوّى">
            <Amount value={row.balance} className="text-figure font-semibold" />
          </Detail>
          <Detail label="السقف">
            {row.can_set_ceiling ? "لم يُكتب بعد" : <Amount value={row.ceiling} />}
          </Detail>
          <Detail label="سقف العملية الواحدة">
            <Amount value={row.per_txn_limit} />
          </Detail>
          {isZero(row.pending_settlements) ? null : (
            <Detail label="تسويات لم تُرحَّل">
              <Amount value={row.pending_settlements} />
            </Detail>
          )}
          <Detail label="آخر جرد">
            {row.last_counted_at ? <DateTimeText value={row.last_counted_at} /> : "لم تُجرد بعد"}
          </Detail>
        </dl>
        <div>
          <h3 className="pb-1 text-sm font-semibold text-text-secondary">البنود المسموحة</h3>
          <ul className="flex flex-col gap-1 text-sm">
            {row.allowed_items.map((item) => (
              <li key={item.id}>
                <Code>{item.code}</Code> {item.name}
              </li>
            ))}
          </ul>
        </div>
        <div className="flex flex-col gap-2 border-t border-border pt-4">
          <Link href={statementHref(row.id)} className={buttonClass("primary")}>
            كشف العهدة وأعمارها
          </Link>
          {data.can_count && row.is_active ? (
            <Link href={countsHref(row.id)} className={buttonClass("secondary")}>
              جرد مفاجئ
            </Link>
          ) : null}
          {data.can_manage ? (
            <>
              {row.is_active ? (
                <EditLimits
                  key={`${row.per_txn_limit}-${row.account.id}-${row.allowed_items.map((item) => item.id).join()}`}
                  row={row}
                  data={data}
                />
              ) : null}
              <ToggleCustodian row={row} />
            </>
          ) : null}
        </div>
      </div>
    </Card>
  )
}

function Decision({ row }: { row: PathDecision }) {
  return (
    <li className="flex flex-col items-start gap-1 py-3 text-sm">
      <span className="flex flex-wrap items-center gap-2">
        <span className="font-semibold">{row.chosen_path_label}</span>
        <RequestBadge status={row.status} label={row.status_label} />
      </span>
      {row.note ? <span>{row.note}</span> : null}
      <span className="text-text-muted">
        اختاره {row.decided_by} في <DateTimeText value={row.created_at} />
        {row.confirmed_by && row.confirmed_at ? (
          <>
            {" "}
            · بتّ فيه {row.confirmed_by} في <DateTimeText value={row.confirmed_at} />
          </>
        ) : null}
      </span>
    </li>
  )
}

const OTHER: Record<SettlementPath, [SettlementPath, string]> = {
  MEDIUM: ["FULL", "المسار الكامل"],
  FULL: ["MEDIUM", "المسار المتوسط"],
}

function ChoosePath({ path }: { path: CustodyPath }) {
  const [note, setNote] = React.useState("")
  const [next, label] = OTHER[path.current]
  const request = useCustodyMutation(() => custodyApi.requestPath(next, note.trim()))
  return (
    <ActionDialog
      trigger={`اختيار ${label}`}
      title={`تسوية العهد ب${label}`}
      description="لا يسري إلا بتأكيد العميد، وعلى ما يُرسل بعده من تسويات واستعاضات. ما أُرسل قبله يكمل بمساره."
      confirmLabel="إرسال للعميد"
      mutation={request}
      disabledReason={path.pending ? "اختيار سابق ينتظر تأكيد العميد." : null}
      onDone={() => setNote("")}
    >
      <Field label="السبب (اختياري)">
        {(props) => (
          <Textarea {...props} value={note} onChange={(event) => setNote(event.target.value)} />
        )}
      </Field>
    </ActionDialog>
  )
}

/** مسار التسوية والاستعاضة (القسم 11): يختاره الوكيل ويؤكده العميد. */
function PathCard({ canChoose }: { canChoose: boolean }) {
  const query = useCustodyPath()
  const path = query.data
  return (
    <Card
      title="مسار التسوية والاستعاضة"
      actions={canChoose && path ? <ChoosePath path={path} /> : null}
    >
      {!path ? (
        <QueryState query={query} />
      ) : (
        <div className="flex flex-col gap-2">
          <p className="text-sm">
            الساري الآن: <span className="font-bold">{path.current_label}</span>
          </p>
          {path.pending || path.history.length > 0 ? (
            <ul aria-label="قرارات المسار" className="flex flex-col divide-y divide-border">
              {path.pending ? <Decision row={path.pending} /> : null}
              {path.history.map((row) => (
                <Decision key={row.id} row={row} />
              ))}
            </ul>
          ) : null}
        </div>
      )}
    </Card>
  )
}

/** العهد (الشاشة 11، القالب ب): الأمناء وحدودهم وأرصدتهم، ومسار التسوية. */
export function CustodiansScreen() {
  const query = useCustodians()
  const data = query.data
  const [selected, setSelected] = React.useState<number | null>(null)
  const row = data?.custodians.find((custodian) => custodian.id === selected)
  return (
    <>
      <PageHeader
        title="العهد"
        description="أمناء العهد وحدودهم وما لم يُسوَّ. السقف لا يتغير إلا بصرف سند عهدة."
        actions={
          <>
            <ReportLink report="custody" />
            <Link href={countsHref()} className={buttonClass("secondary")}>
              سجل الجرد
            </Link>
            {data?.can_manage ? (
              <NewCustodian data={data} onCreated={(created) => setSelected(created.id)} />
            ) : null}
          </>
        }
      />
      <ListWithPanel
        list={
          <div className="flex flex-col gap-5">
            <Card>
              <DataTable
                caption="أمناء العهد"
                columns={columns}
                query={onePage(query, data?.custodians)}
                rowKey={(custodian) => custodian.id}
                selected={selected}
                onSelect={(custodian) => setSelected(custodian.id)}
                empty={{
                  title: "لا أمناء عهد بعد",
                  hint: "يسجّلهم حامل صلاحية ضبط حدود العهد، ثم تُصرف العهدة بسندها.",
                }}
              />
            </Card>
            <PathCard canChoose={data?.can_choose_path ?? false} />
          </div>
        }
        panel={row && data ? <CustodianPanel key={row.id} row={row} data={data} /> : null}
      />
    </>
  )
}
