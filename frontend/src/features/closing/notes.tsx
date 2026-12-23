"use client"

import * as React from "react"
import Link from "next/link"

import type { ClosingNotes } from "@/api/closing"
import { Amount, Code, DateText } from "@/components/amount"
import { linkClass } from "@/features/closing/shared"
import { td, tdEnd, th, thEnd } from "@/features/payroll/shared"
import { VoucherBadge, voucherHref } from "@/features/vouchers/shared"
import { formatCount, isZero } from "@/lib/format"

const isEmpty = (notes: ClosingNotes) =>
  notes.custody.length === 0 &&
  notes.deductions.length === 0 &&
  notes.receivables.length === 0 &&
  notes.vouchers.length === 0

function Section({
  title,
  href,
  open,
  children,
}: {
  title: string
  href?: string
  open?: string
  children: React.ReactNode
}) {
  return (
    <section className="flex flex-col gap-2">
      <div className="flex flex-wrap items-baseline justify-between gap-3">
        <h3 className="text-base font-bold">{title}</h3>
        {href ? (
          <Link href={href} className={`${linkClass} text-sm`}>
            {open}
          </Link>
        ) : null}
      </div>
      <div className="overflow-x-auto">{children}</div>
    </section>
  )
}

function Table({
  caption,
  headers,
  children,
}: {
  caption: string
  headers: { label: string; end?: boolean }[]
  children: React.ReactNode
}) {
  return (
    <table className="w-full border-collapse text-sm">
      <caption className="sr-only">{caption}</caption>
      <thead>
        <tr className="bg-surface-alt text-text-muted">
          {headers.map((header) => (
            <th key={header.label} scope="col" className={header.end ? thEnd : th}>
              {header.label}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>{children}</tbody>
    </table>
  )
}

const row = "border-b border-border"

/**
 * ما يُعرض ولا يمنع (القسم 15.1)، بأرصدة آخر يوم من السنة. `links` بدونها لقطة محفوظة مع طلب:
 * تُعرض كما كانت، وروابطها إلى حالة اليوم تضلّل.
 */
export function Notes({ notes, links = true }: { notes: ClosingNotes; links?: boolean }) {
  if (isEmpty(notes)) {
    return (
      <p className="text-sm text-text-muted">
        لا عهد قائمة في <DateText value={notes.as_of} />، ولا استقطاعات غير مورَّدة، ولا ذمم، ولا
        سندات في المحطات.
      </p>
    )
  }
  const to = (href: string, open: string) => (links ? { href, open } : {})
  return (
    <div className="flex flex-col gap-5">
      {notes.custody.length > 0 ? (
        <Section title="عهد قائمة وأعمارها" {...to("/custody/", "العهد")}>
          <Table
            caption="العهد القائمة وأعمارها"
            headers={[
              { label: "أمين العهدة" },
              { label: "الرصيد", end: true },
              ...(notes.custody[0]?.ages ?? []).map((age) => ({ label: age.label, end: true })),
            ]}
          >
            {notes.custody.map((line) => (
              <tr key={line.custodian.id} className={row}>
                <td className={td}>
                  <span className="font-semibold">{line.custodian.name}</span>
                </td>
                <td className={`${tdEnd} font-semibold`}>
                  <Amount value={line.balance} />
                </td>
                {line.ages.map((age) => (
                  <td key={age.key} className={tdEnd}>
                    <Amount
                      value={age.amount}
                      tone={isZero(age.amount) ? "secondary" : undefined}
                    />
                  </td>
                ))}
              </tr>
            ))}
          </Table>
        </Section>
      ) : null}
      {notes.deductions.length > 0 ? (
        <Section title="استقطاعات لم تُورَّد" {...to("/deductions/due/", "الاستقطاعات غير المورَّدة")}>
          <Table
            caption="الاستقطاعات غير المورَّدة"
            headers={[{ label: "الحساب" }, { label: "الرصيد", end: true }]}
          >
            {notes.deductions.map((line) => (
              <tr key={line.account.code} className={row}>
                <td className={td}>
                  <Code>{line.account.code}</Code> {line.account.name}
                </td>
                <td className={tdEnd}>
                  <Amount value={line.balance} />
                </td>
              </tr>
            ))}
          </Table>
        </Section>
      ) : null}
      {notes.receivables.length > 0 ? (
        <Section title="ذمم مدينة" {...to("/receivables/", "الذمم المدينة")}>
          <Table
            caption="الذمم المدينة"
            headers={[
              { label: "الحساب" },
              { label: "المدينون", end: true },
              { label: "الرصيد", end: true },
            ]}
          >
            {notes.receivables.map((line) => (
              <tr key={line.account.code} className={row}>
                <td className={td}>
                  <Code>{line.account.code}</Code> {line.account.name}
                </td>
                <td className={tdEnd}>
                  <Code>{formatCount(line.debtors)}</Code>
                </td>
                <td className={tdEnd}>
                  <Amount value={line.balance} />
                </td>
              </tr>
            ))}
          </Table>
        </Section>
      ) : null}
      {notes.vouchers.length > 0 ? (
        <Section title="سندات ما زالت في المحطات">
          <Table
            caption="سندات ما زالت في المحطات"
            headers={[{ label: "السند" }, { label: "الحالة" }, { label: "الصافي", end: true }]}
          >
            {notes.vouchers.map((voucher) => (
              <tr key={voucher.id} className={row}>
                <td className={td}>
                  {/* سند حُفظ مع الطلب يُفتح أيضاً: رقمه لا يتغير، وحالته هنا كما كانت. */}
                  <Link href={voucherHref(voucher.id)} className={linkClass}>
                    {voucher.type_label}
                  </Link>
                  <span className="block text-text-muted">{voucher.description}</span>
                </td>
                <td className={td}>
                  <VoucherBadge status={voucher.status} label={voucher.status_label} />
                </td>
                <td className={tdEnd}>
                  <Amount value={voucher.net} />
                </td>
              </tr>
            ))}
          </Table>
        </Section>
      ) : null}
    </div>
  )
}
