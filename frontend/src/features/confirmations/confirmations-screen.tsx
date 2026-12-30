"use client"

import * as React from "react"
import Link from "next/link"

import { accessApi, useAccessMutation, useConfirmations, type ConfirmationItem } from "@/api/access"
import { budgetApi, useBudgetMutation, useBudgetPending, type BudgetPending } from "@/api/budget"
import { errorMessage } from "@/api/client"
import { custodyApi } from "@/api/custody"
import { financeApi } from "@/api/finance"
import { ActionDialog } from "@/components/action-dialog"
import { Amount, DateTimeText } from "@/components/amount"
import { AttachmentLink } from "@/components/attachment"
import { PageHeader } from "@/components/page"
import { Button, buttonClass } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { EmptyState, InlineMessage, Skeleton, StatusBadge } from "@/components/ui/feedback"
import { Field, Textarea } from "@/components/ui/field"

/** كل نوع بمنفذه. نوع جديد في المخطط بلا فرع هنا يكسر فحص الأنواع، فلا يصل إلى منفذ غيره. */
function act(item: ConfirmationItem, action: "confirm" | "reject", note = ""): Promise<unknown> {
  switch (item.kind) {
    case "ROLE":
      return accessApi.roleAction(item.id, action, note)
    case "PERMISSION":
      return accessApi.permissionAction(item.id, action, note)
    case "DELEGATION":
      return accessApi.delegationAction(item.id, action, note)
    case "BUDGET_ITEM":
      return financeApi.itemChangeAction(item.id, action, note)
    case "POLICY":
      return financeApi.policyChangeAction(item.id, action, note)
    case "CUSTODY_PATH":
      return custodyApi.pathAction(item.id, action, note)
    case "SCALE_REQUEST":
    case "PAY_REQUEST":
      // يُبت فيه بعد رؤية مبالغه في شاشته، فلا زر له هنا.
      return Promise.reject(new Error(item.kind))
  }
}

/** إلى أين يذهب كل قرار في الموازنة. الموازنة تُعاد بملاحظة، والمناقلة لا تُرفض: يسحبها من سجّلها. */
function actOnBudget(item: BudgetPending): Promise<unknown> {
  switch (item.kind) {
    case "BUDGET":
      return budgetApi.decide(item.year, "confirm")
    case "RESERVE_SUPPLEMENT":
      return budgetApi.supplementAction(item.id, "confirm")
    case "RESERVE_TRANSFER":
      return budgetApi.transferAction(item.id, item.action === "EXECUTE" ? "execute" : "confirm")
  }
}

const BUDGET_EFFECT: Record<BudgetPending["kind"], string> = {
  BUDGET: "لا يُعدَّل سقف بعد الاعتماد، ويتولد قيد تخصيص الاحتياط.",
  RESERVE_SUPPLEMENT: "يزيد سقف الاحتياط، ويتولد قيده.",
  RESERVE_TRANSFER:
    "تؤكد أن اللجنة قررتها كما في المحضر. ينفّذها المراجع الداخلي بعد اكتمال التأكيد.",
}

function BudgetRow({ item }: { item: BudgetPending }) {
  const [note, setNote] = React.useState("")
  const confirm = useBudgetMutation(() => actOnBudget(item))
  const refuse = useBudgetMutation((): Promise<unknown> =>
    item.kind === "BUDGET"
      ? budgetApi.decide(item.year, "return", note.trim())
      : budgetApi.supplementAction(item.id, "reject", note.trim())
  )
  const budget = item.kind === "BUDGET"
  const verb = budget ? "اعتماد" : item.action === "EXECUTE" ? "تنفيذ" : "تأكيد"
  return (
    <li className="flex flex-wrap items-start justify-between gap-4 py-4">
      <div className="flex min-w-0 flex-col gap-1">
        <div className="flex flex-wrap items-center gap-2">
          <StatusBadge tone="info">{item.title}</StatusBadge>
          <span className="text-base font-bold">{item.subject}</span>
        </div>
        <p className="text-sm">
          المبلغ <Amount value={item.amount} className="font-semibold" />
        </p>
        <p className="text-sm text-text-muted">
          طلبه {item.requested_by} في <DateTimeText value={item.created_at} />
        </p>
        <div className="flex flex-wrap items-center gap-4 text-sm">
          {item.attachment ? <AttachmentLink attachment={item.attachment} /> : null}
          <Link
            href={`${budget ? "/budget/" : "/budget/reserve/"}?year=${item.year}`}
            className="font-semibold text-primary-strong underline-offset-2 hover:underline"
          >
            {budget ? "عرض الموازنة" : "موقف الاحتياط"}
          </Link>
        </div>
      </div>
      <div className="flex flex-wrap items-start gap-2">
        {item.kind === "RESERVE_TRANSFER" ? null : (
          <ActionDialog
            trigger={budget ? "إعادة إلى الوكيل" : "رفض"}
            triggerFor={item.subject}
            title={budget ? `إعادة ${item.subject}` : "رفض الاعتماد الإضافي"}
            description={budget ? "تعود مسودةً عند الوكيل بملاحظتك." : "لا يتغير سقف الاحتياط."}
            confirmLabel={budget ? "إعادة الموازنة" : "رفض الاعتماد"}
            mutation={refuse}
            canSubmit={!budget || Boolean(note.trim())}
            onDone={() => setNote("")}
          >
            <Field label={budget ? "الملاحظة" : "السبب (اختياري)"}>
              {(props) => (
                <Textarea {...props} value={note} onChange={(e) => setNote(e.target.value)} />
              )}
            </Field>
          </ActionDialog>
        )}
        <ActionDialog
          trigger={verb}
          triggerFor={item.subject}
          triggerVariant="primary"
          title={`${verb}: ${item.subject}`}
          description={
            <>
              المبلغ <Amount value={item.amount} />. {BUDGET_EFFECT[item.kind]}
            </>
          }
          confirmLabel={budget ? "اعتماد الموازنة" : `${verb} ${item.title}`}
          mutation={confirm}
        />
      </div>
    </li>
  )
}

