"use client"

import * as React from "react"
import { useRouter, useSearchParams } from "next/navigation"

import { useReconciliation } from "@/api/banking"
import { useVoucher, useVoucherOptions } from "@/api/vouchers"
import { PageHeader } from "@/components/page"
import { QueryState } from "@/components/query-state"
import { Card } from "@/components/ui/card"
import { EmptyState } from "@/components/ui/feedback"
import { editHref } from "@/features/vouchers/shared"
import { VoucherForm } from "@/features/vouchers/voucher-form"
import { parseInteger } from "@/lib/format"
import { useQueryId } from "@/lib/use-query-id"

/** سند جديد (`?type=`) أو مسودة محفوظة (`?id=`)، بنموذج واحد لأنواع هذه المرحلة. */
export function VoucherEditScreen() {
  const router = useRouter()
  const id = useQueryId()
  const params = useSearchParams()
  const wanted = params.get("type")
  // أول حفظ يضع رقم المسودة في العنوان. النموذج نفسه يبقى مفتوحاً بما فيه.
  const [created, setCreated] = React.useState<number | null>(null)
  const isNew = id === null || id === created
  const options = useVoucherOptions("", "")
  const voucher = useVoucher(isNew ? null : id)

  // عمولة تُسجَّل من مطابقة شهرها: حسابها وربطها يأتيان منها.
  const from =
    id === null && wanted === "BANK_CHARGE"
      ? parseInteger(params.get("reconciliation") ?? "")
      : null
  const reconciliation = useReconciliation(from)

  const failed =
    options.error || !options.data
      ? options
      : // المسودة كما هي في الخادم الآن، لا كما قُرئت قبل فتحها. إن تعذرت القراءة تُفتح بما عندنا.
        !isNew && !(voucher.data && voucher.isFetchedAfterMount)
        ? voucher
        : from !== null && !reconciliation.data
          ? reconciliation
          : null
  if (failed || !options.data) {
    return (
      <>
        <PageHeader title="السند" />
        <Card>
          <QueryState query={failed ?? options} />
        </Card>
      </>
    )
  }
  const types = options.data.types
  const type = (types.find((row) => row.value === wanted) ?? types[0])?.value
  if (isNew && !type) {
    return (
      <>
        <PageHeader title="سند جديد" />
        <Card>
          <EmptyState title="إعداد السندات ليس من دورك">
            يعدّ سند الصرف محاسب المصروفات، وسند القبض محاسب الإيرادات، والقيد اليدوي المدير المالي.
          </EmptyState>
        </Card>
      </>
    )
  }
  return (
    <VoucherForm
      key={isNew ? "new" : id}
      initial={isNew ? null : (voucher.data ?? null)}
      preset={
        reconciliation.data
          ? {
              cash: String(reconciliation.data.account.id),
              reconciliation: String(reconciliation.data.id),
            }
          : undefined
      }
      type={type ?? "PAYMENT"}
      types={types}
      onSaved={(saved) => {
        if (id !== null) return
        setCreated(saved.id)
        router.replace(editHref(saved.id), { scroll: false })
      }}
    />
  )
}
