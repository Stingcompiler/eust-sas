"use client"

import * as React from "react"
import { ChevronDownIcon, ChevronLeftIcon } from "lucide-react"

import {
  payrollApi,
  usePayrollMutation,
  type PayrollItem,
  type PayrollPerson,
  type PayrollRun,
  type PayrollVariance,
} from "@/api/payroll"
import { fieldErrors } from "@/api/client"
import { ActionDialog } from "@/components/action-dialog"
import { Amount, Code } from "@/components/amount"
import { AttachmentLink } from "@/components/attachment"
import { AmountInput } from "@/components/typed-inputs"
import { StatusBadge } from "@/components/ui/feedback"
import { Field } from "@/components/ui/field"
import {
  amountOf,
  EmployeeName,
  SectionHead,
  sectionsOf,
  td,
  tdEnd,
  th,
  thEnd,
} from "@/features/payroll/shared"
import { asMoney, formatMoney, isZero, parseAmount } from "@/lib/format"
import { cn } from "@/lib/utils"

function EditItem({
  run,
  person,
  item,
  id,
}: {
  run: number
  person: PayrollPerson
  item: PayrollItem
  id: number
}) {
  const [amount, setAmount] = React.useState(formatMoney(asMoney(item.amount)))
  const parsed = parseAmount(amount)
  const save = usePayrollMutation(() => payrollApi.updateItem(run, id, parsed ?? ""))
  return (
    <ActionDialog
      trigger="تعديل"
      triggerFor={`${item.label}: ${person.employee.name}`}
      triggerVariant="quiet"
      title={`${item.label}: ${person.employee.name}`}
      description="تعديل بلا سجل يظهر فرقاً غير مفسَّر، ويمنع موافقة المراجع الداخلي. الغياب والإضافي والتسوية تُسجَّل في سجلات الشهر."
      confirmLabel="حفظ المبلغ"
      mutation={save}
      canSubmit={parsed !== null}
    >
      <Field
        label="المبلغ في الكشف"
        error={
          fieldErrors(save.error).amount?.[0] ??
          (amount.trim() && !parsed ? "اكتب مبلغاً بأرقام وخانتين على الأكثر." : undefined)
        }
      >
        {(props) => <AmountInput {...props} value={amount} onChange={setAmount} />}
      </Field>
    </ActionDialog>
  )
}

const KIND_TITLES: [PayrollItem["kind"], string][] = [
  ["EARNING", "الاستحقاق"],
  ["DEDUCTION", "الاستقطاعات"],
  ["EMPLOYER", "على الكلية"],
]

function Items({ run, person }: { run: PayrollRun; person: PayrollPerson }) {
  return (
    <div className="flex flex-col gap-4">
      {KIND_TITLES.map(([kind, title]) => {
        const items = person.items.filter((item) => item.kind === kind)
        if (items.length === 0) return null
        return (
          <section key={kind} aria-label={title}>
            <h4 className="pb-1 font-semibold text-text-secondary">{title}</h4>
            <ul className="flex flex-col divide-y divide-border">
              {items.map((item, index) => (
                <li
                  key={item.id ?? `rule-${index}`}
                  className="flex flex-wrap items-center justify-between gap-x-4 py-1"
                >
                  <span className="min-w-0">
                    {item.label} <Code className="text-text-muted">{item.account}</Code>
                    {item.reason ? <span className="block">{item.reason}</span> : null}
                    <span className="block text-text-muted">
                      {item.source_label}
                      {item.base ? (
                        <>
                          {" "}
                          · الوعاء <Amount value={item.base} />
                        </>
                      ) : null}
                      {item.edited && item.generated_amount ? (
                        <>
                          {" "}
                          · عُدّل من <Amount value={item.generated_amount} />
                        </>
                      ) : null}
                    </span>
                    {item.attachment ? <AttachmentLink attachment={item.attachment} /> : null}
                  </span>
                  <span className="flex items-center gap-2">
                    <Amount
                      value={item.amount}
                      tone={item.amount.startsWith("-") ? "danger" : undefined}
                      className="font-semibold"
                    />
                    {run.can_edit && item.editable && item.id !== null ? (
                      <EditItem
                        key={item.amount}
                        run={run.id}
                        person={person}
                        item={item}
                        id={item.id}
                      />
                    ) : null}
                  </span>
                </li>
              ))}
            </ul>
          </section>
        )
      })}
    </div>
  )
}

