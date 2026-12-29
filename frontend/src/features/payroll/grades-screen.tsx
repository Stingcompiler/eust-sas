"use client"

import * as React from "react"

import { errorMessage, fieldErrors } from "@/api/client"
import {
  payrollApi,
  useGrades,
  usePayrollMutation,
  type Grade,
  type Grades,
  type StaffCategory,
} from "@/api/payroll"
import { ActionDialog } from "@/components/action-dialog"
import { Amount } from "@/components/amount"
import { DataTable, onePage, type Column } from "@/components/data-table"
import { PageHeader } from "@/components/page"
import { useOfflineReason } from "@/components/shell/connection"
import { AmountInput } from "@/components/typed-inputs"
import { Button } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { DisabledReason, InlineMessage, StatusBadge } from "@/components/ui/feedback"
import { Checkbox, Field, Input, Select } from "@/components/ui/field"
import { ListWithPanel } from "@/features/access-shared"
import { KINDS } from "@/features/payroll/salary-items"
import { CATEGORIES } from "@/features/payroll/shared"
import { asMoney, formatCount, formatMoney, parseAmount, parseInteger } from "@/lib/format"

const LISTS: Record<StaffCategory, { title: string; empty: string }> = {
  STAFF: { title: "الدرجات الوظيفية", empty: "مثل: الأولى، ثم الثانية، حتى العاشرة." },
  FACULTY: { title: "الدرجات العلمية", empty: "مثل: بروفيسور، ثم أستاذ مشارك، حتى مساعد تدريس." },
}

type Draft = { name: string; position: string; amounts: Record<number, string> }

function draftOf(grade: Grade): Draft {
  return {
    name: grade.name,
    position: String(grade.position),
    amounts: Object.fromEntries(
      // البدلات محفوظة مع الدرجة، ولا تُكتب من هنا.
      grade.amounts.map((row) => [row.component, formatMoney(asMoney(row.amount))])
    ),
  }
}

/** المبلغ الفارغ صفر: الدرجة بلا هذا المكوّن. `null` إن كُتب ما ليس مبلغاً. */
function readDraft(draft: Draft, components: Grades["components"]) {
  const position = parseInteger(draft.position)
  const amounts = components.map((component) => {
    const text = (draft.amounts[component.id] ?? "").trim()
    return { component: component.id, amount: text ? parseAmount(text) : asMoney("0.00") }
  })
  const valid = amounts.flatMap((row) =>
    row.amount === null ? [] : [{ component: row.component, amount: row.amount }]
  )
  if (!draft.name.trim() || position === null || valid.length !== amounts.length) return null
  return { name: draft.name.trim(), position, amounts: valid }
}

function GradeFields({
  draft,
  components,
  errors,
  onChange,
}: {
  draft: Draft
  components: Grades["components"]
  errors: Record<string, string[]>
  onChange: (patch: Partial<Draft>) => void
}) {
  return (
    <>
      <Field label="اسم الدرجة" error={errors.name?.[0]}>
        {(props) => (
          <Input
            {...props}
            required
            maxLength={100}
            value={draft.name}
            onChange={(event) => onChange({ name: event.target.value })}
          />
        )}
      </Field>
      <Field
        label="ترتيبها"
        error={errors.position?.[0]}
        hint="رقم يحدد مكانها في القائمة: 1 للأعلى."
      >
        {(props) => (
          <Input
            {...props}
            required
            dir="ltr"
            inputMode="numeric"
            maxLength={3}
            value={draft.position}
            onChange={(event) => onChange({ position: event.target.value })}
          />
        )}
      </Field>
      {components.map((component) => {
        const text = draft.amounts[component.id] ?? ""
        return (
          <Field
            key={component.id}
            label={`${component.name} (في الشهر)`}
            hint={
              component.entitled === "MARRIED"
                ? "للمتزوج وحده."
                : component.entitled === "PARENT"
                  ? "لمن له أبناء وحده."
                  : undefined
            }
            error={
              text.trim() && !parseAmount(text)
                ? "اكتب مبلغاً بأرقام وخانتين على الأكثر."
                : undefined
            }
          >
            {(props) => (
              <AmountInput
                {...props}
                value={text}
                onChange={(value) =>
                  onChange({ amounts: { ...draft.amounts, [component.id]: value } })
                }
              />
            )}
          </Field>
        )
      })}
    </>
  )
}

function AddGrade({ data }: { data: Grades }) {
  const [category, setCategory] = React.useState<StaffCategory>("STAFF")
  // الترتيب المقترح بعد آخر درجة في تصنيفها.
  const next = (of: StaffCategory) =>
    String(
      Math.max(0, ...data.rows.filter((row) => row.category === of).map((row) => row.position)) + 1
    )
  const [draft, setDraft] = React.useState<Draft>({ name: "", position: "1", amounts: {} })
  const body = readDraft(draft, data.components)
  const create = usePayrollMutation(() =>
    payrollApi.createGrade({ ...(body ?? { name: "", position: 0, amounts: [] }), category })
  )
  return (
    <ActionDialog
      trigger="درجة جديدة"
      triggerVariant="primary"
      title="درجة جديدة"
      description="راتبها الأساسي وعلاواتها في الشهر. لا يصل مبلغ إلى مرتب أحد حتى يعتمده المدير المالي، وهو من يضع بدلاتها."
      confirmLabel="إضافة الدرجة"
      mutation={create}
      canSubmit={body !== null}
      onOpenChange={(open) => {
        if (open) setDraft({ name: "", position: next(category), amounts: {} })
      }}
    >
      <Field label="التصنيف">
        {(props) => (
          <Select
            {...props}
            value={category}
            onChange={(event) => {
              const picked = CATEGORIES.find((row) => row.value === event.target.value)?.value
              if (!picked) return
              create.reset()
              setCategory(picked)
              setDraft((old) => ({ ...old, position: next(picked) }))
            }}
          >
            {CATEGORIES.map((row) => (
              <option key={row.value} value={row.value}>
                {row.label}
              </option>
            ))}
          </Select>
        )}
      </Field>
      <GradeFields
        draft={draft}
        components={data.components}
        errors={fieldErrors(create.error)}
        onChange={(patch) => {
          create.reset()
          setDraft((old) => ({ ...old, ...patch }))
        }}
      />
    </ActionDialog>
  )
}

