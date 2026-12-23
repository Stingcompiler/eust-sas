"use client"

import * as React from "react"

import {
  accessApi,
  useAccessMutation,
  useDelegationOptions,
  useDelegations,
  type AttachmentRef,
  type Delegation,
} from "@/api/access"
import { fieldErrors } from "@/api/client"
import { ActionDialog } from "@/components/action-dialog"
import { DateText } from "@/components/amount"
import { AttachmentInput, AttachmentLink } from "@/components/attachment"
import { DataTable, TwoLine, type Column } from "@/components/data-table"
import { PageHeader } from "@/components/page"
import { useCurrentUser } from "@/components/shell/app-shell"
import { Card } from "@/components/ui/card"
import { StatusBadge } from "@/components/ui/feedback"
import { Field, Input, Select, Textarea } from "@/components/ui/field"
import { RequestBadge } from "@/features/access-shared"
import { formatDate, parseDate } from "@/lib/format"

function RequestDelegation() {
  const me = useCurrentUser()
  const options = useDelegationOptions(true)
  const pairs = options.data?.pairs ?? []
  const [principal, setPrincipal] = React.useState("")
  const [start, setStart] = React.useState(formatDate(me.today))
  const [end, setEnd] = React.useState(formatDate(me.today))
  const [reason, setReason] = React.useState("")
  const [attachment, setAttachment] = React.useState<AttachmentRef | null>(null)
  // صاحب المنصب يطلب لنفسه، فيُختار منصبه دون سؤال.
  const pair =
    pairs.find((p) => String(p.principal.id) === principal) ??
    (pairs.length === 1 ? pairs[0] : undefined)
  const startDate = parseDate(start)
  const endDate = parseDate(end)
  const request = useAccessMutation(() =>
    accessApi.requestDelegation({
      principal: pair?.principal.id ?? 0,
      deputy: pair?.deputy?.id ?? 0,
      start_date: startDate ?? "",
      end_date: endDate ?? "",
      reason: reason.trim(),
      attachment: attachment?.id ?? null,
    })
  )
  const errors = fieldErrors(request.error)
  const noDeputy =
    pair && !pair.deputy ? "لا حساب نائب مؤكَّداً لهذا المنصب. اطلب إسناده من مدير النظام." : undefined
  return (
    <ActionDialog
      trigger="طلب إنابة"
      triggerVariant="primary"
      title="طلب إنابة"
      description={
        pair?.needs_attachment
          ? "إنابة العميد بقرار مرفق من مجلس الأمناء، ويؤكدها الوكيل."
          : "تسري بعد تأكيد العميد وفي أيام فترتها. خلالها ينفّذ النائب، ولا يبقى للأصيل إلا إنهاؤها."
      }
      confirmLabel="إرسال طلب الإنابة"
      mutation={request}
      canSubmit={Boolean(pair?.deputy && startDate && endDate && reason.trim())}
      onDone={() => {
        setReason("")
        setAttachment(null)
      }}
    >
      {pairs.length > 1 ? (
        <Field label="الأصيل" error={errors.principal?.[0]}>
          {(props) => (
            <Select
              {...props}
              required
              value={principal}
              onChange={(e) => setPrincipal(e.target.value)}
            >
              <option value="">اختر صاحب المنصب</option>
              {pairs.map((p) => (
                <option key={p.principal.id} value={p.principal.id}>
                  {p.role_label}: {p.principal.full_name}
                </option>
              ))}
            </Select>
          )}
        </Field>
      ) : null}
      <Field label="النائب" error={errors.deputy?.[0] ?? noDeputy}>
        {(props) => <Input {...props} readOnly disabled value={pair?.deputy?.full_name ?? ""} />}
      </Field>
      <div className="flex gap-3">
        <Field
          label="من تاريخ"
          error={errors.start_date?.[0] ?? (start && !startDate ? "اكتبه يوم/شهر/سنة." : undefined)}
        >
          {(props) => (
            <Input
              {...props}
              required
              dir="ltr"
              inputMode="numeric"
              placeholder="DD/MM/YYYY"
              value={start}
              onChange={(e) => setStart(e.target.value)}
            />
          )}
        </Field>
        <Field
          label="إلى تاريخ"
          error={errors.end_date?.[0] ?? (end && !endDate ? "اكتبه يوم/شهر/سنة." : undefined)}
        >
          {(props) => (
            <Input
              {...props}
              required
              dir="ltr"
              inputMode="numeric"
              placeholder="DD/MM/YYYY"
              value={end}
              onChange={(e) => setEnd(e.target.value)}
            />
          )}
        </Field>
      </div>
      <Field label="السبب" error={errors.reason?.[0]}>
        {(props) => (
          <Textarea
            {...props}
            required
            value={reason}
            onChange={(e) => setReason(e.target.value)}
          />
        )}
      </Field>
      {pair?.needs_attachment ? (
        <AttachmentInput
          label="قرار مجلس الأمناء"
          value={attachment}
          onChange={setAttachment}
          error={errors.attachment?.[0]}
        />
      ) : null}
    </ActionDialog>
  )
}

