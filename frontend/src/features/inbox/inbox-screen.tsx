"use client"

import * as React from "react"

import {
  useInbox,
  useVoucherMutation,
  voucherApi,
  type BulkApproveResponse,
  type InboxItem,
} from "@/api/vouchers"
import { ActionDialog } from "@/components/action-dialog"
import { Amount } from "@/components/amount"
import { DataTable, rowsOf, type Column } from "@/components/data-table"
import { PageHeader } from "@/components/page"
import { useOfflineReason } from "@/components/shell/connection"
import { Card } from "@/components/ui/card"
import { InlineMessage } from "@/components/ui/feedback"
import { ListWithPanel } from "@/features/access-shared"
import { VoucherBadge, VoucherName } from "@/features/vouchers/shared"
import { VoucherPanel } from "@/features/vouchers/voucher-panel"
import { formatAge, voucherCount } from "@/lib/format"

/** أقصى ما يقبله الخادم في طلب واحد. */
const BULK_LIMIT = 50

/** سند ورقي يلزمه تاريخ توقيعه، فيُعتمد من لوحته وحده. */
const canPick = (row: InboxItem) => row.actions.includes("APPROVE") && !row.late_entry

type Result = { response: BulkApproveResponse; names: Record<number, string> }

/** نتيجة الاعتماد الجماعي سنداً سنداً: كل واحد نُفِّذ في معاملة مستقلة. */
function BulkResult({ result }: { result: Result }) {
  const { approved, refused, results } = result.response
  return (
    <div className="mb-4 flex flex-col gap-2">
      {approved > 0 ? (
        <InlineMessage tone="success">
          سُجلت موافقتك على {voucherCount(approved)}، وانتقل كل سند إلى محطته التالية.
        </InlineMessage>
      ) : null}
      {refused > 0 ? (
        <InlineMessage tone="danger">
          <p>لم يُعتمد {voucherCount(refused)}:</p>
          <ul className="flex flex-col gap-1">
            {results
              .filter((row) => !row.ok)
              .map((row) => (
                <li key={row.id}>
                  {result.names[row.id]}: {row.message}
                </li>
              ))}
          </ul>
        </InlineMessage>
      ) : null}
    </div>
  )
}

/** صندوق الوارد (الشاشة 3، القالب ب): ما يقف عند المستخدم، الأقدم أولاً. */
export function InboxScreen() {
  const offline = useOfflineReason()
  const query = useInbox()
  const rows = rowsOf(query)
  const [opened, setOpened] = React.useState<number | null>(null)
  const [checked, setChecked] = React.useState<ReadonlySet<number>>(new Set())
  const [result, setResult] = React.useState<Result | null>(null)

  // ما خرج من الصندوق بعد إعادة قراءته خرج من التحديد.
  const chosen = rows.filter((row) => checked.has(row.id) && canPick(row))
  const approve = useVoucherMutation(
    () => voucherApi.approveMany(chosen),
    (response) => {
      setResult({
        response,
        names: Object.fromEntries(chosen.map((row) => [row.id, row.description])),
      })
      setChecked(new Set())
    }
  )
  const oldest = rows[0]
  const toggle = (id: number) => {
    const next = new Set(checked)
    if (!next.delete(id)) next.add(id)
    setResult(null)
    setChecked(next)
  }

  const columns: Column<InboxItem>[] = [
    {
      key: "pick",
      header: "تحديد",
      cell: (row) => {
        const can = canPick(row)
        return (
          <input
            type="checkbox"
            className="size-icon accent-primary"
            aria-label={
              can
                ? `تحديد ${row.description}`
                : row.late_entry
                  ? `${row.description}: إدخال متأخر، يُعتمد من لوحته بتاريخ توقيعه على الورق`
                  : `${row.description}: يُنفَّذ من لوحته لا بالموافقة الجماعية`
            }
            checked={can && checked.has(row.id)}
            disabled={!can || approve.isPending || Boolean(offline)}
            onClick={(event) => event.stopPropagation()}
            onChange={() => toggle(row.id)}
          />
        )
      },
    },
    {
      key: "voucher",
      header: "السند",
      cell: (row) => (
        <div className="flex flex-col items-start">
          <button
            type="button"
            className="text-start font-semibold underline-offset-2 hover:underline"
            onClick={(event) => {
              event.stopPropagation()
              setOpened(row.id)
            }}
          >
            {row.description}
          </button>
          <span className="text-text-muted">
            <VoucherName voucher={row} /> · {row.created_by}
          </span>
        </div>
      ),
    },
    {
      key: "net",
      header: "الصافي",
      align: "end",
      cell: (row) => <Amount value={row.net_total} />,
    },
    { key: "age", header: "عمره", cell: (row) => formatAge(row.age_days) },
    {
      key: "status",
      header: "الحالة",
      cell: (row) => <VoucherBadge status={row.status} label={row.status_label} />,
    },
  ]

  return (
    <>
      <PageHeader
        title="صندوق الوارد"
        description={
          oldest ? (
            <>
              {query.hasNextPage ? "أكثر من " : null}
              {voucherCount(rows.length)} عندك. أقدمها وصل {ageText(oldest.age_days)}.
            </>
          ) : (
            "السندات التي تنتظر توقيعك، وما أُعيد إليك منها."
          )
        }
        actions={
          chosen.length > 0 ? (
            <>
              <p className="text-sm text-text-secondary">
                المحدد: {voucherCount(chosen.length)}، كل سند يُعتمد في معاملة مستقلة
              </p>
              <ActionDialog
                trigger="موافقة على المحدد"
                triggerVariant="primary"
                title={`الموافقة على ${voucherCount(chosen.length)}`}
                description="توقّع على كل سند بنسخته المعروضة هنا. سند تغيّر منذ قراءته يُرفض وحده، ويمضي الباقي."
                confirmLabel="أوافق على المحدد"
                mutation={approve}
                disabledReason={
                  offline ??
                  (chosen.length > BULK_LIMIT
                    ? `حدد ${voucherCount(BULK_LIMIT)} على الأكثر في المرة.`
                    : null)
                }
              >
                <ul className="flex flex-col gap-1 text-sm">
                  {chosen.map((row) => (
                    <li key={row.id} className="flex justify-between gap-3">
                      <span className="min-w-0 truncate">{row.description}</span>
                      <Amount value={row.net_total} />
                    </li>
                  ))}
                </ul>
              </ActionDialog>
            </>
          ) : null
        }
      />
      {result ? <BulkResult result={result} /> : null}
      <ListWithPanel
        list={
          <Card>
            <DataTable
              caption="صندوق الوارد"
              columns={columns}
              query={query}
              rowKey={(row) => row.id}
              empty={{
                title: "لا شيء ينتظرك",
                hint: "تظهر هنا السندات حين تصل إلى محطتك، وما يُعاد إليك لتصحيحه.",
              }}
              selected={opened}
              onSelect={(row) => setOpened(row.id)}
              opener={null}
            />
          </Card>
        }
        panel={opened ? <VoucherPanel key={opened} id={opened} /> : null}
      />
    </>
  )
}

function ageText(days: number | null): string {
  return days === null || days <= 0 ? "اليوم" : `منذ ${formatAge(days)}`
}
