"use client"

import * as React from "react"

import { errorMessage, fieldErrors } from "@/api/client"
import {
  financeApi,
  useFinanceMutation,
  usePayees,
  type Payee,
  type PayeeKind,
} from "@/api/finance"
import { ActionDialog } from "@/components/action-dialog"
import { Code } from "@/components/amount"
import { DataTable, rowsOf, type Column } from "@/components/data-table"
import { PageHeader } from "@/components/page"
import { useCurrentUser } from "@/components/shell/app-shell"
import { useOfflineReason } from "@/components/shell/connection"
import { Button } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { DisabledReason, InlineMessage, StatusBadge } from "@/components/ui/feedback"
import { Combobox, type Option } from "@/components/ui/combobox"
import { Checkbox, Field, Input } from "@/components/ui/field"
import { Detail, ListWithPanel } from "@/features/access-shared"
import { AddPayee, kindsFor, PayeeFields, type PayeeDraft } from "@/features/payees/add-payee"

function EditPayee({ payee, kinds }: { payee: Payee; kinds: PayeeKind[] }) {
  const offline = useOfflineReason()
  const [draft, setDraft] = React.useState<PayeeDraft>({
    name: payee.name,
    kind: payee.kind,
    staff_no: payee.staff_no,
    phone: payee.phone,
  })
  const [active, setActive] = React.useState(payee.is_active)
  const save = useFinanceMutation(() =>
    financeApi.updatePayee(payee.id, { ...draft, name: draft.name.trim(), is_active: active })
  )
  return (
    <form
      className="flex flex-col gap-4"
      onSubmit={(event) => {
        event.preventDefault()
        save.mutate(undefined)
      }}
    >
      <PayeeFields
        draft={draft}
        kinds={kinds}
        errors={fieldErrors(save.error)}
        onChange={(patch) => {
          save.reset()
          setDraft((old) => ({ ...old, ...patch }))
        }}
      />
      <Checkbox
        label="نشط: يظهر عند اختيار مستفيد في السند"
        checked={active}
        onChange={(e) => {
          save.reset()
          setActive(e.target.checked)
        }}
      />
      {save.error ? <InlineMessage tone="danger">{errorMessage(save.error)}</InlineMessage> : null}
      {save.isSuccess ? <InlineMessage tone="success">حُفظ التعديل.</InlineMessage> : null}
      <div className="flex justify-end">
        <DisabledReason reason={offline}>
          <Button type="submit" loading={save.isPending}>
            حفظ التعديل
          </Button>
        </DisabledReason>
      </div>
    </form>
  )
}

/**
 * دمج مكرر في سجله الباقي، للمدير المالي (القسم 20، الشاشة 17). لا قيد يُعدَّل، ولا تراجع عنه.
 */
function MergePayee({ payee }: { payee: Payee }) {
  const [into, setInto] = React.useState<Option | null>(null)
  const [search, setSearch] = React.useState("")
  const found = usePayees(React.useDeferredValue(search))
  const merge = useFinanceMutation(() => financeApi.mergePayee(payee.id, into?.id ?? 0))
  const options = rowsOf(found)
    .filter((row) => row.id !== payee.id && row.is_active && !row.is_system)
    .map((row) => ({ id: row.id, name: row.name, note: row.kind_label }))
  return (
    <ActionDialog
      trigger="دمج في سجل آخر"
      title="دمج مستفيد مكرر"
      description={`يُعطَّل «${payee.name}» وتُحسب حركاته في رصيد السجل الذي تختاره. القيود لا تُعدَّل، ولا يُتراجع عن الدمج.`}
      confirmLabel="دمج السجلين"
      mutation={merge}
      canSubmit={into !== null}
      onDone={() => setInto(null)}
    >
      <Field label="السجل الذي يبقى" error={fieldErrors(merge.error).into?.[0]}>
        {(props) => (
          <Combobox
            {...props}
            value={into}
            onChange={setInto}
            options={options}
            onSearch={setSearch}
            loading={found.isFetching}
            placeholder="اسم المستفيد"
          />
        )}
      </Field>
    </ActionDialog>
  )
}

const columns: Column<Payee>[] = [
  { key: "name", header: "الاسم", cell: (p) => <span className="font-semibold">{p.name}</span> },
  { key: "kind", header: "النوع", cell: (p) => p.kind_label },
  {
    key: "staff_no",
    header: "الرقم الوظيفي",
    cell: (p) => (p.staff_no ? <Code>{p.staff_no}</Code> : null),
  },
  {
    key: "state",
    header: "الحالة",
    cell: (p) =>
      p.is_active ? (
        <StatusBadge tone="success">نشط</StatusBadge>
      ) : (
        <StatusBadge tone="neutral">معطَّل</StatusBadge>
      ),
  },
]

/** سجل المستفيدين (الشاشة 17، القالب ب). */
export function PayeesScreen() {
  const me = useCurrentUser()
  const kinds = kindsFor(me.acting_role)
  const [search, setSearch] = React.useState("")
  const deferred = React.useDeferredValue(search)
  const payees = usePayees(deferred)
  const [selected, setSelected] = React.useState<number | null>(null)
  const current = rowsOf(payees).find((payee) => payee.id === selected) ?? null
  const merges = me.acting_role === "FINANCE_MANAGER"
  const editable = current && !current.is_system && kinds.includes(current.kind)
  return (
    <>
      <PageHeader
        title="المستفيدون"
        description="كل من يُصرف له باسمه: الموظفون والمورّدون والمستأجرون والطلاب."
        actions={kinds.length > 0 ? <AddPayee kinds={kinds} /> : null}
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
                    onChange={(e) => setSearch(e.target.value)}
                  />
                )}
              </Field>
            </div>
            <DataTable
              caption="المستفيدون"
              columns={columns}
              query={payees}
              rowKey={(payee) => payee.id}
              selected={selected}
              onSelect={(payee) => setSelected(payee.id)}
              empty={
                deferred.trim()
                  ? { title: "لا مستفيد بهذا الاسم", hint: "جرّب جزءاً من الاسم." }
                  : { title: "لا مستفيدين بعد", hint: "يُضافون من هنا قبل أول سند باسمهم." }
              }
            />
          </Card>
        }
        panel={
          current ? (
            <Card title={current.name}>
              {editable ? (
                <EditPayee key={current.id} payee={current} kinds={kinds} />
              ) : (
                <dl className="flex flex-col gap-4">
                  <Detail label="النوع">{current.kind_label}</Detail>
                  {current.staff_no ? (
                    <Detail label="الرقم الوظيفي">
                      <Code>{current.staff_no}</Code>
                    </Detail>
                  ) : null}
                  {current.phone ? (
                    <Detail label="الهاتف">
                      <Code>{current.phone}</Code>
                    </Detail>
                  ) : null}
                </dl>
              )}
              {merges && current.is_active && !current.is_system ? (
                <div className="mt-4 flex justify-end border-t border-border pt-4">
                  <MergePayee key={current.id} payee={current} />
                </div>
              ) : null}
            </Card>
          ) : null
        }
      />
    </>
  )
}
