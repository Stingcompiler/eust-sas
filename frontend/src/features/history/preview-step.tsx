"use client"

import * as React from "react"

import {
  historyApi,
  useHistoryMutation,
  useHistoryOutline,
  type HistoryDetail,
  type OutlineSheet,
  type SheetLayout,
} from "@/api/history"
import { errorMessage } from "@/api/client"
import { Code } from "@/components/amount"
import { ActionDialog } from "@/components/action-dialog"
import { ActionBar } from "@/components/page"
import { QueryState } from "@/components/query-state"
import { useOfflineReason } from "@/components/shell/connection"
import { Button } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { DisabledReason, InlineMessage } from "@/components/ui/feedback"
import { Checkbox, Field, Input, Select } from "@/components/ui/field"
import { td, th } from "@/features/payroll/shared"
import { latinDigits, MONTHS, parseInteger } from "@/lib/format"
import { cn } from "@/lib/utils"

type Choice = {
  selected: boolean
  headerRow: string
  date: string
  description: string
  items: number[]
}

const text = (value: number | null) => (value === null ? "" : `${value}`)

const choiceOf = (sheet: OutlineSheet): Choice => ({
  selected: sheet.selected,
  headerRow: text(sheet.header_row),
  date: text(sheet.date_column),
  description: text(sheet.description_column),
  items: sheet.item_columns,
})

const headerOf = (sheet: OutlineSheet, headerRow: string): readonly string[] =>
  sheet.sample.find((row) => `${row.row}` === headerRow)?.cells ?? []

/** عمود اختير للتاريخ أو البيان لا يبقى عمود بند. */
const itemsOf = (choice: Choice): number[] =>
  choice.items.filter((index) => `${index}` !== choice.date && `${index}` !== choice.description)

/** ما ينقص ورقة مختارة، أو null حين تكتمل. */
function problemOf(sheet: OutlineSheet, choice: Choice): string | null {
  const row = parseInteger(choice.headerRow)
  if (row === null || row < 1 || row > sheet.rows) return "اكتب رقم صف العناوين كما في الورقة."
  if (!choice.date) return "اختر عمود التاريخ."
  if (itemsOf(choice).length === 0) return "اختر عمود بند واحداً على الأقل."
  return null
}

const layoutOf = (sheet: OutlineSheet, choice: Choice): SheetLayout => ({
  sheet: sheet.sheet,
  header_row: parseInteger(choice.headerRow) ?? 1,
  date_column: parseInteger(choice.date) ?? 1,
  description_column: parseInteger(choice.description),
  item_columns: itemsOf(choice),
})

