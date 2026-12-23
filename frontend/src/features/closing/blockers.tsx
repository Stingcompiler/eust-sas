"use client"

import * as React from "react"
import Link from "next/link"

import type { ClosingBlocker } from "@/api/closing"
import { Amount, Code } from "@/components/amount"
import { InlineMessage } from "@/components/ui/feedback"
import { closingHref, linkClass } from "@/features/closing/shared"

type Ref = { code: string; name: string }

/** تفاصيل المانع في المخطط حرة الشكل، فتُقرأ برمزه. شكل لا يُعرف يكتفي برسالة الخادم. */
type Details = {
  accounts?: { account: Ref; months?: string[]; currency?: string; fc_balance?: string }[]
  items?: { item: Ref; available: string }[]
  years?: number[]
}

const TITLES: Record<string, string> = {
  FC_BALANCE_AT_YEAR_END: "رصيد عملة أجنبية في آخر يوم من السنة",
  RECONCILIATION_PENDING: "مطابقات بنك لم تُعتمد",
  BUDGET_ITEM_NEGATIVE: "بنود متاحها سالب",
  EARLIER_YEAR_OPEN: "سنة سابقة لم تُقفل",
}

/** إلى أين يذهب من يعالج المانع. */
function fix(blocker: ClosingBlocker, details: Details, year: number) {
  switch (blocker.code) {
    case "FC_BALANCE_AT_YEAR_END":
      return { href: "/currency/", label: "خزائن العملة الأجنبية" }
    case "RECONCILIATION_PENDING":
      return { href: "/banking/", label: "مطابقة البنك" }
    case "BUDGET_ITEM_NEGATIVE":
      return { href: `/budget/reserve/?year=${year}`, label: "مناقلة من الاحتياط" }
    case "EARLIER_YEAR_OPEN": {
      const earliest = details.years?.[0]
      return earliest ? { href: closingHref(earliest), label: `إقفال سنة ${earliest}` } : null
    }
    default:
      return null
  }
}

function Row({ of, children }: { of: Ref; children: React.ReactNode }) {
  return (
    <li className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 py-2">
      <span>
        <Code>{of.code}</Code> {of.name}
      </span>
      <span>{children}</span>
    </li>
  )
}

function Items({ blocker, details }: { blocker: ClosingBlocker; details: Details }) {
  const rows =
    blocker.code === "BUDGET_ITEM_NEGATIVE"
      ? details.items?.map((row) => (
          <Row key={row.item.code} of={row.item}>
            المتاح <Amount value={row.available} tone="danger" className="font-semibold" />
          </Row>
        ))
      : details.accounts?.map((row) => (
          <Row key={row.account.code} of={row.account}>
            {row.months ? (
              <span className="flex flex-wrap gap-x-3">
                {row.months.map((month) => (
                  <Code key={month}>{month}</Code>
                ))}
              </span>
            ) : row.fc_balance ? (
              <>
                <Amount value={row.fc_balance} className="font-semibold" />{" "}
                <Code>{row.currency ?? ""}</Code>
              </>
            ) : null}
          </Row>
        ))
  // المانع بلا سطور تكفيه رسالة الخادم.
  if (!rows?.length) return <p className="text-sm">{blocker.message}</p>
  return <ul className="flex flex-col divide-y divide-border text-sm">{rows}</ul>
}

const HINT: Record<string, string> = {
  FC_BALANCE_AT_YEAR_END:
    "يُحوَّل كله إلى الجنيه بتاريخ لا يتجاوز آخر يوم من السنة. تحويل وقع قبل نهايتها ولم يُسجَّل يُدخله مُعدّ السند إدخالاً متأخراً بتاريخه، قبل أي خروج آخر للعملة في السنة الجديدة.",
  RECONCILIATION_PENDING: "كل شهر مطلوب حتى نهاية السنة تُعتمد مطابقته، ومنه ما أُعيد فتحه.",
  BUDGET_ITEM_NEGATIVE: "تُغطّى من الاحتياط قبل الإقفال.",
}

/** ما يمنع المرحلة القادمة الآن (القسم 15.1، R37، R57). الخادم يعيد الفحص عند كل إجراء. */
export function Blockers({ blockers, year }: { blockers: ClosingBlocker[]; year: number }) {
  if (blockers.length === 0) {
    return <InlineMessage tone="success">الشروط مكتملة، ولا شيء يمنع الإقفال.</InlineMessage>
  }
  return (
    <ul aria-label="ما يمنع الإقفال" className="flex flex-col gap-5">
      {blockers.map((blocker) => {
        const details = (blocker.details ?? {}) as Details
        const link = fix(blocker, details, year)
        return (
          <li key={blocker.code} className="flex flex-col gap-1">
            <div className="flex flex-wrap items-baseline justify-between gap-3">
              <h3 className="text-base font-bold text-danger dark:text-danger-strong">
                <span aria-hidden="true">! </span>
                {TITLES[blocker.code] ?? "شرط لم يكتمل"}
              </h3>
              {link ? (
                <Link href={link.href} className={`${linkClass} text-sm`}>
                  {link.label}
                </Link>
              ) : null}
            </div>
            <Items blocker={blocker} details={details} />
            {HINT[blocker.code] ? (
              <p className="text-sm text-text-muted">{HINT[blocker.code]}</p>
            ) : null}
          </li>
        )
      })}
    </ul>
  )
}