function EditGrade({ grade, data }: { grade: Grade; data: Grades }) {
  const offline = useOfflineReason()
  const [draft, setDraft] = React.useState(() => draftOf(grade))
  const [active, setActive] = React.useState(grade.is_active)
  // المراجعة التي بُني عليها ما في الخانات: حُفظت الدرجة من نافذة أخرى، فلا يُكتب فوقها.
  const [revision, setRevision] = React.useState(grade.revision)
  const body = readDraft(draft, data.components)
  const save = usePayrollMutation(
    () =>
      payrollApi.updateGrade(grade.id, {
        ...(body ?? { name: "", position: 0, amounts: [] }),
        is_active: active,
        revision,
      }),
    () => setRevision((old) => old + 1)
  )
  const outdated = !save.isPending && grade.revision > revision
  return (
    <form
      noValidate
      className="flex flex-col gap-4"
      onSubmit={(event) => {
        event.preventDefault()
        save.mutate(undefined)
      }}
    >
      <GradeFields
        draft={draft}
        components={data.components}
        errors={fieldErrors(save.error)}
        onChange={(patch) => {
          save.reset()
          setDraft((old) => ({ ...old, ...patch }))
        }}
      />
      <Checkbox
        label="مفعَّلة: تُختار لمن يُسجَّل"
        checked={active}
        onChange={(event) => {
          save.reset()
          setActive(event.target.checked)
        }}
      />
      {grade.holders > 0 ? (
        <InlineMessage tone="info">
          على هذه الدرجة: {formatCount(grade.holders)}. تغيير مبالغها لا يغيّر مرتباتهم حتى تُرسل من
          الهيكل الراتبي ويعتمدها المدير المالي.
        </InlineMessage>
      ) : null}
      {outdated ? (
        <InlineMessage tone="warning">
          <span className="flex flex-col items-start gap-2">
            تغيّرت الدرجة من نافذة أخرى بعد فتحها.
            <Button
              variant="secondary"
              onClick={() => {
                save.reset()
                setDraft(draftOf(grade))
                setActive(grade.is_active)
                setRevision(grade.revision)
              }}
            >
              عرض قيمها الأخيرة
            </Button>
          </span>
        </InlineMessage>
      ) : save.error ? (
        <InlineMessage tone="danger">{errorMessage(save.error)}</InlineMessage>
      ) : null}
      {save.isSuccess && !outdated ? (
        <InlineMessage tone="success">حُفظت الدرجة.</InlineMessage>
      ) : null}
      <div className="flex justify-end">
        <DisabledReason reason={offline}>
          <Button type="submit" loading={save.isPending} disabled={body === null || outdated}>
            حفظ الدرجة
          </Button>
        </DisabledReason>
      </div>
    </form>
  )
}

/** الدرجات العلمية والوظيفية ومبالغها (السؤال 293، القالب و). */
export function GradesScreen() {
  const query = useGrades()
  const { data } = query
  const [selected, setSelected] = React.useState<number | null>(null)
  const current = data?.rows.find((row) => row.id === selected) ?? null
  const columns: Column<Grade>[] = [
    {
      key: "name",
      header: "الدرجة",
      cell: (row) => <span className="font-semibold">{row.name}</span>,
    },
    ...KINDS.map((kind): Column<Grade> => ({
      key: kind.value,
      header: kind.label,
      align: "end",
      cell: (row) => {
        const amount = row.groups.find((group) => group.kind === kind.value)?.amount
        return amount ? <Amount value={amount} /> : null
      },
    })),
    { key: "holders", header: "العدد", align: "end", cell: (row) => formatCount(row.holders) },
    {
      key: "state",
      header: "الحالة",
      cell: (row) => (
        <StatusBadge tone={row.is_active ? "success" : "neutral"}>
          {row.is_active ? "مفعَّلة" : "معطَّلة"}
        </StatusBadge>
      ),
    },
  ]
  const edits = data?.can_edit ?? false
  return (
    <>
      <PageHeader
        title="الدرجات"
        description="درجة كل عامل تحدد راتبه الأساسي وعلاواته وبدلاته. تُنشأ هنا قبل تسجيل الأسماء، وبدلاتها في شاشة البدلات."
        actions={data && edits ? <AddGrade data={data} /> : null}
      />
      <ListWithPanel
        list={
          <div className="flex flex-col gap-5">
            {CATEGORIES.map(({ value }) => (
              <Card key={value} title={LISTS[value].title}>
                <DataTable
                  caption={LISTS[value].title}
                  columns={columns}
                  query={onePage(query, data?.rows)}
                  rows={data?.rows.filter((row) => row.category === value)}
                  rowKey={(row) => row.id}
                  selected={selected}
                  onSelect={edits ? (row) => setSelected(row.id) : undefined}
                  empty={{ title: "لا درجات بعد", hint: LISTS[value].empty }}
                />
              </Card>
            ))}
          </div>
        }
        panel={
          data && current && edits ? (
            <Card key={current.id} title={current.name}>
              <EditGrade grade={current} data={data} />
            </Card>
          ) : null
        }
      />
    </>
  )
}
