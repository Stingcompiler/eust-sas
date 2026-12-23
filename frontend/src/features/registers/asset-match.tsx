import Link from "next/link"

import { useAssetMatch, type AssetMatch } from "@/api/registers"
import { Amount, Code } from "@/components/amount"
import { QueryState } from "@/components/query-state"
import { buttonClass } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { InlineMessage, StatusBadge } from "@/components/ui/feedback"
import { td, tdEnd, th, thEnd } from "@/features/payroll/shared"
import { cn } from "@/lib/utils"

type MatchRow = AssetMatch["accounts"][number]

function MatchTable({ rows, match }: { rows: MatchRow[]; match?: AssetMatch }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse text-sm">
        <caption className="sr-only">مطابقة البطاقات بأرصدة الحسابات</caption>
        <thead>
          <tr className="bg-surface-alt text-text-muted">
            <th scope="col" className={th}>
              الحساب
            </th>
            <th scope="col" className={thEnd}>
              البطاقات
            </th>
            <th scope="col" className={thEnd}>
              تكلفة البطاقات
            </th>
            <th scope="col" className={thEnd}>
              رصيد الحساب
            </th>
            <th scope="col" className={thEnd}>
              الفرق
            </th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.account.id} className="border-b border-border">
              <td className={td}>
                <Code>{row.account.code}</Code> {row.account.name}
              </td>
              <td className={tdEnd}>
                <Code>{row.count}</Code>
              </td>
              <td className={tdEnd}>
                <Amount value={row.cards} />
              </td>
              <td className={tdEnd}>
                <Amount value={row.ledger} />
              </td>
              <td className={tdEnd}>
                <Amount value={row.difference} tone={row.larger ? "danger" : "secondary"} />
              </td>
            </tr>
          ))}
        </tbody>
        {match ? (
          <tfoot>
            <tr className="border-t-2 border-border-strong font-bold">
              <th scope="row" colSpan={2} className={cn(td, "text-start font-bold")}>
                المجموع
              </th>
              <td className={tdEnd}>
                <Amount value={match.cards_total} />
              </td>
              <td className={tdEnd}>
                <Amount value={match.ledger_total} />
              </td>
              <td />
            </tr>
          </tfoot>
        ) : null}
      </table>
    </div>
  )
}

/** فحص المطابقة (القسم 16.2، I7): مجموع البطاقات القائمة يساوي رصيد كل حساب أصل. */
export function AssetMatchCard({ query }: { query: ReturnType<typeof useAssetMatch> }) {
  const match = query.data
  const rows = match?.accounts.filter(
    (row) => row.count > 0 || row.larger || /[1-9]/.test(row.ledger)
  )
  return (
    <Card
      title="مطابقة البطاقات بالحسابات"
      actions={
        match ? (
          match.matched ? (
            <StatusBadge tone="success">مطابق</StatusBadge>
          ) : (
            <StatusBadge tone="danger">فيه فرق</StatusBadge>
          )
        ) : null
      }
    >
      {!match || !rows ? (
        <QueryState query={query} />
      ) : rows.length === 0 ? (
        <p className="text-sm text-text-muted">لا رصيد على حسابات الأصول ولا بطاقات.</p>
      ) : (
        <MatchTable rows={rows} match={match} />
      )}
    </Card>
  )
}

/** فرق سجل الأصول في لوحة التحكم: يظهر حين يوجد فرق، وحسابه ومقداره. */
export function AssetDifferenceCard() {
  const { data } = useAssetMatch()
  if (!data || data.matched) return null
  return (
    <Card
      title="فرق في سجل الأصول"
      actions={
        <Link href="/assets/" className={buttonClass("secondary")}>
          فتح السجل
        </Link>
      }
    >
      <div className="flex flex-col gap-4">
        <InlineMessage tone="danger">
          تكلفة البطاقات لا تساوي رصيد حسابها. راجع القيود والبطاقات على هذه الحسابات.
        </InlineMessage>
        <MatchTable rows={data.accounts.filter((row) => row.larger)} />
      </div>
    </Card>
  )
}
