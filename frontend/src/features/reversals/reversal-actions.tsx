"use client"

import * as React from "react"

import { fieldErrors } from "@/api/client"
import { reversalApi, type Reversal } from "@/api/reversals"
import { useVoucherMutation } from "@/api/vouchers"
import { ActionDialog } from "@/components/action-dialog"
import { Amount } from "@/components/amount"
import { useCurrentUser } from "@/components/shell/app-shell"
import { DateInput } from "@/components/typed-inputs"
import { InlineMessage } from "@/components/ui/feedback"
import { Field, Textarea } from "@/components/ui/field"
import { formatDate, parseDate } from "@/lib/format"

type Props = { reversal: Reversal; onOutcome: (text: string) => void }

/** ما حدث وأين الطلب الآن، من رد الخادم وحده. */
const outcomeOf = (row: Reversal): string =>
  row.status === "POSTED" ? "رُحّل القيد العكسي." : `سُجلت موافقتك، والطلب الآن ${row.status_label}.`

function Approve({ reversal, onOutcome }: Props) {
  const approve = useVoucherMutation(
    () => reversalApi.approve(reversal),
    (data: Reversal) => onOutcome(outcomeOf(data))
  )
  const last = reversal.status === "FM_APPROVED"
  return (
    <ActionDialog
      trigger="موافقة"
      triggerVariant="primary"
      title="الموافقة على طلب العكس"
      description={
        <>
          {reversal.case_label} بمبلغ <Amount value={reversal.amount} className="font-bold" /> من{" "}
          {reversal.voucher.type_label}.{" "}
          {!last
            ? "ينتقل بعدها إلى المراجع الداخلي."
            : reversal.case === "RECOVERED"
              ? "ينتقل بعدها إلى أمين الخزينة ليؤكد استلام النقد."
              : "يُرحَّل القيد العكسي فوراً، والقيد المرحَّل لا يُعدَّل ولا يُعكس."}
        </>
      }
      confirmLabel={last && reversal.case !== "RECOVERED" ? "أوافق وأرحّل" : "أوافق على الطلب"}
      mutation={approve}
    />
  )
}

function Receive({ reversal, onOutcome }: Props) {
  const me = useCurrentUser()
  const [date, setDate] = React.useState(formatDate(me.today))
  const day = parseDate(date)
  const receive = useVoucherMutation(
    () => reversalApi.receive(reversal, day),
    (data: Reversal) => onOutcome(`${outcomeOf(data)} إيصال الاستلام جاهز للطباعة.`)
  )
  const errors = fieldErrors(receive.error)
  return (
    <ActionDialog
      trigger="تأكيد الاستلام"
      triggerVariant="primary"
      title="تأكيد استلام المبلغ المسترد"
      description={
        <>
          المسترد <Amount value={reversal.amount} className="font-bold" /> في{" "}
          {reversal.recovered_to_account?.name}. يُرحَّل القيد العكسي بتاريخ الاستلام، ولا يُعكس بعدها.
        </>
      }
      confirmLabel="أؤكد الاستلام"
      mutation={receive}
      canSubmit={day !== null}
    >
      <Field
        label="تاريخ الاستلام"
        error={
          errors.received_on?.[0] ??
          (date.trim() && !day ? "اكتب التاريخ بصيغة يوم/شهر/سنة." : undefined)
        }
        hint="يوم دخول المال فعلاً."
      >
        {(props) => <DateInput {...props} value={date} onChange={setDate} />}
      </Field>
      <InlineMessage tone="info">
        إن عُكس مع المبلغ استقطاع، فالنقد المستلم أقل منه بقدره. الخادم يحسب الصافي عند الترحيل،
        ويظهر في الإيصال.
      </InlineMessage>
    </ActionDialog>
  )
}

function Reject({ reversal, onOutcome, withdraw }: Props & { withdraw: boolean }) {
  const [reason, setReason] = React.useState("")
  const reject = useVoucherMutation(
    () => reversalApi.reject(reversal, reason.trim()),
    () => onOutcome(withdraw ? "سُحب الطلب، والسند كما كان." : "رُفض الطلب، والسند كما كان.")
  )
  return (
    <ActionDialog
      trigger={withdraw ? "سحب الطلب" : "رفض بسبب"}
      triggerVariant={withdraw ? "quiet" : "secondary"}
      title={withdraw ? "سحب طلب العكس" : "رفض طلب العكس"}
      description="ينتهي الطلب بلا أثر على السند، ويبقى في السجل. يمكن تقديم طلب جديد بعده."
      confirmLabel={withdraw ? "تأكيد السحب" : "رفض الطلب"}
      mutation={reject}
      canSubmit={reason.trim() !== ""}
      onDone={() => setReason("")}
    >
      <Field
        label={withdraw ? "سبب السحب" : "سبب الرفض"}
        error={fieldErrors(reject.error).reason?.[0]}
      >
        {(props) => (
          <Textarea
            {...props}
            required
            maxLength={500}
            value={reason}
            onChange={(event) => setReason(event.target.value)}
          />
        )}
      </Field>
    </ActionDialog>
  )
}

/** إجراءات المستخدم على الطلب الآن كما أعادها الخادم. الخادم يعيد الفحص عند التنفيذ. */
export function ReversalActions({ stacked = false, ...props }: Props & { stacked?: boolean }) {
  const can = (action: Reversal["actions"][number]) => props.reversal.actions.includes(action)
  const primary = (
    <>
      {can("APPROVE") ? <Approve {...props} /> : null}
      {can("RECEIVE") ? <Receive {...props} /> : null}
    </>
  )
  return (
    <>
      {stacked ? primary : null}
      {can("REJECT") ? <Reject {...props} withdraw={false} /> : null}
      {can("WITHDRAW") ? <Reject {...props} withdraw /> : null}
      {stacked ? null : primary}
    </>
  )
}
