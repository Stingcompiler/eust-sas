"use client"

import * as React from "react"

import { ApiError, errorMessage, fieldErrors } from "@/api/client"
import {
  payrollApi,
  useEmployees,
  usePayrollMutation,
  type Employee,
  type Employees,
} from "@/api/payroll"
import { ActionDialog } from "@/components/action-dialog"
import { Code, DateText } from "@/components/amount"
import { DataTable, onePage, type Column } from "@/components/data-table"
import { PageHeader } from "@/components/page"
import { useOfflineReason } from "@/components/shell/connection"
import { DateInput } from "@/components/typed-inputs"
import { Button } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import type { Option } from "@/components/ui/combobox"
import { DisabledReason, InlineMessage, StatusBadge } from "@/components/ui/feedback"
import { Checkbox, Field, Input, Select } from "@/components/ui/field"
import { Detail, ListWithPanel } from "@/features/access-shared"
import { EmployeeName } from "@/features/payroll/shared"
import { PayeePicker } from "@/features/vouchers/line-table"
import { formatDate, parseDate, parseInteger } from "@/lib/format"
import { useDebounced } from "@/lib/use-debounced"

const SEARCH_DELAY_MS = 250

type Draft = { staff_no: string; grade: string; hired: string; account: string }

const accountName = (account: { code: string; name: string }) =>
  `\u2066${account.code}\u2069 ${account.name}`

function EmployeeFields({
  draft,
  accounts,
  errors,
  onChange,
}: {
  draft: Draft
  accounts: Employees["salary_accounts"]
  errors: Record<string, string[]>
  onChange: (patch: Partial<Draft>) => void
}) {
  const badDate = draft.hired.trim() !== "" && !parseDate(draft.hired)
  return (
    <>
      <Field label="الرقم الوظيفي" error={errors.staff_no?.[0]}>
        {(props) => (
          <Input
            {...props}
            required
            dir="ltr"
            maxLength={32}
            value={draft.staff_no}
            onChange={(event) => onChange({ staff_no: event.target.value })}
          />
        )}
      </Field>
      <Field label="الدرجة (اختياري)" error={errors.grade?.[0]}>
        {(props) => (
          <Input
            {...props}
            maxLength={100}
            value={draft.grade}
            onChange={(event) => onChange({ grade: event.target.value })}
          />
        )}
      </Field>
      <Field
        label="تاريخ التعيين"
        error={errors.hire_date?.[0] ?? (badDate ? "اكتب التاريخ بصيغة يوم/شهر/سنة." : undefined)}
      >
        {(props) => (
          <DateInput
            {...props}
            required
            value={draft.hired}
            onChange={(hired) => onChange({ hired })}
          />
        )}
      </Field>
      <Field
        label="حساب المرتب"
        error={errors.salary_account?.[0]}
        hint="يحدد بند الموازنة الذي يُخصم منه المرتب الأساسي."
      >
        {(props) => (
          <Select
            {...props}
            value={draft.account}
            onChange={(event) => onChange({ account: event.target.value })}
          >
            {accounts.map((account) => (
              <option key={account.id} value={account.id}>
                {accountName(account)}
              </option>
            ))}
          </Select>
        )}
      </Field>
    </>
  )
}

const bodyOf = (draft: Draft) => ({
  staff_no: draft.staff_no.trim(),
  grade: draft.grade.trim(),
  hire_date: parseDate(draft.hired) ?? "",
  salary_account: parseInteger(draft.account),
})

function similarNames(error: unknown): { id: number; name: string }[] {
  if (!(error instanceof ApiError) || error.code !== "PAYEE_SIMILAR") return []
  return (error.details.similar as { id: number; name: string }[] | undefined) ?? []
}

