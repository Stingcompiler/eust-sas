"use client"

import * as React from "react"

import { useAudit, type AuditLog } from "@/api/access"
import { Code, DateTimeText } from "@/components/amount"
import { DataTable, TwoLine, rowsOf, type Column } from "@/components/data-table"
import { PageHeader } from "@/components/page"
import { Card } from "@/components/ui/card"
import { InlineMessage, StatusBadge } from "@/components/ui/feedback"
import { ReportLink } from "@/features/reports/shared"
import { Detail, ListWithPanel } from "@/features/access-shared"

const columns: Column<AuditLog>[] = [
  { key: "at", header: "الوقت", cell: (log) => <DateTimeText value={log.at} /> },
  {
    key: "action",
    header: "الحدث",
    cell: (log) => (
      <TwoLine
        title={log.action_label}
        sub={
          <>
            {log.object_label} <Code>{log.object_id}</Code>
          </>
        }
      />
    ),
  },
  {
    key: "user",
    header: "الفاعل",
    cell: (log) => (
      <div className="flex flex-col items-start gap-1">
        <span>{log.user ?? "النظام"}</span>
        {log.acting_for ? <StatusBadge tone="warning">بالإنابة</StatusBadge> : null}
      </div>
    ),
  },
]

function Values({ title, values }: { title: string; values: Record<string, unknown> | null }) {
  if (!values) return null
  return (
    <Detail label={title}>
      <dl className="flex flex-col gap-1">
        {Object.entries(values).map(([key, value]) => (
          <div
            key={key}
            className="flex flex-wrap justify-between gap-2 border-b border-border py-1"
          >
            <dt>
              <Code>{key}</Code>
            </dt>
            <dd>
              <Code>{value === null ? "—" : String(value)}</Code>
            </dd>
          </div>
        ))}
      </dl>
    </Detail>
  )
}

function LogPanel({ log }: { log: AuditLog }) {
  return (
    <Card title={log.action_label}>
      <dl className="flex flex-col gap-4">
        <Detail label="الوقت">
          <DateTimeText value={log.at} />
        </Detail>
        <Detail label="الفاعل">{log.user ?? "النظام"}</Detail>
        {log.acting_for ? (
          <Detail label="بالإنابة رقم">
            <Code>{log.acting_for}</Code>
          </Detail>
        ) : null}
        <Detail label="الكائن">
          {log.object_label} <Code>{log.object_id}</Code>
        </Detail>
        {log.redacted ? (
          <InlineMessage tone="info">
            حدث على جدول مالي: يظهر نوعه ووقته وفاعله، وقيمه خارج نطاق مدير النظام.
          </InlineMessage>
        ) : (
          <>
            <Values title="قبل" values={log.before as Record<string, unknown> | null} />
            <Values title="بعد" values={log.after as Record<string, unknown> | null} />
          </>
        )}
      </dl>
    </Card>
  )
}

/** سجل التدقيق (الشاشة 22، القالب ب). للإضافة فقط، وكل سجل يحمل بصمة سابقه. */
export function AuditScreen() {
  const audit = useAudit()
  const [selected, setSelected] = React.useState<number | null>(null)
  const current = rowsOf(audit).find((log) => log.id === selected) ?? null
  return (
    <>
      <PageHeader
        title="سجل التدقيق"
        description="كل تغيير حالة بفاعله ووقته. السجل لا يُعدَّل ولا يُحذف منه."
        actions={<ReportLink report="audit" />}
      />
      <ListWithPanel
        list={
          <Card>
            <DataTable
              caption="سجل التدقيق"
              columns={columns}
              query={audit}
              rowKey={(log) => log.id}
              selected={selected}
              onSelect={(log) => setSelected(log.id)}
              opener="action"
              empty={{ title: "لا أحداث", hint: "يظهر هنا كل إجراء فور تنفيذه." }}
            />
          </Card>
        }
        panel={current ? <LogPanel log={current} /> : null}
      />
    </>
  )
}
