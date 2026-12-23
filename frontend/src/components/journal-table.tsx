import type { EntryLine } from "@/api/vouchers"
import { Amount, Code } from "@/components/amount"
import { formatRate } from "@/lib/format"

const NOTHING = "0.00"

/** جانب بلا مبلغ يبقى فارغاً. المقارنة بنص الخادم نفسه، لا بقيمة محسوبة. */
function Side({ value }: { value: string }) {
  return value === NOTHING ? null : <Amount value={value} />
}

/**
 * جدول القيد (DESIGN_SYSTEM 7.2): الحساب، مدين، دائن، والمجموع. سطوره ومجموعه من الخادم (R64)،
 * والمجموع لا يُعرض إلا لقيد متوازن.
 */
export function JournalTable({
  caption,
  lines,
  total,
}: {
  caption: string
  lines: EntryLine[]
  total?: string | null
}) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse text-sm">
        <caption className="sr-only">{caption}</caption>
        <thead>
          <tr className="bg-surface-alt text-text-muted">
            <th scope="col" className="px-3 py-2 text-start font-semibold">
              الحساب
            </th>
            <th scope="col" className="px-3 py-2 text-end font-semibold">
              مدين
            </th>
            <th scope="col" className="px-3 py-2 text-end font-semibold">
              دائن
            </th>
          </tr>
        </thead>
        <tbody>
          {lines.map((line) => (
            <tr key={line.line_no} className="border-b border-border">
              <td className="px-3 py-2">
                <Code>{line.account.code}</Code> {line.account.name}
                {line.payee ? <span className="text-text-muted"> · {line.payee.name}</span> : null}
                {line.fc_amount && line.fx_rate ? (
                  <span className="block text-text-muted">
                    بالعملة <Amount value={line.fc_amount} /> بسعر{" "}
                    <Code>{formatRate(line.fx_rate)}</Code>
                  </span>
                ) : null}
              </td>
              <td className="px-3 py-2 text-end">
                <Side value={line.debit} />
              </td>
              <td className="px-3 py-2 text-end">
                <Side value={line.credit} />
              </td>
            </tr>
          ))}
        </tbody>
        {total ? (
          <tfoot>
            <tr className="border-t-2 border-border-strong font-bold">
              <th scope="row" className="px-3 py-2 text-start font-bold">
                المجموع
              </th>
              <td className="px-3 py-2 text-end">
                <Amount value={total} />
              </td>
              <td className="px-3 py-2 text-end">
                <Amount value={total} />
              </td>
            </tr>
          </tfoot>
        ) : null}
      </table>
    </div>
  )
}
