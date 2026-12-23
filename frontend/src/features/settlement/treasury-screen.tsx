"use client"

import Link from "next/link"

import { useFcTreasury, type FcTreasury } from "@/api/settlement"
import { useVoucherOptions, type VoucherType } from "@/api/vouchers"
import { Amount, Code, DateText } from "@/components/amount"
import { PageHeader } from "@/components/page"
import { QueryState } from "@/components/query-state"
import { SummaryTile, SummaryTiles } from "@/components/summary-tile"
import { buttonClass } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { EmptyState, InlineMessage, StatusBadge } from "@/components/ui/feedback"
import { td, tdEnd, th, thEnd } from "@/features/payroll/shared"
import { ReportLink } from "@/features/reports/shared"
import { formatRate, isZero } from "@/lib/format"

function Accounts({ data }: { data: FcTreasury }) {
  return (
    <Card title="حسابات العملة">
      <div className="overflow-x-auto">
        <table className="w-full table-wide border-collapse text-sm">
          <caption className="sr-only">حسابات العملة الأجنبية</caption>
          <thead>
            <tr className="bg-surface-alt text-text-muted">
              <th scope="col" className={th}>
                الحساب
              </th>
              <th scope="col" className={thEnd}>
                الرصيد بالعملة
              </th>
              <th scope="col" className={thEnd}>
                سعر الخروج
              </th>
              <th scope="col" className={thEnd}>
                قيمته الدفترية بالجنيه
              </th>
            </tr>
          </thead>
          <tbody>
            {data.accounts.map((row) => (
              <tr key={row.account.id} className="border-b border-border">
                <td className={td}>
                  <Code>{row.account.code}</Code> {row.account.name}{" "}
                  {row.is_active ? null : <StatusBadge tone="neutral">معطَّل</StatusBadge>}
                </td>
                <td className={tdEnd}>
                  <Amount value={row.fc_balance} className="font-semibold" />{" "}
                  <Code>{row.currency}</Code>
                </td>
                <td className={tdEnd}>
                  {row.exit_rate !== null ? <Code>{formatRate(row.exit_rate)}</Code> : null}
                </td>
                <td className={tdEnd}>
                  <Amount value={row.book_balance} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="pt-3 text-sm text-text-muted">
        سعر الخروج متوسط ما دخل به الرصيد، وبه تخرج العملة من الدفاتر.
      </p>
    </Card>
  )
}

const MOVES: [VoucherType, string][] = [
  ["RECEIPT", "قبض بالعملة"],
  ["PAYMENT", "صرف بالعملة"],
]

/** خزينة العملة الأجنبية (الشاشة 13، القالب ج): الأرصدة، والمحتجز، وآخر موعد للتحويل. */
export function TreasuryScreen() {
  const query = useFcTreasury()
  const options = useVoucherOptions("", "")
  const data = query.data
  const creates = (type: VoucherType) =>
    options.data?.types.some((row) => row.value === type) ?? false
  const usable = data?.accounts.some((row) => row.is_active) ?? false
  const held = data?.holding && !isZero(data.holding.balance)
  return (
    <>
      <PageHeader
        title="العملة الأجنبية"
        description={
          data ? (
            <>
              أرصدة العملة وقيمتها الدفترية حتى <DateText value={data.as_of} />.
            </>
          ) : (
            "أرصدة العملة وقيمتها الدفترية."
          )
        }
        actions={
          usable ? (
            <>
              <ReportLink report="currency" />
              {MOVES.filter(([type]) => creates(type)).map(([type, label]) => (
                <Link
                  key={type}
                  href={`/vouchers/edit/?type=${type}`}
                  className={buttonClass("secondary")}
                >
                  {label}
                </Link>
              ))}
              {creates("FC_CONVERSION") ? (
                <Link href="/vouchers/edit/?type=FC_CONVERSION" className={buttonClass("primary")}>
                  تحويل إلى الجنيه
                </Link>
              ) : null}
            </>
          ) : null
        }
      />
      {!data ? (
        <Card>
          <QueryState query={query} />
        </Card>
      ) : data.accounts.length === 0 ? (
        <Card>
          <EmptyState title="لا حساب بعملة أجنبية">
            يضيفه المدير المالي في شجرة الحسابات بعملته.
          </EmptyState>
        </Card>
      ) : (
        <div className="flex flex-col gap-5">
          {held && data.convert_by ? (
            <InlineMessage tone="warning">
              في حساب المحتجز رصيد. آخر يوم لتحويل العملة الباقية{" "}
              <DateText value={data.convert_by} />.
            </InlineMessage>
          ) : null}
          {data.holding ? (
            <SummaryTiles label="العملة المحتجزة">
              <SummaryTile
                label={data.holding.account.name}
                value={<Amount value={data.holding.balance} />}
                hint={<Code>{data.holding.account.code}</Code>}
              />
            </SummaryTiles>
          ) : null}
          <Accounts data={data} />
        </div>
      )}
    </>
  )
}