function Sample({ sheet, choice }: { sheet: OutlineSheet; choice: Choice }) {
  const role = (index: number) =>
    `${index}` === choice.date
      ? "التاريخ"
      : `${index}` === choice.description
        ? "البيان"
        : choice.items.includes(index)
          ? "بند"
          : null
  return (
    <div
      tabIndex={0}
      role="region"
      aria-label={`أول صفوف ورقة ${sheet.sheet}`}
      className="overflow-x-auto rounded-md border border-border"
    >
      <table className="w-full border-collapse text-sm">
        <caption className="sr-only">{`أول صفوف ورقة ${sheet.sheet}`}</caption>
        <thead>
          <tr className="bg-surface-alt text-text-muted">
            <th scope="col" className={th}>
              الصف
            </th>
            {sheet.columns.map((column) => (
              <th key={column.index} scope="col" className={th}>
                <Code>{column.letter}</Code>
                {role(column.index) ? (
                  <span className="text-primary-strong"> · {role(column.index)}</span>
                ) : null}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {sheet.sample.map((row) => (
            <tr
              key={row.row}
              className={cn(
                "border-b border-border",
                `${row.row}` === choice.headerRow && "bg-row-selected font-semibold"
              )}
            >
              <th scope="row" className={`${td} text-start text-text-muted`}>
                <Code>{row.row}</Code>
              </th>
              {row.cells.map((cell, index) => (
                <td key={sheet.columns[index]?.index ?? index} className={td}>
                  <bdi className="whitespace-nowrap">{cell}</bdi>
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function SheetCard({
  sheet,
  choice,
  problem,
  onChange,
}: {
  sheet: OutlineSheet
  choice: Choice
  problem: string | null
  onChange: (patch: Partial<Choice>) => void
}) {
  const header = headerOf(sheet, choice.headerRow)
  const name = (index: number, letter: string) => {
    const title = header[index - 1]?.trim()
    return title ? `${title} (\u2066${letter}\u2069)` : `العمود \u2066${letter}\u2069`
  }
  const month = MONTHS.find(([value]) => value === `${sheet.month}`)?.[1]
  const options = sheet.columns.map((column) => (
    <option key={column.index} value={column.index}>
      {name(column.index, column.letter)}
    </option>
  ))
  return (
    <Card
      title={sheet.sheet}
      actions={
        <span className="text-sm text-text-muted">
          {month ? `${month} · ` : null}
          عدد الصفوف <Code>{sheet.rows}</Code>
        </span>
      }
    >
      <div className="flex flex-col gap-4">
        <Checkbox
          label="تُقرأ هذه الورقة"
          checked={choice.selected}
          onChange={(event) => onChange({ selected: event.target.checked })}
        />
        {choice.selected ? (
          <>
            <Sample sheet={sheet} choice={choice} />
            <div className="grid gap-4 md:grid-cols-3">
              <Field label="صف العناوين">
                {(props) => (
                  <Input
                    {...props}
                    dir="ltr"
                    inputMode="numeric"
                    className="text-end"
                    value={choice.headerRow}
                    onChange={(event) => onChange({ headerRow: latinDigits(event.target.value) })}
                  />
                )}
              </Field>
              <Field label="عمود التاريخ">
                {(props) => (
                  <Select
                    {...props}
                    value={choice.date}
                    onChange={(event) => onChange({ date: event.target.value })}
                  >
                    <option value="">اختر العمود</option>
                    {options}
                  </Select>
                )}
              </Field>
              <Field label="عمود البيان">
                {(props) => (
                  <Select
                    {...props}
                    value={choice.description}
                    onChange={(event) => onChange({ description: event.target.value })}
                  >
                    <option value="">بلا بيان</option>
                    {options}
                  </Select>
                )}
              </Field>
            </div>
            <fieldset className="flex flex-col gap-2">
              <legend className="mb-2 text-sm font-semibold text-text-secondary">
                أعمدة البنود
              </legend>
              <div className="grid gap-2 md:grid-cols-3">
                {sheet.columns
                  .filter(
                    ({ index }) => `${index}` !== choice.date && `${index}` !== choice.description
                  )
                  .map(({ index, letter }) => (
                    <Checkbox
                      key={index}
                      label={name(index, letter)}
                      checked={choice.items.includes(index)}
                      onChange={(event) =>
                        onChange({
                          items: event.target.checked
                            ? [...choice.items, index].sort((a, b) => a - b)
                            : choice.items.filter((item) => item !== index),
                        })
                      }
                    />
                  ))}
              </div>
            </fieldset>
            {problem ? <InlineMessage tone="warning">{problem}</InlineMessage> : null}
          </>
        ) : null}
      </div>
    </Card>
  )
}

function Form({
  batch,
  sheets,
  onParsed,
  children,
}: {
  batch: HistoryDetail
  sheets: OutlineSheet[]
  onParsed: () => void
  children?: React.ReactNode
}) {
  const offline = useOfflineReason()
  const [choices, setChoices] = React.useState(
    () => new Map(sheets.map((sheet) => [sheet.sheet, choiceOf(sheet)]))
  )
  const picked = sheets.flatMap((sheet) => {
    const choice = choices.get(sheet.sheet)
    return choice?.selected ? [{ sheet, choice }] : []
  })
  const incomplete = picked.find(({ sheet, choice }) => problemOf(sheet, choice) !== null)
  const parse = useHistoryMutation(
    () =>
      historyApi.parse(
        batch.id,
        picked.map(({ sheet, choice }) => layoutOf(sheet, choice))
      ),
    onParsed
  )
  const reason =
    offline ??
    (picked.length === 0
      ? "اختر ورقة واحدة على الأقل."
      : incomplete
        ? `ورقة «${incomplete.sheet.sheet}» لم تكتمل.`
        : null)
  const again = batch.status !== "UPLOADED"
  return (
    <>
      <div className="mx-auto flex w-full max-w-steps flex-1 flex-col gap-5">
        {sheets.map((sheet) => {
          const choice = choices.get(sheet.sheet) ?? choiceOf(sheet)
          return (
            <SheetCard
              key={sheet.sheet}
              sheet={sheet}
              choice={choice}
              problem={problemOf(sheet, choice)}
              onChange={(patch) =>
                setChoices((old) => new Map(old).set(sheet.sheet, { ...choice, ...patch }))
              }
            />
          )
        })}
      </div>
      <ActionBar
        status={
          parse.error && !again ? (
            <InlineMessage tone="danger">{errorMessage(parse.error)}</InlineMessage>
          ) : (
            <p>
              الأوراق المختارة: <Code>{picked.length}</Code> من <Code>{sheets.length}</Code>.
            </p>
          )
        }
      >
        {children}
        {again ? (
          <ActionDialog
            trigger="تحليل من جديد"
            triggerVariant="primary"
            title="تحليل الملف من جديد"
            description="تُمحى حركات هذه الدفعة وما راجعته منها، وتُقرأ الأوراق من جديد. ربط الأعمدة بالحسابات يبقى."
            confirmLabel="تحليل من جديد"
            mutation={parse}
            disabledReason={reason}
          />
        ) : (
          <DisabledReason reason={reason}>
            <Button loading={parse.isPending} onClick={() => parse.mutate(undefined)}>
              تحليل الأوراق
            </Button>
          </DisabledReason>
        )}
      </ActionBar>
    </>
  )
}

/** معاينة الأوراق وتأكيد أعمدتها قبل أن يُقرأ منها شيء (القسم 19.2). */
export function PreviewStep({
  batch,
  onParsed,
  children,
}: {
  batch: HistoryDetail
  onParsed: () => void
  children?: React.ReactNode
}) {
  const query = useHistoryOutline(batch.id, true)
  return query.data ? (
    <Form batch={batch} sheets={query.data.sheets} onParsed={onParsed}>
      {children}
    </Form>
  ) : (
    <div className="mx-auto w-full max-w-steps">
      <Card>
        <QueryState query={query} />
      </Card>
    </div>
  )
}
