import Link from "next/link"

import type { Reversal } from "@/api/reversals"
import { Amount, Code, DateText, DateTimeText } from "@/components/amount"
import { Detail } from "@/features/access-shared"
import { td, tdEnd, th, thEnd } from "@/features/payroll/shared"
import { VoucherName, voucherHref } from "@/features/vouchers/shared"
import { cn } from "@/lib/utils"

const linkClass = "font-semibold text-primary-strong underline-offset-2 hover:underline"

export function ReversalFacts({ reversal: row }: { reversal: Reversal }) {
  return (
    <dl className="grid grid-cols-2 gap-4">
      <Detail label="السند">
        <Link href={voucherHref(row.voucher.id)} className={linkClass}>
          <VoucherName voucher={row.voucher} />
        </Link>
      </Detail>
      <Detail label="النطاق">{row.scope_label}</Detail>
      {row.target_account ? (
        <Detail label="الحساب الصحيح">
          <Code>{row.target_account.code}</Code> {row.target_account.name}
        </Detail>
      ) : null}
      {row.recovered_to_account ? (
        <Detail label="استُلم في">
          <Code>{row.recovered_to_account.code}</Code> {row.recovered_to_account.name}
        </Detail>
      ) : null}
      {row.debtor ? <Detail label="يُحمَّل الذمة">{row.debtor.name}</Detail> : null}
      {row.net_amount !== null ? (
        <Detail label="الصافي بعد الاستقطاع">
          <Amount value={row.net_amount} className="font-semibold" />
        </Detail>
      ) : null}
      {row.entry_date ? (
        <Detail label="تاريخ القيد العكسي">
          <DateText value={row.entry_date} />
        </Detail>
      ) : null}
      <Detail label="السبب" wide>
        {row.reason}
      </Detail>
    </dl>
  )
}

/** ما يُعكس: سطور السند، أو موظفو الكشف. المجموع من الخادم. */
export function ReversalLines({ reversal: row }: { reversal: Reversal }) {
  const partial = row.lines.some((line) => line.amount !== line.line_amount)
  return (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse text-sm">
        <caption className="sr-only">ما يُعكس</caption>
        <thead>
          <tr className="bg-surface-alt text-text-muted">
            <th scope="col" className={th}>
              البيان
            </th>
            {partial ? (
              <th scope="col" className={thEnd}>
                مبلغ السطر
              </th>
            ) : null}
            <th scope="col" className={thEnd}>
              المعكوس
            </th>
          </tr>
        </thead>
        <tbody>
          {row.lines.map((line) => (
            <tr key={line.voucher_line ?? `e${line.employee}`} className="border-b border-border">
              <td className={td}>
                {line.account ? (
                  <>
                    <Code>{line.account.code}</Code> {line.account.name}
                    {line.payee ? (
                      <span className="block text-text-muted">{line.payee.name}</span>
                    ) : null}
                  </>
                ) : (
                  line.payee?.name
                )}
                {line.assets.length > 0 ? (
                  <ul aria-label="بطاقات الأصول" className="flex flex-col pt-1 text-text-secondary">
                    {line.assets.map((share) => (
                      <li key={share.asset} className="flex flex-wrap items-baseline gap-x-2">
                        <span>{share.description}</span>
                        {share.serial_no ? <Code>{share.serial_no}</Code> : null}
                        <span className="font-semibold">{share.kind_label}</span>
                        <Amount value={share.amount} />
                      </li>
                    ))}
                  </ul>
                ) : null}
              </td>
              {partial ? (
                <td className={tdEnd}>
                  <Amount value={line.line_amount} tone="secondary" />
                </td>
              ) : null}
              <td className={tdEnd}>
                <Amount value={line.amount} />
              </td>
            </tr>
          ))}
        </tbody>
        <tfoot>
          <tr className="border-t-2 border-border-strong font-bold">
            <th scope="row" colSpan={partial ? 2 : 1} className={cn(td, "text-start font-bold")}>
              المجموع
            </th>
            <td className={tdEnd}>
              <Amount value={row.amount} />
            </td>
          </tr>
        </tfoot>
      </table>
    </div>
  )
}

type Step = { task: string; by: string | null; at: string | null }

/** من قدّم الطلب ومن وافق عليه، وما بقي. */
export function ReversalSteps({ reversal: row }: { reversal: Reversal }) {
  const steps: Step[] = [
    { task: "قدّم الطلب", by: row.requested_by, at: row.requested_at },
    { task: "المدير المالي", by: row.fm_approved_by, at: row.fm_approved_at },
    { task: "المراجع الداخلي", by: row.auditor_approved_by, at: row.auditor_approved_at },
    ...(row.case === "RECOVERED"
      ? [
          {
            task: "أمين الخزينة، استلام النقد",
            by: row.received_by,
            at: row.received_by ? row.posted_at : null,
          },
        ]
      : []),
  ]
  const rejected = row.status === "REJECTED"
  return (
    <ol aria-label="خطوات الطلب" className="flex flex-col divide-y divide-border text-sm">
      {steps
        .filter((step) => step.by !== null || !rejected)
        .map((step) => (
          <li key={step.task} className="flex flex-col py-2">
            <span className="font-semibold">{step.task}</span>
            {step.by ? (
              <span className="text-text-secondary">
                {step.by}
                {step.at ? (
                  <>
                    {" "}
                    · <DateTimeText value={step.at} />
                  </>
                ) : null}
              </span>
            ) : (
              <span className="text-text-muted">بالانتظار</span>
            )}
          </li>
        ))}
      {rejected ? (
        <li className="flex flex-col gap-1 py-2">
          <span className="font-semibold">أنهاه {row.rejected_by}</span>
          <span>{row.rejection_reason}</span>
        </li>
      ) : null}
    </ol>
  )
}
