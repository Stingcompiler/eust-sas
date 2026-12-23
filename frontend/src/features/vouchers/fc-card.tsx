import type { FcMove } from "@/api/vouchers"
import { Amount, Code } from "@/components/amount"
import { Card } from "@/components/ui/card"
import { asMoney, formatMoney, formatRate, isZero } from "@/lib/format"

/** ما يحرّكه السند على حساب العملة الأجنبية (القسم 13.2). كل رقم من حسبة الخادم (R64). */
export function FcCard({ move, busy = false }: { move: FcMove; busy?: boolean }) {
  const row = "flex items-baseline justify-between gap-3 text-sm"
  const rate = (value: string) => <Code>{formatRate(value)}</Code>
  return (
    <Card title="حركة العملة الأجنبية" aria-busy={busy || undefined}>
      <dl className="flex flex-col gap-2">
        <div className={row}>
          <dt className="text-text-secondary">المبلغ بالعملة</dt>
          <dd className="text-figure font-semibold">
            <Code>{`${formatMoney(asMoney(move.fc_amount))} ${move.currency}`}</Code>
          </dd>
        </div>
        <div className={row}>
          <dt className="text-text-secondary">سعر الصرف</dt>
          <dd>{rate(move.fx_rate)}</dd>
        </div>
        <div className={row}>
          <dt className="text-text-secondary">القيمة بالجنيه</dt>
          <dd>
            <Amount value={move.value} />
          </dd>
        </div>
        {move.exit_rate !== null && move.book !== null ? (
          <>
            <div className={`${row} border-t border-border pt-2`}>
              <dt className="text-text-secondary">سعر الخروج</dt>
              <dd>{rate(move.exit_rate)}</dd>
            </div>
            <div className={row}>
              <dt className="text-text-secondary">ما يخرج من الدفاتر</dt>
              <dd>
                <Amount value={move.book} />
              </dd>
            </div>
          </>
        ) : null}
        {move.difference !== null ? (
          <div className={`${row} font-bold`}>
            <dt>فرق السعر</dt>
            <dd>
              <Amount value={move.difference} />
            </dd>
          </div>
        ) : null}
      </dl>
      {move.difference !== null && !isZero(move.difference) ? (
        <p className="pt-3 text-sm text-text-muted">
          الفرق يبقى على حساب العملة المحتجزة، ولا يُسجَّل إيراداً ولا مصروفاً.
        </p>
      ) : null}
    </Card>
  )
}
