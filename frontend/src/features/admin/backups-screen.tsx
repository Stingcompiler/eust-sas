"use client"

import { useBackups, useRequestBackup, type BackupRun } from "@/api/backups"
import { errorMessage } from "@/api/client"
import { Code, DateTimeText } from "@/components/amount"
import { DataTable, onePage, type Column } from "@/components/data-table"
import { PageHeader } from "@/components/page"
import { useOfflineReason } from "@/components/shell/connection"
import { Button } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { DisabledReason, InlineMessage, StatusBadge, type Tone } from "@/components/ui/feedback"
import { formatCount, formatFileSize } from "@/lib/format"

const TONE: Record<BackupRun["status"], Tone> = {
  RUNNING: "info",
  DONE: "success",
  FAILED: "danger",
}

function Size({ bytes }: { bytes: number | null }) {
  if (bytes === null) return "—"
  const { value, unit } = formatFileSize(bytes)
  return (
    <span className="whitespace-nowrap">
      <Code>{value}</Code> {unit}
    </span>
  )
}

const COLUMNS: Column<BackupRun>[] = [
  {
    key: "status",
    header: "الحالة",
    cell: (row) => <StatusBadge tone={TONE[row.status]}>{row.status_label}</StatusBadge>,
  },
  {
    key: "taken",
    header: "وقت النسخة",
    cell: (row) => <DateTimeText value={row.taken_at ?? row.created_at} />,
  },
  { key: "by", header: "طلبها", cell: (row) => row.requested_by ?? "النسخة اليومية" },
  {
    key: "external",
    header: "خارج الخادم",
    cell: (row) => (row.external_at ? <DateTimeText value={row.external_at} /> : "لا"),
  },
  {
    key: "size",
    header: "قاعدة البيانات",
    align: "end",
    cell: (row) => <Size bytes={row.database_bytes} />,
  },
  {
    key: "files",
    header: "المرفقات",
    align: "end",
    cell: (row) => (row.files_count === null ? "—" : <Code>{formatCount(row.files_count)}</Code>),
  },
  { key: "note", header: "ملاحظة", cell: (row) => row.error || "—" },
]

/** النسخ الاحتياطي (الشاشة 21، القسم 3.2). الاستعادة أمر على الخادم، وليست هنا. */
export function BackupsScreen() {
  const query = useBackups()
  const request = useRequestBackup()
  const offline = useOfflineReason()
  const state = query.data
  const blocked = state && !state.configured ? "مفتاح التشفير غير مضبوط على الخادم." : offline
  return (
    <>
      <PageHeader
        title="النسخ الاحتياطي"
        description="قاعدة البيانات والمرفقات، مشفَّرة، كل يوم. خذ نسخة بيدك قبل تحديث النظام."
        actions={
          state ? (
            <DisabledReason reason={blocked}>
              <Button
                loading={request.isPending}
                disabled={state.running}
                onClick={() => request.mutate(undefined)}
              >
                {state.running ? "نسخة قيد التنفيذ" : "خذ نسخة الآن"}
              </Button>
            </DisabledReason>
          ) : null
        }
      />
      <div className="flex flex-col gap-5">
        {request.error ? (
          <InlineMessage tone="danger">{errorMessage(request.error)}</InlineMessage>
        ) : null}
        {state?.alerts.map((alert) => (
          <InlineMessage key={alert.title} tone={alert.urgent ? "danger" : "warning"}>
            <span className="font-semibold">{alert.title}.</span> {alert.hint}
          </InlineMessage>
        ))}
        <Card title="آخر نسخة ناجحة">
          <p className="text-base">
            {state?.last_success ? <DateTimeText value={state.last_success} /> : "لا نسخة بعد."}
          </p>
          <p className="mt-2 text-sm text-text-secondary">
            يُحتفظ بآخر <Code>{String(state?.keep ?? "")}</Code> نسخة. الاستعادة أمر يشغّله من يدير
            الخادم، وخطواته في دليل النشر.
          </p>
        </Card>
        <Card title="السجل">
          <DataTable
            caption="سجل النسخ الاحتياطي"
            columns={COLUMNS}
            query={onePage(query, state?.runs)}
            rowKey={(row) => row.id}
            empty={{ title: "لا نسخ بعد", hint: "تُؤخذ النسخة الأولى حين يبدأ العامل يومه." }}
          />
        </Card>
      </div>
    </>
  )
}