/** موظف جديد: من مستفيد مسجَّل، أو باسم يُسجَّل مستفيداً معه. */
function AddEmployee({ accounts }: { accounts: Employees["salary_accounts"] }) {
  const empty: Draft = {
    staff_no: "",
    grade: "",
    hired: "",
    account: String(accounts[0]?.id ?? ""),
  }
  const [draft, setDraft] = React.useState(empty)
  const [payee, setPayee] = React.useState<Option | null>(null)
  const [name, setName] = React.useState("")
  const [different, setDifferent] = React.useState(false)
  const create = usePayrollMutation(() =>
    payrollApi.createEmployee({
      ...bodyOf(draft),
      payee: payee?.id ?? null,
      name: payee ? "" : name.trim(),
      confirm_similar: different,
    })
  )
  const similar = similarNames(create.error)
  const errors = fieldErrors(create.error)
  const pick = (person: Option | null) => {
    create.reset()
    setDifferent(false)
    setPayee(person)
    if (person) setName("")
  }
  return (
    <ActionDialog
      trigger="موظف جديد"
      triggerVariant="primary"
      title="موظف جديد"
      description="بياناته الوظيفية بلا مرتب. الهيكل الراتبي يُدخله وكيل الكلية بقرار مرفق."
      confirmLabel="إضافة الموظف"
      mutation={create}
      canSubmit={
        (payee !== null || name.trim() !== "") &&
        draft.staff_no.trim() !== "" &&
        parseDate(draft.hired) !== null &&
        (similar.length === 0 || different)
      }
      onDone={() => {
        setDraft(empty)
        pick(null)
        setName("")
      }}
    >
      <Field
        label="الاسم"
        error={errors.payee?.[0] ?? errors.name?.[0]}
        hint={
          name.trim() && !payee
            ? "اسم غير مسجَّل: يُضاف إلى المستفيدين مع الموظف."
            : "اختره من المستفيدين إن سبق تسجيله، أو اكتب اسمه كاملاً."
        }
      >
        {(props) => (
          <PayeePicker
            {...props}
            value={payee}
            onChange={pick}
            onUnresolved={(text) => {
              create.reset()
              setDifferent(false)
              setName(text)
            }}
            kinds={[]}
          />
        )}
      </Field>
      <EmployeeFields
        draft={draft}
        accounts={accounts}
        errors={errors}
        onChange={(patch) => {
          // رفض الاسم المتشابه يبقى معروضاً حتى يُبت فيه.
          if (similar.length === 0) create.reset()
          setDraft((old) => ({ ...old, ...patch }))
        }}
      />
      {similar.length > 0 ? (
        <div className="flex flex-col gap-2 text-sm">
          <p className="font-semibold">أسماء متشابهة في السجل:</p>
          <ul className="flex flex-col gap-1">
            {similar.map((person) => (
              <li key={person.id}>
                <button
                  type="button"
                  className="font-semibold text-primary-strong underline underline-offset-2"
                  onClick={() => pick(person)}
                >
                  {person.name}
                </button>
              </li>
            ))}
          </ul>
          <Checkbox
            label="ليس أياً من هؤلاء، هذا شخص آخر"
            checked={different}
            onChange={(event) => setDifferent(event.target.checked)}
          />
        </div>
      ) : null}
    </ActionDialog>
  )
}

function EditEmployee({
  employee,
  accounts,
}: {
  employee: Employee
  accounts: Employees["salary_accounts"]
}) {
  const offline = useOfflineReason()
  const [draft, setDraft] = React.useState<Draft>({
    staff_no: employee.staff_no,
    grade: employee.grade,
    hired: formatDate(employee.hire_date),
    account: String(employee.salary_account.id),
  })
  const [active, setActive] = React.useState(employee.is_active)
  const save = usePayrollMutation(() =>
    payrollApi.updateEmployee(employee.id, { ...bodyOf(draft), is_active: active })
  )
  return (
    <form
      noValidate
      className="flex flex-col gap-4"
      onSubmit={(event) => {
        event.preventDefault()
        save.mutate(undefined)
      }}
    >
      <EmployeeFields
        draft={draft}
        accounts={accounts}
        errors={fieldErrors(save.error)}
        onChange={(patch) => {
          save.reset()
          setDraft((old) => ({ ...old, ...patch }))
        }}
      />
      <Checkbox
        label="نشط: يدخل كشف المرتبات"
        checked={active}
        onChange={(event) => {
          save.reset()
          setActive(event.target.checked)
        }}
      />
      {save.error ? <InlineMessage tone="danger">{errorMessage(save.error)}</InlineMessage> : null}
      {save.isSuccess ? <InlineMessage tone="success">حُفظ التعديل.</InlineMessage> : null}
      <div className="flex justify-end">
        <DisabledReason reason={offline}>
          <Button
            type="submit"
            loading={save.isPending}
            disabled={draft.staff_no.trim() === "" || parseDate(draft.hired) === null}
          >
            حفظ التعديل
          </Button>
        </DisabledReason>
      </div>
    </form>
  )
}

