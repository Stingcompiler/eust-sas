"use client"

import * as React from "react"

import type {
  EmployeeRef,
  FamilyStatus,
  PayrollColumn,
  PayrollGroup,
  PayrollPerson,
  StaffCategory,
  StructureChange,
} from "@/api/payroll"
import { Amount, Code, DateTimeText, MonthText } from "@/components/amount"
import { AttachmentLink } from "@/components/attachment"
import { useOfflineReason } from "@/components/shell/connection"
import { Button, buttonClass } from "@/components/ui/button"
import { DisabledReason } from "@/components/ui/feedback"
import { Field, Select } from "@/components/ui/field"
import { employeeCount } from "@/lib/format"

export const runHref = (id: number) => `/payroll/view/?id=${id}`
export const runPrintHref = (id: number) => `/payroll/print/?id=${id}`
export const insuranceHref = (id: number) => `/payroll/insurance/?id=${id}`
export const recordsHref = (month: string) => `/payroll/records/?month=${month}`

export const th = "px-3 py-2 text-start font-semibold whitespace-nowrap"
export const thEnd = "px-3 py-2 text-end font-semibold whitespace-nowrap"
export const td = "px-3 py-2"
export const tdEnd = "px-3 py-2 text-end"

/** مبلغ الموظف في عمود من أعمدة الكشف، كما جمعه الخادم. */
export const amountOf = (columns: PayrollColumn[], key: string) =>
  columns.find((column) => column.key === key)?.amount

/** التصنيفان بترتيب عرضهما (السؤال 293). */
export const CATEGORIES: { value: StaffCategory; label: string }[] = [
  { value: "STAFF", label: "موظف" },
  { value: "FACULTY", label: "هيئة تدريس" },
]

export const FAMILY: { value: FamilyStatus; label: string }[] = [
  { value: "SINGLE", label: "غير متزوج" },
  { value: "MARRIED", label: "متزوج" },
  { value: "PARENT", label: "متزوج وله أبناء" },
]

export type CategoryChoice = "ALL" | "" | StaffCategory

export function CategoryFilter({
  value,
  onChange,
}: {
  value: CategoryChoice
  onChange: (value: CategoryChoice) => void
}) {
  return (
    <div className="max-w-login">
      <Field label="التصنيف">
        {(props) => (
          <Select
            {...props}
            value={value}
            onChange={(event) => {
              const picked = event.target.value
              onChange(
                CATEGORIES.find((row) => row.value === picked)?.value ?? (picked ? "ALL" : "")
              )
            }}
          >
            <option value="ALL">الكل</option>
            {CATEGORIES.map((row) => (
              <option key={row.value} value={row.value}>
                {row.label}
              </option>
            ))}
            <option value="">غير مصنَّف</option>
          </Select>
        )}
      </Field>
    </div>
  )
}

/** موظفو الكشف في أقسامه: الخادم يرتبهم بترتيبها. قسم واحد لا يحتاج عنواناً ولا مجموعاً. */
export function sectionsOf(run: { groups: PayrollGroup[]; employees: PayrollPerson[] }) {
  let start = 0
  return run.groups.map((group) => {
    const people = run.employees.slice(start, start + group.employees)
    start += group.employees
    return { group, people, titled: run.groups.length > 1 }
  })
}

/** عنوان قسم في جدول الكشف. */
export function SectionHead({ label, span }: { label: string; span: number }) {
  return (
    <tr className="break-after-avoid border-b border-border bg-surface-alt">
      <th scope="rowgroup" colSpan={span} className={`${td} text-start font-bold`}>
        {label}
      </th>
    </tr>
  )
}

/** الموظف باسمه ورقمه الوظيفي، ومعهما درجته إن مُرّرت. */
export function EmployeeName({ employee, grade }: { employee: EmployeeRef; grade?: string }) {
  return (
    <span className="flex flex-col">
      <span className="font-semibold">{employee.name}</span>
      <span className="self-start text-text-muted">
        <Code>{employee.staff_no}</Code>
        {grade ? <> · {grade}</> : null}
      </span>
    </span>
  )
}