function EndDelegation({ delegation }: { delegation: Delegation }) {
  const end = useAccessMutation(() => accessApi.delegationAction(delegation.id, "end"))
  const requested = delegation.status === "REQUESTED"
  return (
    <ActionDialog
      trigger={requested ? "سحب الطلب" : "إنهاء الإنابة"}
      title={requested ? "سحب طلب الإنابة" : "إنهاء الإنابة"}
      description={
        requested
          ? "يُغلق الطلب قبل تأكيده."
          : `يعود توقيعك فوراً، ويعود ${delegation.deputy.full_name} خاملاً.`
      }
      confirmLabel={requested ? "سحب الطلب" : "إنهاء الإنابة"}
      mutation={end}
    />
  )
}

const columns: Column<Delegation>[] = [
  {
    key: "principal",
    header: "الأصيل",
    cell: (d) => <TwoLine title={d.principal.full_name} sub={d.role_label} />,
  },
  { key: "deputy", header: "النائب", cell: (d) => d.deputy.full_name },
  {
    key: "period",
    header: "الفترة",
    cell: (d) => (
      <span className="whitespace-nowrap">
        <DateText value={d.start_date} /> إلى <DateText value={d.end_date} />
      </span>
    ),
  },
  {
    key: "reason",
    header: "السبب",
    cell: (d) => (
      <div className="flex flex-col items-start gap-1">
        <span>{d.reason}</span>
        {d.attachment ? <AttachmentLink attachment={d.attachment} /> : null}
      </div>
    ),
  },
  {
    key: "status",
    header: "الحالة",
    cell: (d) => (
      <div className="flex flex-col items-start gap-1">
        <RequestBadge status={d.status} label={d.status_label} />
        {d.effective_today ? <StatusBadge tone="warning">سارية اليوم</StatusBadge> : null}
      </div>
    ),
  },
  {
    key: "actions",
    header: "إجراء",
    align: "end",
    cell: (d) => (d.can_end ? <EndDelegation delegation={d} /> : null),
  },
]

/** الإنابة (الشاشة 21، القالب و): يطلبها الأصيل أو مدير النظام، وينهيها أصيلها وحده. */
export function DelegationsScreen() {
  const me = useCurrentUser()
  const delegations = useDelegations()
  const options = useDelegationOptions(true)
  // يطلبها الأصيل لمنصبه أو مدير النظام. من لا منصب توقيع له لا يرى الزر، والخادم يفحص على كل حال.
  const canRequest = !me.user.is_deputy && (options.data?.pairs.length ?? 0) > 0
  return (
    <>
      <PageHeader
        title="الإنابة"
        description="لكل منصب توقيع حساب نائب خامل، يُفعَّل لفترة بطلب وتأكيد."
        actions={canRequest ? <RequestDelegation /> : null}
      />
      <Card>
        <DataTable
          caption="الإنابات"
          columns={columns}
          query={delegations}
          rowKey={(d) => d.id}
          empty={{ title: "لا إنابات", hint: "تظهر هنا كل إنابة طُلبت، وحالتها وفترتها." }}
        />
      </Card>
    </>
  )
}