/** معادلة مستوى واحد (القسم 10.3): من أين بدأ، وكل فرق بمصدره، وإلى أين انتهى. */
function Equation({
  title,
  from,
  to,
  rows,
}: {
  title: string
  from: [string, string]
  to: [string, string]
  rows: PayrollVariance[]
}) {
  const line = "flex items-baseline justify-between gap-4 py-1"
  return (
    <section aria-label={title}>
      <h4 className="pb-1 font-semibold text-text-secondary">{title}</h4>
      <dl>
        <div className={line}>
          <dt>{from[0]}</dt>
          <dd>
            <Amount value={from[1]} />
          </dd>
        </div>
        {rows.map((row, index) => (
          <div
            key={index}
            className={cn(
              line,
              !row.explained && "rounded-md bg-danger-soft px-2 font-semibold text-danger-strong"
            )}
          >
            <dt>
              {row.explained ? null : <span aria-hidden="true">! </span>}
              {row.name || row.kind_label}
              {row.explained && row.source_label ? (
                <span className="text-text-muted"> · {row.source_label}</span>
              ) : null}
            </dt>
            <dd>
              <Amount value={row.amount} />
            </dd>
          </div>
        ))}
        <div className={cn(line, "border-t border-border-strong font-bold")}>
          <dt>{to[0]}</dt>
          <dd>
            <Amount value={to[1]} />
          </dd>
        </div>
      </dl>
    </section>
  )
}

function PersonDetail({ run, person }: { run: PayrollRun; person: PayrollPerson }) {
  return (
    <div className="grid gap-6 p-4 xl:grid-cols-2">
      <Items run={run} person={person} />
      <div className="flex flex-col gap-4">
        <Equation
          title="الإجمالي مقابل الهيكل"
          from={["إجمالي الهيكل", person.structure_total]}
          to={["إجمالي الكشف", person.gross]}
          rows={person.variances.filter((row) => row.level === "GROSS")}
        />
        <Equation
          title="الصافي مقابل الإجمالي"
          from={["إجمالي الكشف", person.gross]}
          to={["الصافي", person.net]}
          rows={person.variances.filter((row) => row.level === "NET")}
        />
      </div>
    </div>
  )
}

/** غير المفسَّر بمستواه ومبلغه. تعديلان متعادلان مجموعهما صفر، ويبقيان بلا تفسير. */
function MatchState({ person }: { person: PayrollPerson }) {
  if (!person.has_unexplained) return <StatusBadge tone="success">مطابق</StatusBadge>
  const levels: [string, string][] = [
    ["الإجمالي", person.unexplained_gross],
    ["الصافي", person.unexplained_net],
  ]
  return (
    <span className="flex flex-col items-start gap-1">
      <StatusBadge tone="danger">فرق غير مفسَّر</StatusBadge>
      {levels
        .filter(([, amount]) => !isZero(amount))
        .map(([label, amount]) => (
          <span key={label} className="text-danger dark:text-danger-strong">
            في {label} <Amount value={amount} />
          </span>
        ))}
    </span>
  )
}

/**
 * مطابقة الكشف لكل موظف (R29، القسم 10.3). الصف يُفتح على بنوده ومعادلتيه، ومن فيه فرق غير مفسَّر
 * يبدأ مفتوحاً.
 */
export function MatchingTable({ run }: { run: PayrollRun }) {
  const [open, setOpen] = React.useState<ReadonlySet<number>>(
    () => new Set(run.employees.filter((row) => row.has_unexplained).map((row) => row.employee.id))
  )
  const toggle = (id: number) =>
    setOpen((old) => {
      const next = new Set(old)
      if (!next.delete(id)) next.add(id)
      return next
    })
  return (
    <div className="overflow-x-auto">
      <table className="w-full table-wide border-collapse text-sm">
        <caption className="sr-only">مطابقة الكشف بالموظفين</caption>
        <thead>
          <tr className="bg-surface-alt text-text-muted">
            <th scope="col" className={th}>
              الموظف
            </th>
            <th scope="col" className={thEnd}>
              الهيكل
            </th>
            <th scope="col" className={thEnd}>
              الإجمالي
            </th>
            <th scope="col" className={thEnd}>
              الاستقطاعات
            </th>
            <th scope="col" className={thEnd}>
              الصافي
            </th>
            <th scope="col" className={th}>
              المطابقة
            </th>
          </tr>
        </thead>
        {sectionsOf(run).map(({ group, people, titled }) => (
          <tbody key={group.category}>
            {titled ? <SectionHead label={group.label} span={6} /> : null}
            {people.map((person) => {
              const shown = open.has(person.employee.id)
              const Chevron = shown ? ChevronDownIcon : ChevronLeftIcon
              return (
                <React.Fragment key={person.employee.id}>
                  <tr
                    className={cn(
                      "border-b border-border transition-colors duration-hover",
                      shown ? "bg-row-selected" : "hover:bg-row-hover"
                    )}
                  >
                    <th
                      scope="row"
                      className={cn(td, "text-start font-regular", shown && "row-marker")}
                    >
                      <button
                        type="button"
                        aria-expanded={shown}
                        onClick={() => toggle(person.employee.id)}
                        className="flex items-start gap-2 text-start text-primary-strong underline-offset-2 hover:underline"
                      >
                        <Chevron aria-hidden="true" className="mt-1 size-icon-inline shrink-0" />
                        <EmployeeName employee={person.employee} grade={person.grade_name} />
                      </button>
                    </th>
                    <td className={tdEnd}>
                      <Amount value={person.structure_total} />
                    </td>
                    <td className={tdEnd}>
                      <Amount value={person.gross} />
                    </td>
                    <td className={tdEnd}>
                      <Amount value={person.deductions} tone="secondary" />
                    </td>
                    <td className={cn(tdEnd, "font-semibold")}>
                      <Amount
                        value={person.net}
                        tone={person.net.startsWith("-") ? "danger" : undefined}
                      />
                    </td>
                    <td className={td}>
                      <MatchState person={person} />
                    </td>
                  </tr>
                  {shown ? (
                    <tr className="border-b border-border">
                      <td colSpan={6}>
                        <PersonDetail run={run} person={person} />
                      </td>
                    </tr>
                  ) : null}
                </React.Fragment>
              )
            })}
            {titled ? (
              <tr className="border-b border-border-strong font-semibold">
                <th scope="row" className={cn(td, "text-start")}>
                  {group.total_label}
                </th>
                {[
                  group.totals.structure,
                  group.totals.gross,
                  group.totals.deductions,
                  group.totals.net,
                ].map((value, index) => (
                  <td key={index} className={tdEnd}>
                    <Amount value={value} />
                  </td>
                ))}
                <td />
              </tr>
            ) : null}
          </tbody>
        ))}
        <tfoot>
          <tr className="border-t-2 border-border-strong font-bold">
            <th scope="row" className={cn(td, "text-start")}>
              المجموع
            </th>
            {[run.totals.structure, run.totals.gross, run.totals.deductions, run.totals.net].map(
              (value, index) => (
                <td key={index} className={tdEnd}>
                  <Amount value={value} />
                </td>
              )
            )}
            <td />
          </tr>
        </tfoot>
      </table>
    </div>
  )
}

