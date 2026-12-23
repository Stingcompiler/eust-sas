"use client"

import * as React from "react"

import { fieldErrors } from "@/api/client"
import {
  historyApi,
  useHistoryMutation,
  type EntryWrite,
  type HistoryEntry,
  type HistoryOptions,
} from "@/api/history"
import { ActionDialog } from "@/components/action-dialog"
import { Amount, Code } from "@/components/amount"
import { AttachmentLink } from "@/components/attachment"
import { DateInput } from "@/components/typed-inputs"
import { Combobox, type Option } from "@/components/ui/combobox"
import { Field, Select, Textarea } from "@/components/ui/field"
import { ScanPanel, useScan } from "@/features/ocr/scan"
import { formatDate, parseDate } from "@/lib/format"

/**
 * مراجعة حركة واحدة: ما في الملف يبقى معروضاً، والتصحيح بجانبه. المبلغ لا يُعدَّل: خطؤه يُصحَّح في
 * الملف نفسه ويُرفع من جديد. الحفظ يقبل الحركة أو يستبعدها.
 */
export function EntryDialog({
  entry,
  options,
  onClose,
}: {
  entry: HistoryEntry
  options: HistoryOptions
  onClose: () => void
}) {
  const initialDate = entry.date ? formatDate(entry.date) : ""
  const [date, setDate] = React.useState(initialDate)
  const [description, setDescription] = React.useState(entry.description)
  const [account, setAccount] = React.useState<Option | null>(entry.account)
  const [item, setItem] = React.useState<Option | null>(entry.budget_item)
  const [status, setStatus] = React.useState<"READY" | "SKIPPED">(
    entry.status === "SKIPPED" ? "SKIPPED" : "READY"
  )
  const [unresolved, setUnresolved] = React.useState({ account: "", item: "" })
  const scan = useScan()
  const parsed = parseDate(date)
  const wrongDate = date.trim() !== "" && parsed === null

  const save = useHistoryMutation(() => {
    const body: EntryWrite = { status }
    if (date !== initialDate && parsed) body.date = parsed
    if (description !== entry.description) body.description = description
    if (account?.id !== entry.account?.id) body.account = account?.id ?? null
    // الخادم يأخذ بند الحساب الجديد، فيُرسل البند حين يختلف عنه أو يتغير وحده.
    if (item?.id !== entry.budget_item?.id || body.account !== undefined) {
      body.budget_item = item?.id ?? null
    }
    if (scan.document) body.document = scan.document.id
    return historyApi.updateEntry(entry.id, body)
  })
  const errors = fieldErrors(save.error)

  return (
    <ActionDialog
      open
      onOpenChange={(open) => {
        if (!open) onClose()
      }}
      title="مراجعة حركة"
      description={
        <>
          ورقة «{entry.sheet}»، الصف <Code>{entry.row}</Code>، عمود «{entry.column}»، بمبلغ{" "}
          <Amount value={entry.amount} />.
        </>
      }
      confirmLabel={status === "READY" ? "حفظ وقبول" : "حفظ واستبعاد"}
      mutation={save}
      canSubmit={!wrongDate && !unresolved.account && !unresolved.item}
    >
      <div className="grid gap-4 md:grid-cols-2">
        <Field
          label="التاريخ"
          error={errors.date?.[0] ?? (wrongDate ? "اكتب التاريخ يوماً وشهراً وسنة." : undefined)}
          hint={
            entry.raw_date
              ? `في الملف: \u2066${entry.raw_date}\u2069`
              : "خلية التاريخ فارغة في الملف."
          }
        >
          {(props) => <DateInput {...props} value={date} onChange={setDate} />}
        </Field>
        <Field label="الحالة بعد الحفظ">
          {(props) => (
            <Select
              {...props}
              value={status}
              onChange={(event) => setStatus(event.target.value as "READY" | "SKIPPED")}
            >
              <option value="READY">جاهزة للنشر</option>
              <option value="SKIPPED">مستبعدة</option>
            </Select>
          )}
        </Field>
      </div>
      <Field
        label="البيان"
        error={errors.description?.[0]}
        hint={entry.raw_description ? `في الملف: ${entry.raw_description}` : "بلا بيان في الملف."}
      >
        {(props) => (
          <Textarea
            {...props}
            rows={2}
            maxLength={500}
            value={description}
            onChange={(event) => setDescription(event.target.value)}
          />
        )}
      </Field>
      <Field label="الحساب" error={errors.account?.[0]}>
        {(props) => (
          <Combobox
            {...props}
            value={account}
            options={options.accounts}
            onChange={(picked) => {
              setAccount(picked)
              setItem(options.items.find((row) => row.id === picked?.budget_item) ?? null)
            }}
            onUnresolved={(text) => setUnresolved((old) => ({ ...old, account: text }))}
            placeholder="رمز الحساب أو اسمه"
            empty="لا حساب مصروف أو أصل بهذا الاسم."
          />
        )}
      </Field>
      <Field
        label="بند الموازنة"
        error={errors.budget_item?.[0]}
        hint="بلا بند تظهر الحركة في صف «غير مصنف»."
      >
        {(props) => (
          <Combobox
            {...props}
            value={item}
            options={options.items}
            onChange={setItem}
            onUnresolved={(text) => setUnresolved((old) => ({ ...old, item: text }))}
            placeholder="رمز البند أو اسمه"
            empty="لا بند بهذا الاسم."
          />
        )}
      </Field>
      {entry.document ? (
        <p className="text-sm">
          المستند: <AttachmentLink attachment={entry.document} />
        </p>
      ) : (
        <ScanPanel
          scan={scan}
          names={["date", "description"]}
          onUse={(name, value) =>
            name === "date"
              ? () => setDate(formatDate(value))
              : name === "description"
                ? () => setDescription(value)
                : null
          }
        >
          <p className="text-sm text-text-muted">يُرفق المستند بالحركة عند الحفظ.</p>
        </ScanPanel>
      )}
    </ActionDialog>
  )
}
