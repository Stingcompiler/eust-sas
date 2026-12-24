"use client"

import * as React from "react"

import { fieldErrors } from "@/api/client"
import {
  financeApi,
  useBudgetItems,
  useFinanceMutation,
  type BudgetTemplate,
  type TemplateItem,
} from "@/api/finance"
import { ActionDialog } from "@/components/action-dialog"
import { Code } from "@/components/amount"
import { PageHeader } from "@/components/page"
import { QueryState } from "@/components/query-state"
import { Card } from "@/components/ui/card"
import { EmptyState, StatusBadge } from "@/components/ui/feedback"
import { Field, Input, Select, Textarea } from "@/components/ui/field"
import { parseInteger } from "@/lib/format"

const NEEDS_DEAN = "لا يسري قبل تأكيد العميد."

function AddItem({ template }: { template: BudgetTemplate }) {
  const [section, setSection] = React.useState("")
  const [name, setName] = React.useState("")
  const [note, setNote] = React.useState("")
  const add = useFinanceMutation(() =>
    financeApi.requestItemChange({
      action: "ADD",
      section: parseInteger(section),
      name: name.trim(),
      note: note.trim(),
    })
  )
  return (
    <ActionDialog
      trigger="طلب بند جديد"
      triggerVariant="primary"
      title="طلب بند جديد"
      description={`يأخذ البند الرمز التالي في فصله عند التأكيد. ${NEEDS_DEAN}`}
      confirmLabel="إرسال الطلب"
      mutation={add}
      canSubmit={Boolean(section && name.trim())}
      onDone={() => {
        setName("")
        setNote("")
      }}
    >
      <Field label="القسم">
        {(props) => (
          <Select {...props} required value={section} onChange={(e) => setSection(e.target.value)}>
            <option value="">اختر القسم</option>
            {template.chapters.map((chapter) => (
              <optgroup key={chapter.no} label={chapter.name}>
                {chapter.sections.map((row) => (
                  <option key={row.id} value={row.id}>
                    {row.name}
                  </option>
                ))}
              </optgroup>
            ))}
          </Select>
        )}
      </Field>
      <Field label="اسم البند" error={fieldErrors(add.error).name?.[0]}>
        {(props) => (
          <Input {...props} required value={name} onChange={(e) => setName(e.target.value)} />
        )}
      </Field>
      <Field label="السبب (اختياري)">
        {(props) => <Textarea {...props} value={note} onChange={(e) => setNote(e.target.value)} />}
      </Field>
    </ActionDialog>
  )
}

function ItemAction({ item }: { item: TemplateItem }) {
  const change = useFinanceMutation(() =>
    financeApi.requestItemChange({
      action: item.is_active ? "DISABLE" : "ENABLE",
      item: item.id,
      name: "",
      note: "",
    })
  )
  const active = item.accounts.filter((account) => account.is_active)
  return (
    <ActionDialog
      trigger={item.is_active ? "طلب تعطيل" : "طلب تفعيل"}
      triggerFor={`${item.code} ${item.name}`}
      triggerVariant="quiet"
      title={`${item.is_active ? "تعطيل" : "إعادة تفعيل"} ${item.code} ${item.name}`}
      description={
        item.is_active
          ? `لا يظهر البند في موازنة جديدة ولا يُربط به حساب، ويبقى ما صُرف عليه. ${NEEDS_DEAN}`
          : `يعود البند متاحاً للربط والموازنة. ${NEEDS_DEAN}`
      }
      confirmLabel="إرسال الطلب"
      mutation={change}
      canSubmit={!item.is_active || active.length === 0}
    >
      {item.is_active && active.length > 0 ? (
        <p className="text-sm text-danger dark:text-danger-strong">
          اربط حساباته ببند آخر من شجرة الحسابات أولاً:{" "}
          <Code>{active.map((account) => account.code).join(" ")}</Code>
        </p>
      ) : null}
    </ActionDialog>
  )
}

