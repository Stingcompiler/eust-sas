"use client"

import * as React from "react"

import { ApiError, errorMessage, fieldErrors } from "@/api/client"
import {
  payrollApi,
  useEmployees,
  usePayHistory,
  usePayrollMutation,
  usePeoplePay,
  type Employee,
  type Employees,
  type FamilyStatus,
  type PersonPay,
  type GradeOption,
  type PositionOption,
  type StaffCategory,
} from "@/api/payroll"
import { ActionDialog } from "@/components/action-dialog"
import { Amount, Code, DateText, MonthText } from "@/components/amount"
import { DataTable, onePage, TwoLine, type Column } from "@/components/data-table"
import { PageHeader } from "@/components/page"
import { useOfflineReason } from "@/components/shell/connection"
import { DateInput } from "@/components/typed-inputs"
import { Button } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import type { Option } from "@/components/ui/combobox"
import { DisabledReason, InlineMessage, StatusBadge } from "@/components/ui/feedback"
import { Checkbox, Field, Input, Select } from "@/components/ui/field"
import { Detail, ListWithPanel } from "@/features/access-shared"
import { HistoryCard } from "@/features/payroll/history-card"
import { PayRequests, PayState, SendPay } from "@/features/payroll/pay-requests"
import {
  CATEGORIES,
  CategoryFilter,
  EmployeeName,
  FAMILY,
  PayLines,
  StructureChanges,
  type CategoryChoice,
} from "@/features/payroll/shared"
import { PayeePicker } from "@/features/vouchers/line-table"
import { formatDate, parseDate, parseInteger } from "@/lib/format"
import { useDebounced } from "@/lib/use-debounced"

const SEARCH_DELAY_MS = 250

type Draft = {
  staff_no: string
  category: "" | StaffCategory
  grade: string
  family: "" | FamilyStatus
  position: string
  hired: string
  account: string
}

const accountName = (account: { code: string; name: string }) =>
  `\u2066${account.code}\u2069 ${account.name}`

function EmployeeFields({
  draft,
  accounts,
  grades,
  positions,
  errors,
  onChange,
}: {
  draft: Draft
  accounts: Employees["salary_accounts"]
  grades: GradeOption[]
  positions: PositionOption[]
  errors: Record<string, string[]>
  onChange: (patch: Partial<Draft>) => void
}) {
  // المعطَّلة تبقى لمن هي درجته وحده.
  const options = grades.filter(
    (row) => row.category === draft.category && (row.is_active || String(row.id) === draft.grade)
  )
  const held = positions.filter((row) => row.is_active || String(row.id) === draft.position)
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
      <Field label="التصنيف" error={errors.category?.[0]}>
        {(props) => (
          <Select
            {...props}
            required
            value={draft.category}
            onChange={(event) =>
              onChange({
                category: CATEGORIES.find((row) => row.value === event.target.value)?.value ?? "",
                grade: "",
              })
            }
          >
            <option value="">اختر التصنيف</option>
            {CATEGORIES.map((row) => (
              <option key={row.value} value={row.value}>
                {row.label}
              </option>
            ))}
          </Select>
        )}
      </Field>
      <Field
        label="الدرجة"
        error={errors.grade?.[0]}
        hint={
          draft.category === ""
            ? "اختر التصنيف أولاً، فتظهر درجاته."
            : options.length === 0
              ? "لا درجات لهذا التصنيف بعد. أضفها من شاشة الدرجات."
              : "منها مرتبه الشهري، ولا يسري حتى يعتمده المدير المالي."
        }
      >
        {(props) => (
          <Select
            {...props}
            required
            disabled={options.length === 0}
            value={draft.grade}
            onChange={(event) => onChange({ grade: event.target.value })}
          >
            <option value="">اختر الدرجة</option>
            {options.map((row) => (
              <option key={row.id} value={row.id}>
                {row.name}
              </option>
            ))}
          </Select>
        )}
      </Field>
      <Field
        label="الحالة الاجتماعية"
        error={errors.family_status?.[0]}
        hint="منها علاوتا الزواج والأبناء والبديل النقدي."
      >
        {(props) => (
          <Select
            {...props}
            required
            value={draft.family}
            onChange={(event) =>
              onChange({
                family: FAMILY.find((row) => row.value === event.target.value)?.value ?? "",
              })
            }
          >
            <option value="">اختر الحالة</option>
            {FAMILY.map((row) => (
              <option key={row.value} value={row.value}>
                {row.label}
              </option>
            ))}
          </Select>
        )}
      </Field>
      {held.length > 0 ? (
        <Field
          label="الوظيفة الإدارية"
          error={errors.admin_position?.[0]}
          hint="لمن يشغلها بدل أعباء شهري."
        >
          {(props) => (
            <Select
              {...props}
              value={draft.position}
              onChange={(event) => onChange({ position: event.target.value })}
            >
              <option value="">بلا وظيفة إدارية</option>
              {held.map((row) => (
                <option key={row.id} value={row.id}>
                  {row.name}
                </option>
              ))}
            </Select>
          )}
        </Field>
      ) : null}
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
  grade: parseInteger(draft.grade),
  // الزر معطَّل حتى تُختار الحالة.
  family_status: draft.family || ("SINGLE" as const),
  admin_position: parseInteger(draft.position),
  hire_date: parseDate(draft.hired) ?? "",
  salary_account: parseInteger(draft.account),
})

