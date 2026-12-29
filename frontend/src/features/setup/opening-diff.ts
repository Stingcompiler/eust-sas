/** الفرق بين الأرصدة المكتوبة وما في الخادم حين يُحفظ القيد الافتتاحي من نافذة أخرى (القسم 8.3). */
import type { OpeningWrite } from "@/api/vouchers"
import { money, named, type Difference, type Shown } from "@/features/vouchers/draft-diff"

type Named = { code?: string; name: string } | null
export type ComparedRows = {
  rows: { key: string; account: Named; payee: Named }[]
  /** ما يُرسل، ومفتاح صف كل سطر فيه. */
  read: { body: { rows: OpeningWrite["rows"] }; keys: string[]; reason?: string }
}

export function openingDifferences(mine: ComparedRows, theirs: ComparedRows): Difference[] {
  const found: Difference[] = []
  const reason = ({ read }: ComparedRows): Shown | null =>
    read.reason ? { kind: "text", value: read.reason } : null
  if (reason(mine)?.value !== reason(theirs)?.value)
    found.push({ key: "reason", label: "سبب التصحيح", mine: reason(mine), theirs: reason(theirs) })
  const at = ({ rows, read }: ComparedRows, index: number) => ({
    row: rows.find((row) => row.key === read.keys[index]),
    body: read.body.rows[index],
  })
  const count = Math.max(mine.read.keys.length, theirs.read.keys.length)
  for (let index = 0; index < count; index += 1) {
    const [a, b] = [at(mine, index), at(theirs, index)]
    const label = (name: string) => `السطر ${index + 1}: ${name}`
    const compare = (name: string, title: string, x: Shown | null, y: Shown | null) => {
      if (x?.value !== y?.value)
        found.push({ key: `${index}-${name}`, label: label(title), mine: x, theirs: y })
    }
    const opaque = (name: string, title: string, x: unknown[] = [], y: unknown[] = []) => {
      if (JSON.stringify(x) !== JSON.stringify(y))
        found.push({
          key: `${index}-${name}`,
          label: label(title),
          mine: null,
          theirs: null,
          opaque: true,
        })
    }
    const rate = (value: string | null | undefined): Shown | null =>
      value ? { kind: "code", value } : null
    compare("account", "الحساب", named(a.row?.account), named(b.row?.account))
    compare("payee", "المستفيد", named(a.row?.payee), named(b.row?.payee))
    compare("amount", "الرصيد", money(a.body?.amount), money(b.body?.amount))
    compare("fc", "الرصيد بالعملة", money(a.body?.fc_amount), money(b.body?.fc_amount))
    compare("rate", "سعر الصرف", rate(a.body?.fx_rate), rate(b.body?.fx_rate))
    opaque("schedule", "الأقساط", a.body?.schedule, b.body?.schedule)
    opaque("assets", "الأصول", a.body?.assets, b.body?.assets)
  }
  return found
}
