"use client"

import * as React from "react"

import type { ReportFilter } from "@/api/reports"
import { DateInput } from "@/components/typed-inputs"
import { Combobox, type Option } from "@/components/ui/combobox"
import { Field, Input, Select } from "@/components/ui/field"
import { formatDate, parseDate, parseInteger } from "@/lib/format"

type Props = {
  filter: ReportFilter
  value: string
  error?: string
  onChange: (value: string) => void
}

/** حقل يُكتب فيه: يُطبَّق عند الخروج منه أو عند Enter، فلا يُسأل الخادم عن نصف تاريخ. */
function Typed({ filter, value, error, onChange }: Props) {
  const isDate = filter.kind === "date"
  const shown = isDate ? formatDate(value) : value
  const [text, setText] = React.useState(shown)
  const parsed = isDate ? parseDate(text) : text.trim()
  const invalid = isDate && text.trim() !== "" && parsed === null
  const apply = () => {
    // تاريخ مُسح يعود إلى افتراضي الخادم.
    const next = text.trim() === "" ? "" : parsed
    if (next !== null && next !== value) onChange(next)
  }
  return (
    <Field label={filter.label} error={invalid ? "اكتب التاريخ بصيغة يوم/شهر/سنة." : error}>
      {(props) => {
        const shared = {
          ...props,
          onBlur: apply,
          onKeyDown: (event: React.KeyboardEvent) => {
            if (event.key === "Enter") apply()
          },
        }
        return isDate ? (
          <DateInput {...shared} value={text} onChange={setText} />
        ) : (
          <Input
            {...shared}
            type="search"
            maxLength={200}
            value={text}
            onChange={(event) => setText(event.target.value)}
          />
        )
      }}
    </Field>
  )
}

function Pick({ filter, value, error, onChange }: Props) {
  const options: Option[] = React.useMemo(
    () =>
      filter.options.flatMap((option) => {
        const id = parseInteger(option.value)
        return id === null ? [] : [{ id, code: option.code || undefined, name: option.label }]
      }),
    [filter.options]
  )
  const applied = options.find((option) => String(option.id) === value) ?? null
  // الكتابة في المنتقي تلغي المختار. التقرير يبقى على المطبَّق حتى يُختار غيره أو يُمسح الحقل.
  const [editing, setEditing] = React.useState(false)
  return (
    <Field label={filter.label} error={error}>
      {(props) => (
        <Combobox
          {...props}
          value={editing ? null : applied}
          options={options}
          placeholder={filter.blank || "اكتب الرمز أو الاسم"}
          empty={
            options.length === 0 ? "لا خيارات متاحة." : "لا نتيجة. جرّب جزءاً من الاسم أو الرمز."
          }
          onChange={(option) => {
            setEditing(option === null)
            if (option) onChange(String(option.id))
          }}
          onUnresolved={(text) => {
            if (text) return
            setEditing(false)
            if (editing && filter.blank) onChange("")
          }}
        />
      )}
    </Field>
  )
}

/** حقل بحسب نوع المعامل كما وصفه الخادم. */
export function ReportFilterField(props: Props) {
  const { filter, value, error, onChange } = props
  if (filter.kind === "pick") return <Pick {...props} />
  if (filter.kind === "choice") {
    return (
      <Field label={filter.label} error={error}>
        {(field) => (
          <Select {...field} value={value} onChange={(event) => onChange(event.target.value)}>
            {filter.blank ? <option value="">{filter.blank}</option> : null}
            {filter.options.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </Select>
        )}
      </Field>
    )
  }
  // القيمة المطبَّقة مفتاح الحقل: ما يصل من الرابط أو الخادم يحل محل المكتوب.
  return <Typed key={value} {...props} />
}