/** بنود الموازنة وربطها بالحسابات (الشاشة 9، القالب و). بلا مبالغ: السقوف في شاشة الموازنة. */
export function BudgetItemsScreen() {
  const query = useBudgetItems()
  const data = query.data
  return (
    <>
      <PageHeader
        title="بنود الموازنة"
        description="قالب الموازنة وما يُربط بكل بند من حسابات. الربط يُعدَّل من شجرة الحسابات."
        actions={data?.can_manage ? <AddItem template={data} /> : null}
      />
      {!data ? (
        <Card>
          <QueryState query={query} />
        </Card>
      ) : data.chapters.length === 0 ? (
        <Card>
          <EmptyState title="القالب لم يُزرع بعد">يُزرع بأمر واحد عند تركيب النظام.</EmptyState>
        </Card>
      ) : (
        <div className="flex flex-col gap-5">
          {data.chapters.map((chapter) => (
            <Card key={chapter.no} title={chapter.name}>
              <div className="overflow-x-auto">
                <table className="w-full border-collapse text-sm">
                  <caption className="sr-only">{`بنود ${chapter.name}`}</caption>
                  <thead>
                    <tr className="bg-surface-alt text-text-muted">
                      <th scope="col" className="px-3 py-2 text-start font-semibold">
                        البند
                      </th>
                      <th scope="col" className="px-3 py-2 text-start font-semibold">
                        الحسابات المربوطة
                      </th>
                      <th scope="col" className="px-3 py-2 text-start font-semibold">
                        الحالة
                      </th>
                      {data.can_manage ? (
                        <th scope="col" className="px-3 py-2 text-end font-semibold">
                          الإجراء
                        </th>
                      ) : null}
                    </tr>
                  </thead>
                  {chapter.sections.map((section) => (
                    <tbody key={section.id}>
                      {chapter.sections.length > 1 ? (
                        <tr className="border-b border-border">
                          <th
                            scope="rowgroup"
                            colSpan={data.can_manage ? 4 : 3}
                            className="px-3 py-2 text-start font-bold"
                          >
                            {section.name}
                          </th>
                        </tr>
                      ) : null}
                      {section.items.map((item) => (
                        <tr
                          key={item.id}
                          className="border-b border-border transition-colors duration-hover hover:bg-row-hover"
                        >
                          <td className="px-3 py-2">
                            <Code className="font-semibold">{item.code}</Code> {item.name}
                          </td>
                          <td className="px-3 py-2">
                            {item.is_reserve ? (
                              <span className="text-text-muted">يُصرف منه بمناقلة</span>
                            ) : item.accounts.length === 0 ? (
                              <span className="text-text-muted">لا حساب</span>
                            ) : (
                              <ul className="flex flex-col gap-1">
                                {item.accounts.map((account) => (
                                  <li key={account.id}>
                                    <Code>{account.code}</Code> {account.name}
                                  </li>
                                ))}
                              </ul>
                            )}
                          </td>
                          <td className="px-3 py-2">
                            <div className="flex flex-wrap gap-1">
                              {item.is_active ? null : (
                                <StatusBadge tone="neutral">معطَّل</StatusBadge>
                              )}
                              {item.is_reserve ? (
                                <StatusBadge tone="outline">الاحتياطي</StatusBadge>
                              ) : null}
                              {item.pending ? (
                                <StatusBadge tone="info">ينتظر تأكيد العميد</StatusBadge>
                              ) : null}
                            </div>
                          </td>
                          {data.can_manage ? (
                            <td className="px-3 py-1 text-end">
                              {item.is_reserve || item.pending ? null : <ItemAction item={item} />}
                            </td>
                          ) : null}
                        </tr>
                      ))}
                    </tbody>
                  ))}
                </table>
              </div>
            </Card>
          ))}
        </div>
      )}
    </>
  )
}
