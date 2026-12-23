"use client"

import * as React from "react"
import Link from "next/link"

import { errorMessage, fieldErrors } from "@/api/client"
import {
  custodyApi,
  useCountPreview,
  useCustodians,
  useCustodyCounts,
  useCustodyMutation,
  type Custodians,
  type CustodyCount,
} from "@/api/custody"
import { ActionDialog } from "@/components/action-dialog"
import { Amount, DateTimeText } from "@/components/amount"
import { DataTable, TwoLine, type Column } from "@/components/data-table"
import { PageHeader } from "@/components/page"
import { QueryState } from "@/components/query-state"
import { AmountInput } from "@/components/typed-inputs"
import { buttonClass } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { InlineMessage } from "@/components/ui/feedback"
import { Field, Select, Textarea } from "@/components/ui/field"
import { ListWithPanel } from "@/features/access-shared"
import { useUnsaved } from "@/features/payroll/shared"
import { isZero, parseAmount, parseInteger } from "@/lib/format"
import { useDebounced } from "@/lib/use-debounced"
import { useQueryId } from "@/lib/use-query-id"

const PREVIEW_DELAY_MS = 400
const AMOUNT_HINT = "اكتب مبلغاً بأرقام وخانتين على الأكثر."

function Difference({ value }: { value: string }) {
  return (
    <Amount value={value} tone={isZero(value) ? undefined : "danger"} className="font-semibold" />
  )
}

const columns: Column<CustodyCount>[] = [
  {
    key: "custodian",
    header: "العهدة",
    cell: (row) => (
      <TwoLine title={row.custodian_name} sub={<DateTimeText value={row.counted_at} />} />
    ),
  },
  { key: "by", header: "جرده", cell: (row) => <TwoLine title={row.counted_by} sub={row.note} /> },
  {
    key: "cash",
    header: "النقد",
    align: "end",
    cell: (row) => <Amount value={row.cash_counted} />,
  },
  {
    key: "receipts",
    header: "الفواتير",
    align: "end",
    cell: (row) => <Amount value={row.receipts_total} />,
  },
  {
    key: "expected",
    header: "الرصيد",
    align: "end",
    cell: (row) => <Amount value={row.expected} />,
  },
  {
    key: "difference",
    header: "الفرق",
    align: "end",
    cell: (row) => <Difference value={row.difference} />,
  },
]

const EMPTY = { cash: "", receipts: "", note: "" }

