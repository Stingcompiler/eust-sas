"use client"

import { useOpenAdvances, usePayableOvertime } from "@/api/payroll"
import { errorMessage } from "@/api/client"
import { useLeaseOptions } from "@/api/registers"
import { Select } from "@/components/ui/field"
import type { LineDraft } from "@/features/vouchers/draft"
import { asMoney, formatMoney, formatMonth, isZero, monthName, parseInteger } from "@/lib/format"

type CellProps = {
  "aria-label": string
  "aria-invalid"?: boolean
  "aria-describedby"?: string
}
type LinkProps = CellProps & {
  line: LineDraft
  onChange: (patch: Partial<LineDraft>) => void
}

const shown = (value: string) => `\u2066${formatMoney(asMoney(value))}\u2069`

/** سطر قبض على حساب السلف يُربط بسلفة بعينها (D42). القائمة سلف مستفيد السطر القائمة. */
export function AdvanceSelect({ line, onChange, ...aria }: LinkProps) {
  const query = useOpenAdvances(line.payee?.id ?? null)
  const rows = query.data ?? []
  const hint = !line.payee
    ? "اختر الموظف أولاً"
    : query.error
      ? errorMessage(query.error)
      : query.data && rows.length === 0
        ? "لا سلفة قائمة باسمه"
        : "اختر السلفة"
  return (
    <Select
      {...aria}
      value={line.advance ?? ""}
      disabled={!line.payee}
      onChange={(event) => onChange({ advance: parseInteger(event.target.value) })}
    >
      <option value="">{hint}</option>
      {rows.map((row) => (
        <option key={row.id} value={row.id}>
          {`رصيد ${shown(row.balance)} من ${shown(row.amount)}`}
        </option>
      ))}
    </Select>
  )
}

/**
 * سطر صرف على حساب الأجر الإضافي يُربط بأمره حين تصرفه السياسة بسند مستقل (القسم 10.2). اختيار
 * الأمر يملأ موظفه ومبلغه كما سُجّلا.
 */
export function OvertimeSelect({
  line,
  voucher,
  onChange,
  ...aria
}: LinkProps & { voucher: number | null }) {
  const query = usePayableOvertime(voucher)
  const rows = query.data ?? []
  // حتى تصل القائمة، أو بعد تغيّر السياسة: الأمر المحفوظ لا يختفي من سطره.
  const missing = line.order !== null && !rows.some((row) => row.id === line.order)
  if (rows.length === 0 && line.order === null) return null
  return (
    <Select
      {...aria}
      value={line.order ?? ""}
      onChange={(event) => {
        const order = rows.find((row) => row.id === parseInteger(event.target.value))
        onChange(
          order
            ? {
                order: order.id,
                payee: { id: order.employee.payee, name: order.employee.name },
                payeeText: "",
                amount: formatMoney(asMoney(order.amount)),
              }
            : { order: null }
        )
      }}
    >
      <option value="">أمر العمل الإضافي</option>
      {missing ? <option value={line.order ?? ""}>الأمر المربوط بهذا السطر</option> : null}
      {rows.map((row) => (
        <option key={row.id} value={row.id}>
          {`\u2066${row.order_ref}\u2069 · ${row.employee.name} · \u2066${formatMonth(row.month)}\u2069 · ${shown(row.amount)}`}
        </option>
      ))}
    </Select>
  )
}

/**
 * عقد السطر: في قبض الإيجار مع الشهر المدفوع عنه، وفي الأمانات عقد التأمين (القسم 16.1). اختيار
 * العقد يملأ المستأجر، واختيار الشهر يملأ الباقي من إيجاره.
 */
export function LeaseSelect({
  line,
  voucher,
  rent,
  onChange,
  monthProps,
  ...aria
}: LinkProps & {
  voucher: number | null
  rent: boolean
  monthProps: CellProps
}) {
  const query = useLeaseOptions(voucher)
  const rows = (query.data ?? []).filter(
    (row) => !line.payee || row.tenant.id === line.payee.id || row.id === line.lease?.id
  )
  // أمانة ليست تأمين مستأجر: لا عقد يُسأل عنه.
  if (!rent && rows.length === 0 && line.lease === null) return null
  const lease = rows.find((row) => row.id === line.lease?.id)
  const months = (lease?.months ?? []).filter(
    (row) => !isZero(row.remaining) || row.month === line.month
  )
  const hint = query.error
    ? errorMessage(query.error)
    : query.data && rows.length === 0
      ? "لا عقد سارياً"
      : rent
        ? "اختر عقد الإيجار"
        : "عقد التأمين، إن وُجد"
  return (
    <>
      <Select
        {...aria}
        value={line.lease?.id ?? ""}
        onChange={(event) => {
          const next = rows.find((row) => row.id === parseInteger(event.target.value))
          onChange(
            next
              ? {
                  lease: { id: next.id, name: `${next.tenant.name}، ${next.premises}` },
                  month: "",
                  payee: next.tenant,
                  payeeText: "",
                }
              : { lease: null, month: "" }
          )
        }}
      >
        <option value="">{hint}</option>
        {line.lease && !lease ? <option value={line.lease.id}>{line.lease.name}</option> : null}
        {rows.map((row) => (
          <option key={row.id} value={row.id}>
            {`${row.tenant.name}، ${row.premises}`}
          </option>
        ))}
      </Select>
      {rent && line.lease ? (
        <Select
          {...monthProps}
          value={line.month}
          onChange={(event) => {
            const month = months.find((row) => row.month === event.target.value)
            onChange({
              month: event.target.value,
              ...(month && !isZero(month.remaining)
                ? { amount: formatMoney(asMoney(month.remaining)) }
                : {}),
            })
          }}
        >
          <option value="">
            {lease && months.length === 0 ? "كل شهوره مدفوعة" : "الشهر المدفوع عنه"}
          </option>
          {line.month && !months.some((row) => row.month === line.month) ? (
            <option value={line.month}>{monthName(line.month)}</option>
          ) : null}
          {months.map((row) => (
            <option key={row.month} value={row.month}>
              {`${monthName(row.month)} · الباقي ${shown(row.remaining)}`}
            </option>
          ))}
        </Select>
      ) : null}
    </>
  )
}