function similarNames(error: unknown): { id: number; name: string }[] {
  if (!(error instanceof ApiError) || error.code !== "PAYEE_SIMILAR") return []
  return (error.details.similar as { id: number; name: string }[] | undefined) ?? []
}

/** موظف جديد: من مستفيد مسجَّل، أو باسم يُسجَّل مستفيداً معه. */
function AddEmployee({
  accounts,
  grades,
  positions,
}: {
  accounts: Employees["salary_accounts"]
  grades: GradeOption[]
  positions: PositionOption[]
}) {
  const empty: Draft = {
    staff_no: "",
    category: "",
    grade: "",
    family: "",
    position: "",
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
      // الزر معطَّل حتى يُختارا.
      category: draft.category || "STAFF",
      grade: parseInteger(draft.grade) ?? 0,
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
      trigger="اسم جديد"
      triggerVariant="primary"
      title="اسم جديد"
      description="موظف أو عضو هيئة تدريس على درجته. مرتبه من الهيكل الراتبي، ثم ترسله ويعتمده المدير المالي."
      confirmLabel="إضافة الاسم"
      mutation={create}
      canSubmit={
        (payee !== null || name.trim() !== "") &&
        draft.staff_no.trim() !== "" &&
        draft.grade !== "" &&
        draft.family !== "" &&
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
        grades={grades}
        positions={positions}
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
  grades,
  positions,
}: {
  employee: Employee
  accounts: Employees["salary_accounts"]
  grades: GradeOption[]
  positions: PositionOption[]
}) {
  const offline = useOfflineReason()
  const [draft, setDraft] = React.useState<Draft>({
    staff_no: employee.staff_no,
    category: employee.category,
    grade: employee.grade === null ? "" : String(employee.grade),
    family: employee.family_status,
    position: employee.admin_position === null ? "" : String(employee.admin_position),
    hired: formatDate(employee.hire_date),
    account: String(employee.salary_account.id),
  })
  const [active, setActive] = React.useState(employee.is_active)
  const save = usePayrollMutation(() =>
    payrollApi.updateEmployee(employee.id, {
      ...bodyOf(draft),
      category: draft.category,
      is_active: active,
    })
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
      {employee.category === "" ? (
        <InlineMessage tone="warning">
          سُجّل قبل التصنيف
          {employee.grade_name ? <>، ودرجته المكتوبة: {employee.grade_name}</> : null}. اختر تصنيفه
          ودرجته. مرتبه الساري يبقى حتى يُعتمد غيره.
        </InlineMessage>
      ) : null}
      <EmployeeFields
        draft={draft}
        accounts={accounts}
        grades={grades}
        positions={positions}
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
            disabled={
              draft.staff_no.trim() === "" ||
              parseDate(draft.hired) === null ||
              draft.family === "" ||
              (draft.category !== "" && draft.grade === "")
            }
          >
            حفظ التعديل
          </Button>
        </DisabledReason>
      </div>
    </form>
  )
}

const columnsOf = (paid: Map<number, PersonPay>): Column<Employee>[] => [
  { key: "name", header: "الموظف", cell: (row) => <EmployeeName employee={row} /> },
  {
    key: "grade",
    header: "الدرجة",
    cell: (row) => (
      <TwoLine
        title={row.grade_name || "بلا درجة"}
        sub={row.admin_position_name || row.category_label}
      />
    ),
  },
  { key: "family", header: "الحالة الاجتماعية", cell: (row) => row.family_status_label },
  {
    key: "pay",
    header: "المرتب الشهري",
    align: "end",
    cell: (row) => {
      const own = paid.get(row.id)
      return own ? <Amount value={own.total} /> : null
    },
  },
  {
    key: "state",
    header: "الموقف",
    cell: (row) => {
      const own = paid.get(row.id)
      if (!row.is_active) return <StatusBadge tone="neutral">معطَّل</StatusBadge>
      return own ? <PayState row={own} /> : null
    },
  },
]

/** مرتب الاسم الساري بمجموعاته وبنوده. */
function OwnPay({ pay }: { pay: PersonPay }) {
  return (
    <div className="mb-5 flex flex-col gap-2 border-b border-border pb-5 text-sm">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="font-semibold">المرتب الشهري</span>
        <Amount value={pay.total} className="font-semibold" />
      </div>
      {pay.groups.map((group) => (
        <div key={group.kind} className="flex justify-between gap-4 text-text-secondary">
          <span>{group.label}</span>
          <Amount value={group.amount} />
        </div>
      ))}
      <PayLines lines={pay.lines} />
    </div>
  )
}

/**
 * العاملون بدرجاتهم ومرتباتهم (الشاشة 6، القالب و). اسم وُضع على درجة، أو رُقّي، يرسله معدّ الرواتب من
 * هنا، ولا يدخل الكشف حتى يعتمده المدير المالي هنا (R30، السؤال 295).
 */
export function EmployeesScreen() {
  const [search, setSearch] = React.useState("")
  const text = useDebounced(search, SEARCH_DELAY_MS)
  const query = useEmployees(text)
  const { data: pay } = usePeoplePay()
  const paid = React.useMemo(
    () => new Map(pay?.rows.map((row) => [row.employee.id, row] as const)),
    [pay]
  )
  const [sent, setSent] = React.useState(false)
  const [selected, setSelected] = React.useState<number | null>(null)
  const current = query.data?.rows.find((row) => row.id === selected) ?? null
  const edits = query.data?.can_edit ?? false
  const accounts = query.data?.salary_accounts ?? []
  const grades = query.data?.grades ?? []
  const positions = query.data?.positions ?? []
  const [category, setCategory] = React.useState<CategoryChoice>("ALL")
  const rows = query.data?.rows.filter((row) => category === "ALL" || row.category === category)
  const own = current ? paid.get(current.id) : undefined
  const whole = !text.trim() && category === "ALL"
  return (
    <div className="flex flex-1 flex-col">
      <PageHeader
        title="العاملون"
        description="كل اسم على درجته، ومنها مرتبه. لا يدخل الكشف حتى يعتمده المدير المالي."
        actions={
          edits ? <AddEmployee accounts={accounts} grades={grades} positions={positions} /> : null
        }
      />
      <div className="flex flex-1 flex-col gap-5">
        {sent ? (
          <InlineMessage tone="success">أُرسلت المرتبات إلى المدير المالي.</InlineMessage>
        ) : null}
        {pay ? <PayRequests pay={pay} /> : null}
        {pay?.can_prepare ? <SendPay pay={pay} onSent={() => setSent(true)} /> : null}
        <ListWithPanel
          list={
            <Card>
              <div className="mb-4 grid gap-4 md:grid-cols-2">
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
                <CategoryFilter value={category} onChange={setCategory} />
              </div>
              <DataTable
                caption="العاملون"
                columns={columnsOf(paid)}
                query={onePage(query, query.data?.rows)}
                rows={rows}
                rowKey={(row) => row.id}
                selected={selected}
                onSelect={(row) => setSelected(row.id)}
                empty={
                  text.trim() || category !== "ALL"
                    ? { title: "لا اسم يطابق البحث", hint: "جرّب جزءاً من الاسم أو تصنيفاً آخر." }
                    : { title: "لا أسماء بعد", hint: "يضيفهم معدّ الرواتب قبل أول كشف." }
                }
              />
              {/* المجموع كله: لا يُعرض تحت قائمة مصفّاة. */}
              {pay && pay.rows.length > 0 && whole ? (
                <p className="mt-4 flex flex-wrap justify-between gap-2 text-sm font-bold">
                  <span>
                    مجموع مرتبات <MonthText value={pay.month} />
                  </span>
                  <Amount value={pay.total} />
                </p>
              ) : null}
            </Card>
          }
          panel={
            current ? (
              <Card key={current.id} title={current.name}>
                {own ? <OwnPay pay={own} /> : null}
                {edits ? (
                  <EditEmployee
                    employee={current}
                    accounts={accounts}
                    grades={grades}
                    positions={positions}
                  />
                ) : (
                  <dl className="flex flex-col gap-4">
                    <Detail label="الرقم الوظيفي">
                      <Code>{current.staff_no}</Code>
                    </Detail>
                    <Detail label="التصنيف">{current.category_label}</Detail>
                    {current.grade_name ? (
                      <Detail label="الدرجة">{current.grade_name}</Detail>
                    ) : null}
                    <Detail label="الحالة الاجتماعية">{current.family_status_label}</Detail>
                    {current.admin_position_name ? (
                      <Detail label="الوظيفة الإدارية">{current.admin_position_name}</Detail>
                    ) : null}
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
        {pay ? (
          <Card title="ما تغيّر من المرتبات منذ آخر كشف">
            {pay.changes.length > 0 ? (
              <StructureChanges changes={pay.changes} />
            ) : (
              <p className="text-sm text-text-muted">لم يتغير مرتب منذ آخر كشف صُرف.</p>
            )}
          </Card>
        ) : null}
        <HistoryCard
          title="كل قرارات المرتبات"
          hint="كل قرار غيّر مرتب أحد، من الأحدث."
          useRows={usePayHistory}
        >
          {(history) => <StructureChanges changes={history} />}
        </HistoryCard>
      </div>
    </div>
  )
}
