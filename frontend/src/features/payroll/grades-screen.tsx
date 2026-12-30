"use client"

import * as React from "react"

import { errorMessage, fieldErrors } from "@/api/client"
import {
  payrollApi,
  useGrades,
  usePayrollMutation,
  type Grade,
  type StaffCategory,
} from "@/api/payroll"
import { ActionDialog } from "@/components/action-dialog"
import { DataTable, onePage, type Column } from "@/components/data-table"
import { PageHeader } from "@/components/page"
import { useOfflineReason } from "@/components/shell/connection"
import { Button } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { DisabledReason, InlineMessage, StatusBadge } from "@/components/ui/feedback"
import { Checkbox, Field, Input } from "@/components/ui/field"
import { ListWithPanel } from "@/features/access-shared"
import { formatCount, parseInteger } from "@/lib/format"

const LISTS: Record<StaffCategory, { title: string; add: string; empty: string }> = {
  FACULTY: {
    title: "الدرجات العلمية",
    add: "درجة علمية جديدة",
    empty: "مثل: بروفيسور، ثم أستاذ مشارك، حتى مساعد تدريس.",
  },
  STAFF: {
    title: "الدرجات الوظيفية",
    add: "درجة وظيفية جديدة",
    empty: "مثل: الأولى، ثم الثانية، حتى العاشرة.",
  },
}
const ORDER: StaffCategory[] = ["FACULTY", "STAFF"]

type Draft = { name: string; position: string }

const draftOf = (grade: Grade): Draft => ({ name: grade.name, position: String(grade.position) })

function readDraft(draft: Draft) {
  const position = parseInteger(draft.position)
  return draft.name.trim() && position !== null ? { name: draft.name.trim(), position } : null
}

function GradeFields({
  draft,
  errors,
  onChange,
}: {
  draft: Draft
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
    </>
  )
}

/** نموذج لكل نوع: درجة علمية لهيئة التدريس، أو وظيفية للموظفين. */
function AddGrade({ category, rows }: { category: StaffCategory; rows: Grade[] }) {
  // الترتيب المقترح بعد آخر درجة من نوعها.
  const fresh = (): Draft => ({
    name: "",
    position: String(Math.max(0, ...rows.map((row) => row.position)) + 1),
  })
  const [draft, setDraft] = React.useState(fresh)
  const body = readDraft(draft)
  const create = usePayrollMutation(() =>
    payrollApi.createGrade({ ...(body ?? { name: "", position: 0 }), category })
  )
  return (
    <ActionDialog
      trigger={LISTS[category].add}
      triggerVariant="primary"
      title={LISTS[category].add}
      description="تُنشأ الدرجة أولاً، ثم تُكتب مبالغها في الهيكل الراتبي."
      confirmLabel="إضافة الدرجة"
      mutation={create}
      canSubmit={body !== null}
      onOpenChange={(open) => {
        if (open) setDraft(fresh())
      }}
    >
      <GradeFields
        draft={draft}
        errors={fieldErrors(create.error)}
        onChange={(patch) => {
          create.reset()
          setDraft((old) => ({ ...old, ...patch }))
        }}
      />
    </ActionDialog>
  )
}

function EditGrade({ grade }: { grade: Grade }) {
  const offline = useOfflineReason()
  const [draft, setDraft] = React.useState(() => draftOf(grade))
  const [active, setActive] = React.useState(grade.is_active)
  // المراجعة التي بُني عليها ما في الخانات: حُفظت الدرجة من نافذة أخرى، فلا يُكتب فوقها.
  const [revision, setRevision] = React.useState(grade.revision)
  const body = readDraft(draft)
  const save = usePayrollMutation(
    () =>
      payrollApi.updateGrade(grade.id, {
        ...(body ?? { name: "", position: 0 }),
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
          على هذه الدرجة: {formatCount(grade.holders)}. مبالغها في الهيكل الراتبي، ولا يغيّرها هذا
          النموذج.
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

/** الدرجات العلمية والوظيفية، كلٌّ بنموذجها وبلا مبالغ (السؤالان 293 و295، القالب و). */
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
    {
      key: "position",
      header: "الترتيب",
      align: "end",
      cell: (row) => formatCount(row.position),
    },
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
        description="تُنشأ هنا أولاً. مبالغها بعد ذلك في الهيكل الراتبي، ثم يُسجَّل كل اسم على درجته في العاملين."
      />
      <ListWithPanel
        list={
          <div className="flex flex-col gap-5">
            {ORDER.map((category) => {
              const rows = data?.rows.filter((row) => row.category === category)
              return (
                <Card
                  key={category}
                  title={LISTS[category].title}
                  actions={rows && edits ? <AddGrade category={category} rows={rows} /> : null}
                >
                  <DataTable
                    caption={LISTS[category].title}
                    columns={columns}
                    query={onePage(query, data?.rows)}
                    rows={rows}
                    rowKey={(row) => row.id}
                    selected={selected}
                    onSelect={edits ? (row) => setSelected(row.id) : undefined}
                    empty={{ title: "لا درجات بعد", hint: LISTS[category].empty }}
                  />
                </Card>
              )
            })}
          </div>
        }
        panel={
          current && edits ? (
            <Card key={current.id} title={current.name}>
              <EditGrade grade={current} />
            </Card>
          ) : null
        }
      />
    </>
  )
}
