"use client"

import * as React from "react"

import { useStructure, useStructureHistory, type Structure, type StructureRow } from "@/api/payroll"
import { Amount, Code, MonthText } from "@/components/amount"
import { rowsOf } from "@/components/data-table"
import { PageHeader } from "@/components/page"
import { QueryState } from "@/components/query-state"
import { Button } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { EmptyState, InlineMessage } from "@/components/ui/feedback"
import { PayRequests, PayState, SendPay } from "@/features/payroll/pay-requests"
import {
  CategoryFilter,
  EmployeeName,
  StructureChanges,
  td,
  tdEnd,
  th,
  thEnd,
  type CategoryChoice,
} from "@/features/payroll/shared"

const savedAmount = (row: StructureRow, component: number): string | null =>
  row.lines.find((line) => line.component.id === component)?.amount ?? null

function StructureTable({ structure }: { structure: Structure }) {
  const [category, setCategory] = React.useState<CategoryChoice>("ALL")
  if (structure.rows.length === 0) {
    return <EmptyState title="لا أسماء نشطة بعد">يسجّلها معدّ الرواتب في شاشة العاملين.</EmptyState>
  }
  const rows = structure.rows.filter((row) => category === "ALL" || row.category === category)
  return (
    <div className="flex flex-col gap-4">
      <CategoryFilter value={category} onChange={setCategory} />
      <div className="overflow-x-auto">
        <table className="w-full table-wide border-collapse text-sm">
          <caption className="sr-only">الهيكل الراتبي بالموظفين</caption>
          <thead>
            <tr className="bg-surface-alt text-text-muted">
              <th scope="col" className={th}>
                الموظف
              </th>
              <th scope="col" className={th}>
                الدرجة
              </th>
              {structure.components.map((component) => (
                <th key={component.id} scope="col" className={thEnd}>
                  {component.name}
                </th>
              ))}
              <th scope="col" className={thEnd}>
                المجموع الشهري
              </th>
              <th scope="col" className={th}>
                الموقف
              </th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr
                key={row.employee.id}
                className="border-b border-border transition-colors duration-hover hover:bg-row-hover"
              >
                <th scope="row" className={`${td} text-start font-regular`}>
                  <EmployeeName employee={row.employee} />
                </th>
                <td className={td}>
                  <span className="flex flex-col">
                    <span>{row.grade_name || "بلا درجة"}</span>
                    <span className="text-text-muted">
                      {row.category_label} · <Code>{row.salary_account}</Code>
                    </span>
                  </span>
                </td>
                {structure.components.map((component) => {
                  const saved = savedAmount(row, component.id)
                  return (
                    <td key={component.id} className={tdEnd}>
                      {saved ? (
                        <Amount value={saved} />
                      ) : (
                        <span className="text-text-muted">—</span>
                      )}
                    </td>
                  )
                })}
                <td className={`${tdEnd} font-semibold`}>
                  <Amount value={row.total} />
                </td>
                <td className={td}>
                  <PayState row={row} />
                </td>
              </tr>
            ))}
          </tbody>
          {/* مجموع الهيكل كله: لا يُعرض تحت قائمة مصفّاة. */}
          {category === "ALL" ? (
            <tfoot>
              <tr className="border-t-2 border-border-strong font-bold">
                <th
                  scope="row"
                  colSpan={2 + structure.components.length}
                  className={`${td} text-start font-bold`}
                >
                  مجموع الهيكل الشهري
                </th>
                <td className={tdEnd}>
                  <Amount value={structure.total} />
                </td>
                <td />
              </tr>
            </tfoot>
          ) : null}
        </table>
      </div>
    </div>
  )
}

function History() {
  const [open, setOpen] = React.useState(false)
  const query = useStructureHistory(open)
  const rows = rowsOf(query)
  return (
    <Card
      title="كل القرارات"
      actions={
        <Button variant="quiet" aria-expanded={open} onClick={() => setOpen(!open)}>
          {open ? "إخفاء" : "عرض"}
        </Button>
      }
    >
      {!open ? (
        <p className="text-sm text-text-muted">تاريخ الهيكل قراراً قراراً، من الأحدث.</p>
      ) : !query.data ? (
        <QueryState query={query} />
      ) : rows.length === 0 ? (
        <EmptyState title="لا قرارات بعد" />
      ) : (
        <div className="flex flex-col gap-3">
          <StructureChanges changes={rows} />
          {query.hasNextPage ? (
            <Button
              variant="secondary"
              className="self-center"
              loading={query.isFetchingNextPage}
              onClick={() => void query.fetchNextPage()}
            >
              عرض المزيد
            </Button>
          ) : null}
        </div>
      )}
    </Card>
  )
}

/**
 * الهيكل الراتبي (الشاشة 6، القالب و): ما ينتظر الوكيل، وما لم يُرسل، والساري هذا الشهر، وتاريخه كله.
 * المبالغ من الدرجات: يُرسلها معدّ الرواتب، ويعتمدها الوكيل أو يُرجعها (R30).
 */
export function StructureScreen() {
  const query = useStructure()
  const [sent, setSent] = React.useState(false)
  const structure = query.data
  if (!structure) {
    return (
      <>
        <PageHeader title="الهيكل الراتبي" />
        <Card>
          <QueryState query={query} />
        </Card>
      </>
    )
  }
  return (
    <div className="flex flex-1 flex-col">
      <PageHeader
        title="الهيكل الراتبي"
        description={
          <>
            الساري في <MonthText value={structure.month} />
            {structure.last_paid_month ? (
              <>
                {" "}
                · آخر كشف صُرف <MonthText value={structure.last_paid_month} />
              </>
            ) : null}
          </>
        }
      />
      <div className="flex flex-1 flex-col gap-5">
        {sent ? <InlineMessage tone="success">أُرسلت المرتبات إلى الوكيل.</InlineMessage> : null}
        <PayRequests structure={structure} />
        {structure.can_prepare ? (
          <SendPay structure={structure} onSent={() => setSent(true)} />
        ) : null}
        <Card title="المكوّنات الشهرية">
          <StructureTable structure={structure} />
        </Card>
        <Card title="تغييرات الهيكل منذ آخر كشف">
          {structure.changes.length > 0 ? (
            <StructureChanges changes={structure.changes} />
          ) : (
            <p className="text-sm text-text-muted">لم يتغير الهيكل منذ آخر كشف صُرف.</p>
          )}
        </Card>
        <History />
      </div>
    </div>
  )
}