/** تنزيل ملف من الخادم. معطَّل بسببه عند الانقطاع: لا نسخة محفوظة في الجهاز (R68). */
export function DownloadLink({ href, children }: { href: string; children: React.ReactNode }) {
  const offline = useOfflineReason()
  if (offline) {
    return (
      <DisabledReason reason={offline}>
        <Button variant="secondary">{children}</Button>
      </DisabledReason>
    )
  }
  return (
    <a href={href} download className={buttonClass("secondary")}>
      {children}
    </a>
  )
}

/** بنود المرتب تحت اسم صاحبه، تُفتح عند الحاجة: مجاميعها في أعمدة الجدول. */
export function PayLines({
  lines,
}: {
  lines: { component: { id: number; name: string }; amount: string; before?: string }[]
}) {
  if (lines.length === 0) return null
  return (
    <details className="mt-1 font-regular">
      <summary className="w-fit cursor-pointer text-primary-strong underline underline-offset-2">
        البنود
      </summary>
      <ul className="mt-1 flex flex-col gap-1">
        {lines.map((line) => (
          <li key={line.component.id} className="flex flex-wrap justify-between gap-x-4">
            <span>{line.component.name}</span>
            <span>
              {line.before !== undefined && line.before !== line.amount ? (
                <span className="text-text-muted">
                  كان <Amount value={line.before} />{" "}
                </span>
              ) : null}
              <Amount value={line.amount} />
            </span>
          </li>
        ))}
      </ul>
    </details>
  )
}

/** أكثر من هذا يُطوى: قرار بدلات واحد قد يمس كل العاملين. */
const OPEN_LINES = 6

function ChangeLines({ change }: { change: StructureChange }) {
  const people = new Set(change.lines.map((line) => line.employee.id)).size
  if (people === 0) {
    return <p className="text-text-muted">لم يتغير به مرتب أحد: غيّر مبالغ درجات أو وظائف وحدها.</p>
  }
  const list = (
    <ul className="flex flex-col gap-1">
      {change.lines.map((line) => (
        <li
          key={`${line.employee.id}-${line.component.id}`}
          className="flex flex-wrap items-baseline justify-between gap-x-4"
        >
          <span>
            {line.employee.name} · {line.component.name}
          </span>
          <span className="text-text-secondary">
            من <Amount value={line.before} /> إلى{" "}
            <Amount value={line.after} className="font-semibold text-text" />
          </span>
        </li>
      ))}
    </ul>
  )
  if (change.lines.length <= OPEN_LINES) return list
  return (
    <details>
      <summary className="mb-2 w-fit cursor-pointer text-primary-strong underline underline-offset-2">
        تغيّر مرتب {employeeCount(people)}
      </summary>
      {list}
    </details>
  )
}

const CHANGE_SOURCES: Record<StructureChange["source"], string> = {
  PEOPLE: "قرار مرتبات أسماء",
  SCALE: "قرار الهيكل الراتبي",
  ALLOWANCES: "قرار بدلات",
}

/** قرارات غيّرت مرتبات: ما كان وما صار لكل موظف ومكوّن، بمستند القرار (R30). */
export function StructureChanges({ changes }: { changes: StructureChange[] }) {
  return (
    <ul className="flex flex-col divide-y divide-border text-sm">
      {changes.map((change) => (
        <li key={change.id} className="flex flex-col gap-2 py-3">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <span className="font-semibold">
              {CHANGE_SOURCES[change.source]} <Code>{change.decision_ref}</Code> · يسري من{" "}
              <MonthText value={change.effective_from} />
            </span>
            <AttachmentLink attachment={change.attachment} />
          </div>
          <p className="text-text-muted">
            {change.prepared_by ? <>أعدّه {change.prepared_by}، و</> : null}اعتمده{" "}
            {change.created_by} في <DateTimeText value={change.created_at} />
            {change.note ? <> · {change.note}</> : null}
          </p>
          <ChangeLines change={change} />
        </li>
      ))}
    </ul>
  )
}
