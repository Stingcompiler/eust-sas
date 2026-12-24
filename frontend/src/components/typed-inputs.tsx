"use client"

import * as React from "react"

import { Input, Select } from "@/components/ui/field"
import {
  formatDate,
  formatMoney,
  latinDigits,
  monthName,
  parseAmount,
  parseDate,
  shiftMonth,
  slashDate,
} from "@/lib/format"
import { cn } from "@/lib/utils"

type TypedProps = Omit<React.ComponentProps<"input">, "value" | "onChange" | "type"> & {
  value: string
  onChange: (text: string) => void
}

/**
 * حقل مبلغ (DESIGN_SYSTEM 7.2): بمحاذاة النهاية، يقبل الأرقام والفاصلة وينسّق عند الخروج منه.
 * قيمته نص كما كُتب، ويُحوَّل إلى نص الخادم عند الإرسال. لا رقم عائم (R64).
 */
export function AmountInput({
  value,
  onChange,
  onBlur,
  className,
  placeholder = "0.00",
  ...props
}: TypedProps) {
  return (
    <Input
      {...props}
      type="text"
      dir="ltr"
      inputMode="decimal"
      autoComplete="off"
      placeholder={placeholder}
      // الواجهة من اليمين، فنهاية السطر يسارها. الحقل نفسه ltr فمحاذاته البداية.
      className={cn("text-start", className)}
      value={value}
      onChange={(event) => onChange(latinDigits(event.target.value))}
      onBlur={(event) => {
        const amount = parseAmount(value)
        if (amount) onChange(formatMoney(amount))
        onBlur?.(event)
      }}
    />
  )
}

/** حقل تاريخ: يُكتب ويُعرض DD/MM/YYYY، اليوم أولاً (R14). لا منتقي متصفح يتبع لغة الجهاز. */
export function DateInput({
  value,
  onChange,
  onBlur,
  className,
  placeholder = "DD/MM/YYYY",
  ...props
}: TypedProps) {
  return (
    <Input
      {...props}
      type="text"
      dir="ltr"
      inputMode="numeric"
      autoComplete="off"
      placeholder={placeholder}
      className={cn("text-end", className)}
      value={value}
      onChange={(event) => {
        const text = latinDigits(event.target.value)
        // عند الإضافة وحدها: من يمسح شرطة لا تعود إليه.
        onChange(text.length > value.length ? slashDate(text) : text)
      }}
      onBlur={(event) => {
        const date = parseDate(value)
        if (date) onChange(formatDate(date))
        onBlur?.(event)
      }}
    />
  )
}

/**
 * اختيار شهر بأول يوم فيه كما ينتظره الخادم. القائمة `count` شهراً من `from` إلى الأمام، أو إلى
 * الخلف حين يكون العدد سالباً. وقيمة محفوظة خارجها تبقى ظاهرة.
 */
export function MonthSelect({
  value,
  onChange,
  from,
  count,
  placeholder = "اختر الشهر",
  ...props
}: Omit<React.ComponentProps<"select">, "value" | "onChange"> & {
  value: string
  onChange: (month: string) => void
  from: string
  count: number
  /** null: القائمة بلا خيار فارغ. */
  placeholder?: string | null
}) {
  const step = count < 0 ? -1 : 1
  const months: string[] = Array.from({ length: count * step }, (_, index) =>
    shiftMonth(from, index * step)
  )
  if (value && !months.includes(value)) months.unshift(value)
  return (
    <Select {...props} value={value} onChange={(event) => onChange(event.target.value)}>
      {placeholder === null ? null : <option value="">{placeholder}</option>}
      {months.map((month) => (
        <option key={month} value={month}>
          {monthName(month)}
        </option>
      ))}
    </Select>
  )
}