function Row({ item, blocked }: { item: ConfirmationItem; blocked: string | null }) {
  const [note, setNote] = React.useState("")
  const confirm = useAccessMutation<unknown, void>(() => act(item, "confirm"))
  const reject = useAccessMutation<unknown, void>(() => act(item, "reject", note))
  const what = `${item.title}: ${item.subject}`
  return (
    <li className="flex flex-wrap items-start justify-between gap-4 py-4">
      <div className="flex min-w-0 flex-col gap-1">
        <div className="flex flex-wrap items-center gap-2">
          <StatusBadge tone="info">{item.title}</StatusBadge>
          <span className="text-base font-bold">{item.subject}</span>
        </div>
        <p className="text-sm">{item.detail}</p>
        <p className="text-sm text-text-muted">
          طلبه {item.requested_by} في <DateTimeText value={item.created_at} />
        </p>
        {item.attachment ? <AttachmentLink attachment={item.attachment} /> : null}
      </div>
      {item.awaiting_other ? (
        <StatusBadge tone="success">سُجّل تأكيدك، وينتظر تأكيد المنصب الآخر</StatusBadge>
      ) : item.kind === "SCALE_REQUEST" || item.kind === "PAY_REQUEST" ? (
        <Link
          href={item.kind === "PAY_REQUEST" ? "/payroll/employees/" : "/payroll/structure/"}
          className={buttonClass("primary")}
        >
          مراجعة المبالغ
        </Link>
      ) : (
        <div className="flex flex-wrap items-start gap-2">
          <ActionDialog
            trigger="رفض"
            triggerFor={what}
            title={`رفض ${what}`}
            description="يُغلق الطلب مرفوضاً ويُشعَر من طلبه."
            confirmLabel="رفض الطلب"
            mutation={reject}
            disabledReason={blocked}
            onDone={() => setNote("")}
          >
            <Field label="سبب الرفض (اختياري)">
              {(props) => (
                <Textarea {...props} value={note} onChange={(e) => setNote(e.target.value)} />
              )}
            </Field>
          </ActionDialog>
          <ActionDialog
            trigger="تأكيد"
            triggerFor={what}
            triggerVariant="primary"
            title={`تأكيد ${what}`}
            description={`${item.detail} يسري فور تأكيدك، ويُسجَّل باسمك في سجل التدقيق.`}
            confirmLabel={`تأكيد ${item.title}`}
            mutation={confirm}
            disabledReason={blocked}
          />
        </div>
      )}
    </li>
  )
}

/** ما ينتظر تأكيدي: أدوار وصلاحيات وإنابات وقالب الموازنة والسياسة المالية ومسار العهد، والموازنة واحتياطها. السندات في صندوق الوارد. */
export function ConfirmationsScreen() {
  const confirmations = useConfirmations()
  const pending = useBudgetPending()
  const { data } = confirmations
  const error = confirmations.error ?? pending.error
  return (
    <>
      <PageHeader
        title="طلبات تنتظر تأكيدي"
        description="الأدوار والصلاحيات والإنابة والموازنة واحتياطها والسياسة المالية ومسار تسوية العهد لا تسري إلا بتأكيد صاحب المنصب."
      />
      <Card>
        {confirmations.isPending || pending.isPending ? (
          <div className="flex flex-col gap-2" aria-busy="true">
            <Skeleton className="h-row w-full" />
            <Skeleton className="h-row w-full" />
          </div>
        ) : error || !data || !pending.data ? (
          <div className="flex flex-col items-start gap-3">
            <InlineMessage tone="danger">{errorMessage(error)}</InlineMessage>
            <Button
              variant="secondary"
              onClick={() => {
                void confirmations.refetch()
                void pending.refetch()
              }}
            >
              إعادة المحاولة
            </Button>
          </div>
        ) : (
          <>
            {data.blocked_reason ? (
              <InlineMessage tone="warning" className="mb-4">
                {data.blocked_reason}
              </InlineMessage>
            ) : null}
            {data.items.length === 0 && pending.data.length === 0 ? (
              <EmptyState title="لا شيء ينتظر تأكيدك">يظهر هنا كل طلب يقف عند منصبك.</EmptyState>
            ) : (
              <ul className="flex flex-col divide-y divide-border">
                {pending.data.map((item) => (
                  <BudgetRow key={`${item.kind}-${item.id}`} item={item} />
                ))}
                {data.items.map((item) => (
                  <Row
                    key={`${item.kind}-${item.id}`}
                    item={item}
                    blocked={data.blocked_reason ?? null}
                  />
                ))}
              </ul>
            )}
          </>
        )}
      </Card>
    </>
  )
}
