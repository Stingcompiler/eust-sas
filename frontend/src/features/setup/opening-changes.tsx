"use client"

import * as React from "react"
import Link from "next/link"

import { ApiError } from "@/api/client"
import { useOpening, type OpeningChange, type OpeningReversed, type Voucher } from "@/api/vouchers"
import { Amount, Code, DateTimeText } from "@/components/amount"
import { QueryState } from "@/components/query-state"
import { VoucherBadge, voucherHref } from "@/features/vouchers/shared"

const LINK = "font-semibold text-primary-strong underline-offset-2 hover:underline"

function ChangeName({ row }: { row: OpeningChange }) {
  return (
    <>
      <Code>{row.account.code}</Code> {row.account.name}
      {row.payee ? <span className="text-text-muted"> · {row.payee.name}</span> : null}
      {row.system ? <span className="block text-text-muted">يحسبه النظام</span> : null}
    </>
  )
}

/** بطاقات الأصول وأقساط السلف قد تختلف والأرصدة واحدة. */
function NoChange() {
  return (
    <p className="text-sm text-text-secondary">
      لا فرق في أرصدة الحسابات. الاختلاف، إن وُجد، في بطاقات الأصول أو أقساط السلف.
    </p>
  )
}

/** رصيد كل حساب في القيد المرحَّل وفي تصحيحه، والفرق. الثلاثة من الخادم (R64). */
export function OpeningChangesTable({ changes }: { changes: OpeningChange[] }) {
  const head = "px-3 py-2 font-semibold"
  if (!changes.some((row) => row.changed)) return <NoChange />
  return (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse text-sm">
        <caption className="sr-only">الأرصدة قبل التصحيح وبعده</caption>
        <thead>
          <tr className="bg-surface-alt text-text-muted">
            <th scope="col" className={`${head} text-start`}>
              الحساب
            </th>
            <th scope="col" className={`${head} text-end`}>
              قبل التصحيح
            </th>
            <th scope="col" className={`${head} text-end`}>
              بعده
            </th>
            <th scope="col" className={`${head} text-end`}>
              الفرق
            </th>
          </tr>
        </thead>
        <tbody>
          {changes.map((row) => (
            <tr key={`${row.account.id}-${row.payee?.id ?? 0}`} className="border-b border-border">
              <th scope="row" className="px-3 py-2 text-start font-regular">
                <ChangeName row={row} />
              </th>
              <td className="px-3 py-2 text-end">
                <Amount value={row.before} />
              </td>
              <td className="px-3 py-2 text-end">
                <Amount value={row.after} />
              </td>
              <td className="px-3 py-2 text-end">
                {row.changed ? (
                  <Amount value={row.difference} className="font-bold" />
                ) : (
                  <span className="text-text-muted">بلا تغيير</span>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

/** ما تغيّر وحده، تحت بعضه: لوحة صندوق الوارد أضيق من جدول بأربعة أعمدة. */
function OpeningChangesList({ changes }: { changes: OpeningChange[] }) {
  const changed = changes.filter((row) => row.changed)
  if (changed.length === 0) return <NoChange />
  return (
    <ul aria-label="ما يغيّره التصحيح" className="flex flex-col divide-y divide-border text-sm">
      {changed.map((row) => (
        <li key={`${row.account.id}-${row.payee?.id ?? 0}`} className="flex flex-col gap-1 py-2">
          <span className="font-semibold">
            <ChangeName row={row} />
          </span>
          {(
            [
              ["قبل التصحيح", row.before],
              ["بعده", row.after],
              ["الفرق", row.difference],
            ] as const
          ).map(([label, value]) => (
            <span key={label} className="flex items-baseline justify-between gap-3">
              <span className="text-text-muted">{label}</span>
              <Amount value={value} className={label === "الفرق" ? "font-bold" : undefined} />
            </span>
          ))}
        </li>
      ))}
    </ul>
  )
}

/** قيد عُكس: رقم قيده وقيد عكسه، وما حل محله وسببه. */
function ReversedFacts({ row }: { row: OpeningReversed }) {
  return (
    <>
      <span>
        القيد <Code>{`${row.entry_number}/${row.year}`}</Code>
        {row.reversal_entry_number !== null ? (
          <>
            {" "}
            عكسه القيد <Code>{`${row.reversal_entry_number}/${row.year}`}</Code>
          </>
        ) : null}
        {row.reversed_at ? (
          <>
            {" "}
            في <DateTimeText value={row.reversed_at} />
          </>
        ) : null}
        .
      </span>
      {row.replaced_by !== null ? (
        <span>
          حل محله{" "}
          <Link href={voucherHref(row.replaced_by)} className={LINK}>
            {row.replaced_by_number !== null ? (
              <>
                السند <Code>{`${row.replaced_by_number}/${row.year}`}</Code>
              </>
            ) : (
              "سند التصحيح"
            )}
          </Link>
          .
        </span>
      ) : null}
      {row.reason ? <span className="text-text-secondary">السبب: {row.reason}</span> : null}
    </>
  )
}

/** القيود الافتتاحية التي عُكست بتصحيحها: تبقى مقروءة ولا تُحذف. */
export function OpeningReversedList({ rows }: { rows: OpeningReversed[] }) {
  if (rows.length === 0) return null
  return (
    <div className="flex flex-col gap-2 border-t border-border pt-4">
      <h3 className="text-sm font-semibold text-text-secondary">قيود افتتاحية عُكست</h3>
      <ul aria-label="قيود افتتاحية عُكست" className="flex flex-col divide-y divide-border text-sm">
        {rows.map((row) => (
          <li key={row.id} className="flex flex-col gap-1 py-2">
            <span className="flex flex-wrap items-center justify-between gap-2">
              <Link href={voucherHref(row.id)} className={LINK}>
                السند <Code>{`${row.number}/${row.year}`}</Code>
              </Link>
              <span className="flex items-center gap-3">
                <Amount value={row.total} />
                <VoucherBadge status={row.status} label={row.status_label} />
              </span>
            </span>
            <ReversedFacts row={row} />
          </li>
        ))}
      </ul>
    </div>
  )
}

/** السند تصحيح للأرصدة الافتتاحية لم يُرحَّل، أو قيد افتتاحي عُكس. */
export const hasOpeningTrail = (voucher: Voucher): boolean =>
  voucher.journal_purpose === "OPENING" &&
  (voucher.status === "REVERSED" ||
    (voucher.corrects_voucher !== null && !["PAID", "CANCELLED"].includes(voucher.status)))

/**
 * ما يراه المراجع والعميد قبل توقيع التصحيح: كل رصيد قبله وبعده والفرق. وعلى القيد المعكوس: ما عكسه
 * وما حل محله. من يقرأ السند ولا يقرأ الأرصدة الافتتاحية يبقى له سطور السند وقيده.
 */
export function OpeningTrail({
  voucher,
  compact = false,
  frame,
}: {
  voucher: Voucher
  compact?: boolean
  frame: (title: string, content: React.ReactNode) => React.ReactNode
}) {
  const query = useOpening()
  const reversed = voucher.status === "REVERSED"
  const title = reversed ? "عكس القيد الافتتاحي" : "الأرصدة قبل التصحيح وبعده"
  if (query.error instanceof ApiError && query.error.status === 403) return null
  if (!query.data) return frame(title, <QueryState query={query} />)
  if (reversed) {
    const row = query.data.reversed.find((item) => item.id === voucher.id)
    return row
      ? frame(
          title,
          <p className="flex flex-col gap-1 text-sm">
            <ReversedFacts row={row} />
          </p>
        )
      : null
  }
  const correction = query.data.correction
  if (correction?.voucher.id !== voucher.id) return null
  return frame(
    title,
    compact ? (
      <OpeningChangesList changes={correction.changes} />
    ) : (
      <OpeningChangesTable changes={correction.changes} />
    )
  )
}