/** ما يُخصم من كل موظف بنوعه: عمود لكل استقطاع كما جمعه الخادم، ومجموعه يساوي عمود المطابقة. */
export function DeductionsTable({ run }: { run: PayrollRun }) {
  const columns = run.deduction_columns
  if (columns.length === 0)
    return <p className="text-sm text-text-muted">لا استقطاع على أحد في هذا الكشف.</p>
  const absent = run.employees.some((person) =>
    person.items.some((item) => item.source_type === "ABSENCE")
  )
  return (
    <>
      <div className="overflow-x-auto">
        <table className="w-full table-wide border-collapse text-sm">
          <caption className="sr-only">استقطاعات الكشف بالموظفين</caption>
          <thead>
            <tr className="bg-surface-alt text-text-muted">
              <th scope="col" className={th}>
                الموظف
              </th>
              {columns.map((column) => (
                <th key={column.key} scope="col" className="px-3 py-2 text-end font-semibold">
                  {column.label}
                </th>
              ))}
              <th scope="col" className={thEnd}>
                مجموع الاستقطاعات
              </th>
            </tr>
          </thead>
          {sectionsOf(run).map(({ group, people, titled }) => (
            <tbody key={group.category}>
              {titled ? <SectionHead label={group.label} span={columns.length + 2} /> : null}
              {people.map((person) => (
                <tr key={person.employee.id} className="border-b border-border">
                  <th scope="row" className={cn(td, "text-start font-regular")}>
                    <EmployeeName employee={person.employee} grade={person.grade_name} />
                  </th>
                  {columns.map((column) => {
                    const amount = amountOf(person.deductions_by_kind, column.key)
                    return (
                      <td key={column.key} className={tdEnd}>
                        {amount === undefined ? (
                          <span className="text-text-muted">—</span>
                        ) : (
                          <Amount value={amount} />
                        )}
                      </td>
                    )
                  })}
                  <td className={cn(tdEnd, "font-semibold")}>
                    <Amount value={person.deductions} />
                  </td>
                </tr>
              ))}
              {titled ? (
                <tr className="border-b border-border-strong font-semibold">
                  <th scope="row" className={cn(td, "text-start")}>
                    {group.total_label}
                  </th>
                  {columns.map((column) => (
                    <td key={column.key} className={tdEnd}>
                      <Amount value={amountOf(group.deduction_columns, column.key) ?? "0.00"} />
                    </td>
                  ))}
                  <td className={tdEnd}>
                    <Amount value={group.totals.deductions} />
                  </td>
                </tr>
              ) : null}
            </tbody>
          ))}
          <tfoot>
            <tr className="border-t-2 border-border-strong font-bold">
              <th scope="row" className={cn(td, "text-start")}>
                المجموع
              </th>
              {columns.map((column) => (
                <td key={column.key} className={tdEnd}>
                  <Amount value={column.amount} />
                </td>
              ))}
              <td className={tdEnd}>
                <Amount value={run.totals.deductions} />
              </td>
            </tr>
          </tfoot>
        </table>
      </div>
      {absent ? (
        <p className="pt-3 text-sm text-text-muted">
          الغياب ليس في هذا الجدول: ينقص إجمالي الموظف قبل الاستقطاع. افتح اسمه في المطابقة لتراه.
        </p>
      ) : null}
    </>
  )
}