const columns: Column<Employee>[] = [
  { key: "name", header: "الموظف", cell: (row) => <EmployeeName employee={row} /> },
  { key: "grade", header: "الدرجة", cell: (row) => row.grade },
  { key: "hired", header: "تاريخ التعيين", cell: (row) => <DateText value={row.hire_date} /> },
  {
    key: "account",
    header: "حساب المرتب",
    cell: (row) => (
      <>
        <Code>{row.salary_account.code}</Code> {row.salary_account.name}
      </>
    ),
  },
  {
    key: "state",
    header: "الحالة",
    cell: (row) => (
      <StatusBadge tone={row.is_active ? "success" : "neutral"}>
        {row.is_active ? "نشط" : "معطَّل"}
      </StatusBadge>
    ),
  },
]

/** سجل الموظفين بلا مرتباتهم (الشاشة 6، القالب و). */
export function EmployeesScreen() {
  const [search, setSearch] = React.useState("")
  const text = useDebounced(search, SEARCH_DELAY_MS)
  const query = useEmployees(text)
  const [selected, setSelected] = React.useState<number | null>(null)
  const current = query.data?.rows.find((row) => row.id === selected) ?? null
  const edits = query.data?.can_edit ?? false
  const accounts = query.data?.salary_accounts ?? []
  return (
    <>
      <PageHeader
        title="الموظفون"
        description="من يدخلون كشف المرتبات. مرتباتهم في الهيكل الراتبي."
        actions={edits ? <AddEmployee accounts={accounts} /> : null}
      />
      <ListWithPanel
        list={
          <Card>
            <div className="mb-4 max-w-login">
              <Field label="بحث بالاسم أو الرقم الوظيفي">
                {(props) => (
                  <Input
                    {...props}
                    type="search"
                    value={search}
                    onChange={(event) => setSearch(event.target.value)}
                  />
                )}
              </Field>
            </div>
            <DataTable
              caption="الموظفون"
              columns={columns}
              query={onePage(query, query.data?.rows)}
              rowKey={(row) => row.id}
              selected={selected}
              onSelect={(row) => setSelected(row.id)}
              empty={
                text.trim()
                  ? { title: "لا موظف بهذا الاسم", hint: "جرّب جزءاً من الاسم." }
                  : { title: "لا موظفين بعد", hint: "يضيفهم معدّ الرواتب قبل أول كشف." }
              }
            />
          </Card>
        }
        panel={
          current ? (
            <Card key={current.id} title={current.name}>
              {edits ? (
                <EditEmployee employee={current} accounts={accounts} />
              ) : (
                <dl className="flex flex-col gap-4">
                  <Detail label="الرقم الوظيفي">
                    <Code>{current.staff_no}</Code>
                  </Detail>
                  {current.grade ? <Detail label="الدرجة">{current.grade}</Detail> : null}
                  <Detail label="تاريخ التعيين">
                    <DateText value={current.hire_date} />
                  </Detail>
                  <Detail label="حساب المرتب">
                    <Code>{current.salary_account.code}</Code> {current.salary_account.name}
                  </Detail>
                </dl>
              )}
            </Card>
          ) : null
        }
      />
    </>
  )
}
