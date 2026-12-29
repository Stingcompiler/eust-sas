"use client"

import * as React from "react"
import Link from "next/link"

import { useVoucher } from "@/api/vouchers"
import { Amount, Code, DateText } from "@/components/amount"
import { ApprovalPathList } from "@/components/approval-path"
import { BudgetPosition } from "@/components/budget-position"
import { QueryState } from "@/components/query-state"
import { Card } from "@/components/ui/card"
import { InlineMessage } from "@/components/ui/feedback"
import { runHref } from "@/features/payroll/shared"
import { hasOpeningTrail, OpeningTrail } from "@/features/setup/opening-changes"
import { HoldNotice } from "@/features/vouchers/budget"
import { DeductionNote, RecheckNotice } from "@/features/vouchers/deductions"
import { isShort, VoucherBadge, VoucherName, voucherHref } from "@/features/vouchers/shared"
import { VoucherActions } from "@/features/vouchers/voucher-actions"

/**
 * لوحة السند بجانب القائمة وصندوق الوارد (القالب ب): حالته ومبلغه وموقف بنوده ومساره
 * وإجراءاته.
 */
export function VoucherPanel({ id }: { id: number }) {
  const query = useVoucher(id)
  const [outcome, setOutcome] = React.useState<string | null>(null)
  const voucher = query.data
  if (!voucher) {
    return (
      <Card>
        <QueryState query={query} />
      </Card>
    )
  }
  const short = isShort(voucher.path)
  return (
    <Card aria-label="السند المحدد">
      <div className="flex flex-col gap-4">
        <div className="flex flex-col gap-1">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <h2 className="min-w-0 flex-1 text-lg font-bold">{voucher.description}</h2>
            <VoucherBadge status={voucher.status} label={voucher.status_label} />
          </div>
          <p className="text-sm text-text-muted">
            <VoucherName voucher={voucher} /> · نسخة <Code>{String(voucher.version)}</Code>
            {voucher.payment_order_no !== null ? (
              <>
                {" "}
                · إذن الصرف{" "}
                <Code>{`${voucher.payment_order_no}/${voucher.payment_order_year}`}</Code>
              </>
            ) : null}{" "}
            · أعدّه {voucher.created_by} في <DateText value={voucher.date} />
          </p>
        </div>
        {outcome ? <InlineMessage tone="success">{outcome}</InlineMessage> : null}
        <RecheckNotice voucher={voucher} />
        <HoldNotice voucher={voucher} />
        <p className="flex items-baseline justify-between gap-3">
          <span className="text-sm text-text-secondary">
            {["PAYMENT", "ADVANCE", "PAYROLL"].includes(voucher.type) ? "الصافي" : "المبلغ"}
          </span>
          <Amount value={voucher.net_total} className="text-figure font-semibold" />
        </p>
        <DeductionNote preview={voucher.preview} />
        {voucher.preview.budget.map((row) => (
          <BudgetPosition key={row.item.id} row={row} className="rounded-md bg-surface-alt p-4" />
        ))}
        {hasOpeningTrail(voucher) ? (
          <OpeningTrail
            voucher={voucher}
            compact
            frame={(title, content) => (
              <div>
                <h3 className="pb-1 text-sm font-semibold text-text-secondary">{title}</h3>
                {content}
              </div>
            )}
          />
        ) : null}
        <div>
          <h3 className="pb-1 text-sm font-semibold text-text-secondary">مسار الاعتماد</h3>
          <ApprovalPathList route={voucher.route} confirms={short} />
        </div>
        <Link
          href={
            voucher.payroll_run !== null ? runHref(voucher.payroll_run) : voucherHref(voucher.id)
          }
          className="self-start text-sm font-semibold text-primary-strong underline underline-offset-2"
        >
          {voucher.payroll_run !== null
            ? "فتح الكشف: مطابقته وتغييرات الهيكل"
            : "عرض السند كاملاً ومرفقاته"}
        </Link>
        {voucher.actions.length > 0 ? (
          <div className="panel-actions flex flex-col gap-2 border-t border-border bg-surface pt-4">
            <VoucherActions voucher={voucher} onOutcome={setOutcome} stacked />
          </div>
        ) : null}
      </div>
    </Card>
  )
}