/** جرد مفاجئ (القسم 11): النقد والفواتير غير المسوّاة مقابل رصيد الدفتر. الفرق من الخادم. */
function NewCount({ data, initial }: { data: Custodians; initial: number | null }) {
  const active = data.custodians.filter((row) => row.is_active)
  const [custodian, setCustodian] = React.useState(
    active.some((row) => row.id === initial) ? String(initial) : ""
  )
  const [draft, setDraft] = React.useState(EMPTY)
  const [done, setDone] = React.useState<string | null>(null)
  useUnsaved("custody-count", Boolean(draft.cash || draft.receipts || draft.note.trim()))
  const id = parseInteger(custodian)
  const cash = parseAmount(draft.cash)
  const receipts = parseAmount(draft.receipts)
  const body =
    id !== null && cash && receipts
      ? { custodian: id, cash_counted: cash, receipts_total: receipts }
      : null
  const text = body ? JSON.stringify(body) : null
  const settled = useDebounced(text, PREVIEW_DELAY_MS)
  const preview = useCountPreview(settled === text ? settled : null)
  const found = text !== null && settled === text ? preview.data : undefined
  const record = useCustodyMutation(
    () =>
      custodyApi.recordCount({
        custodian: id ?? 0,
        cash_counted: cash ?? "",
        receipts_total: receipts ?? "",
        note: draft.note.trim(),
      }),
    (count) => {
      setDone(`سُجّل جرد عهدة ${count.custodian_name}.`)
      setDraft(EMPTY)
    }
  )
  const errors = fieldErrors(record.error)
  const change = (patch: Partial<typeof EMPTY>) => {
    setDone(null)
    setDraft((old) => ({ ...old, ...patch }))
  }
  const typed = (value: string) => (value.trim() && !parseAmount(value) ? AMOUNT_HINT : undefined)
  const row = "flex items-baseline justify-between gap-3 text-sm"
  return (
    <Card title="جرد جديد">
      <form noValidate className="flex flex-col gap-4" onSubmit={(event) => event.preventDefault()}>
        <Field label="العهدة" error={errors.custodian?.[0]}>
          {(props) => (
            <Select
              {...props}
              value={custodian}
              onChange={(event) => {
                setDone(null)
                setCustodian(event.target.value)
              }}
            >
              <option value="">اختر الأمين</option>
              {active.map((option) => (
                <option key={option.id} value={option.id}>
                  {option.name}
                </option>
              ))}
            </Select>
          )}
        </Field>
        <Field label="النقد الموجود" error={errors.cash_counted?.[0] ?? typed(draft.cash)}>
          {(props) => (
            <AmountInput
              {...props}
              value={draft.cash}
              onChange={(value) => change({ cash: value })}
            />
          )}
        </Field>
        <Field
          label="الفواتير غير المسوّاة"
          error={errors.receipts_total?.[0] ?? typed(draft.receipts)}
          hint="ما صُرف بفاتورة ولم تُرحَّل تسويته. اكتب صفراً إن لم توجد."
        >
          {(props) => (
            <AmountInput
              {...props}
              value={draft.receipts}
              onChange={(value) => change({ receipts: value })}
            />
          )}
        </Field>
        {preview.error ? (
          <InlineMessage tone="danger">{errorMessage(preview.error)}</InlineMessage>
        ) : found ? (
          <dl
            aria-label="نتيجة الجرد"
            className="flex flex-col gap-2 rounded-md bg-surface-alt p-4"
          >
            <div className={row}>
              <dt className="text-text-secondary">رصيد العهدة في الدفتر</dt>
              <dd>
                <Amount value={found.expected} />
              </dd>
            </div>
            {isZero(found.pending_settlements) ? null : (
              <div className={row}>
                <dt className="text-text-secondary">منه تسويات لم تُرحَّل</dt>
                <dd>
                  <Amount value={found.pending_settlements} />
                </dd>
              </div>
            )}
            <div className={`${row} border-t border-border pt-2 font-bold`}>
              <dt>الفرق</dt>
              <dd>
                <Difference value={found.difference} />
              </dd>
            </div>
          </dl>
        ) : (
          <p className="text-sm text-text-muted">يظهر الفرق حين تكتب النقد والفواتير.</p>
        )}
        <Field
          label={found?.note_required ? "تفسير الفرق" : "ملاحظة (اختياري)"}
          error={errors.note?.[0]}
          hint={found?.note_required ? "الفرق لا يُسجَّل بلا تفسير." : undefined}
        >
          {(props) => (
            <Textarea
              {...props}
              maxLength={500}
              value={draft.note}
              onChange={(event) => change({ note: event.target.value })}
            />
          )}
        </Field>
        {done ? <InlineMessage tone="success">{done}</InlineMessage> : null}
        <div className="flex justify-end">
          <ActionDialog
            trigger="تسجيل الجرد"
            triggerVariant="primary"
            title="تسجيل الجرد"
            description={
              found ? (
                <>
                  الفرق <Amount value={found.difference} />. يُسجَّل باسمك ووقته، ولا يُعدَّل ولا يُحذف.
                </>
              ) : undefined
            }
            confirmLabel="تأكيد التسجيل"
            mutation={record}
            disabledReason={
              !found
                ? "أكمل العهدة والنقد والفواتير."
                : found.note_required && !draft.note.trim()
                  ? "اكتب تفسير الفرق."
                  : null
            }
          />
        </div>
      </form>
    </Card>
  )
}

/** الجرد المفاجئ وسجله (القسم 11). التسجيل للمراجع الداخلي، والسجل لكل من يقرأ العهد. */
export function CustodyCountsScreen() {
  const asked = useQueryId()
  const custodians = useCustodians()
  const [filter, setFilter] = React.useState("")
  const counts = useCustodyCounts(parseInteger(filter))
  const data = custodians.data
  return (
    <>
      <PageHeader
        title="جرد العهد"
        description="النقد الموجود والفواتير غير المسوّاة مقابل رصيد العهدة. السجل لا يُعدَّل."
        actions={
          <Link href="/custody/" className={buttonClass("quiet")}>
            كل العهد
          </Link>
        }
      />
      {!data ? (
        <Card>
          <QueryState query={custodians} />
        </Card>
      ) : (
        <ListWithPanel
          list={
            <Card title="سجل الجرد">
              <div className="mb-4 w-amount">
                <Field label="الأمين">
                  {(props) => (
                    <Select
                      {...props}
                      value={filter}
                      onChange={(event) => setFilter(event.target.value)}
                    >
                      <option value="">كل العهد</option>
                      {data.custodians.map((row) => (
                        <option key={row.id} value={row.id}>
                          {row.name}
                        </option>
                      ))}
                    </Select>
                  )}
                </Field>
              </div>
              <DataTable
                caption="سجل الجرد"
                columns={columns}
                query={counts}
                rowKey={(row) => row.id}
                empty={{
                  title: "لا جرد مسجّل",
                  hint: "يسجّله المراجع الداخلي حين يجرد عهدة فجأة.",
                }}
              />
            </Card>
          }
          panel={data.can_count ? <NewCount data={data} initial={asked} /> : null}
        />
      )}
    </>
  )
}
