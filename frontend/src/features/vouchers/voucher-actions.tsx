"use client"

import * as React from "react"
import Link from "next/link"
import { useRouter } from "next/navigation"

import type { AttachmentRef } from "@/api/access"
import { fieldErrors } from "@/api/client"
import {
  useVoucherMutation,
  useVoucherOptions,
  voucherApi,
  type PayBody,
  type Voucher,
} from "@/api/vouchers"
import { ActionDialog } from "@/components/action-dialog"
import { Amount, Code } from "@/components/amount"
import { stationName } from "@/components/approval-path"
import { AttachmentInput } from "@/components/attachment"
import { useCurrentUser } from "@/components/shell/app-shell"
import { DateInput } from "@/components/typed-inputs"
import { buttonClass, type ButtonVariant } from "@/components/ui/button"
import { InlineMessage } from "@/components/ui/feedback"
import { Field, Input, Select, Textarea } from "@/components/ui/field"
import { exceeding } from "@/features/vouchers/budget"
import { isTransfer, voucherNumber } from "@/features/vouchers/draft"
import { runHref } from "@/features/payroll/shared"
import { requestHref } from "@/features/reversals/shared"
import { editHref, VoucherName } from "@/features/vouchers/shared"
import { formatDate, isZero, parseDate, parseInteger } from "@/lib/format"

/** ما حدث وأين السند الآن (DESIGN_SYSTEM 9.2)، من رد الخادم وحده. */
export function outcomeOf(done: "APPROVE" | "PAY" | "CONFIRM", voucher: Voucher): string {
  const number = voucherNumber(voucher)
  if (number) {
    const verb =
      done === "CONFIRM"
        ? "أُكّد السند ورُحّل"
        : voucher.type === "CUSTODY_SETTLEMENT"
          ? "رُحّلت التسوية"
          : "صُرف السند"
    // تصحيح الأرصدة الافتتاحية: القيد السابق عُكس في الترحيل نفسه.
    const undone =
      voucher.journal_purpose === "OPENING" && voucher.corrects_voucher
        ? ` وعُكس القيد الافتتاحي السابق.`
        : ""
    return `${verb} برقم \u2066${number}\u2069.${undone}`
  }
  // D36: حسبة يوم الصرف خالفت ما اعتُمد، فعاد السند بنسخة جديدة ولم يُصرف.
  if (done === "PAY") {
    return `لم يُصرف السند: تغيّرت حسبته منذ اعتُمد، فصار نسخة جديدة عند: ${voucher.current_station_label}.`
  }
  return `سُجلت موافقتك، والسند الآن عند: ${voucher.current_station_label}.`
}

/** عند المراجع يُفحص المتاح: ما يتجاوزه يُعلَّق ولا تُسجَّل عليه موافقة (R46). */
const WILL_HOLD =
  "السند يتجاوز المتاح في الموازنة: لن تُسجَّل موافقتك ما لم يتسع بنده، ويُعلَّق حتى تغطيه مناقلة من الاحتياط."
const STILL_HELD = "معطَّلة: السند يتجاوز المتاح. غطِّه بمناقلة من الاحتياط أو أرجعه."

function budgetGate(voucher: Voucher) {
  const over = voucher.current_station === "INTERNAL_AUDITOR" && exceeding(voucher).length > 0
  const held = voucher.status === "ON_HOLD_BUDGET"
  return {
    reason: over && held ? STILL_HELD : null,
    warning: over && !held ? <InlineMessage tone="warning">{WILL_HOLD}</InlineMessage> : null,
  }
}

type ActionProps = {
  voucher: Voucher
  onOutcome: (text: string) => void
  variant?: ButtonVariant
}

function ApproveAction({ voucher, onOutcome }: ActionProps) {
  // سند وُقّع على الورق قبل إدخاله: تاريخ التوقيع يُكتب من الورقة، وبلا افتراض (القسم 8.5).
  const late = voucher.late_entry
  const [signed, setSigned] = React.useState("")
  const signedOn = parseDate(signed)
  const approve = useVoucherMutation(
    () =>
      voucherApi.approve(
        voucher.id,
        voucher.version,
        voucher.current_station,
        late ? signedOn : null
      ),
    (data) => onOutcome(outcomeOf("APPROVE", data))
  )
  const at = voucher.route.findIndex((station) => station.state === "CURRENT")
  const next = voucher.route[at + 1]
  const gate = budgetGate(voucher)
  return (
    <ActionDialog
      trigger="موافقة"
      triggerVariant="primary"
      title="الموافقة على السند"
      description={
        <>
          توقّع على {voucher.type_label} بمبلغ <Amount value={voucher.net_total} />، نسخته{" "}
          <Code>{String(voucher.version)}</Code>.{" "}
          {next ? <>ينتقل بعدها إلى: {stationName(next)}. </> : null}
          التوقيع لا يُسحب.
        </>
      }
      confirmLabel="أوافق على السند"
      mutation={approve}
      canSubmit={!late || signedOn !== null}
      disabledReason={gate.reason}
    >
      {gate.warning}
      {late ? (
        <Field
          label="تاريخ التوقيع على الورق"
          error={
            fieldErrors(approve.error).paper_signed_on?.[0] ??
            (signed.trim() && !signedOn ? "اكتب التاريخ بصيغة يوم/شهر/سنة." : undefined)
          }
          hint={`كما هو مكتوب بجانب توقيعك على السند الورقي \u2066${voucher.paper_ref}\u2069.`}
        >
          {(props) => <DateInput {...props} value={signed} onChange={setSigned} />}
        </Field>
      ) : null}
    </ActionDialog>
  )
}

function ConfirmAction({ voucher, onOutcome }: ActionProps) {
  const confirm = useVoucherMutation(
    () => voucherApi.confirm(voucher.id, voucher.version),
    (data) => onOutcome(outcomeOf("CONFIRM", data))
  )
  const gate = budgetGate(voucher)
  return (
    <ActionDialog
      trigger="تأكيد"
      triggerVariant="primary"
      title="تأكيد السند وترحيله"
      description={
        <>
          يُرحَّل {voucher.type_label} بمبلغ <Amount value={voucher.net_total} />
          {voucher.effective_date ? (
            <>
              {" "}
              بتاريخ <Code>{formatDate(voucher.effective_date)}</Code>
            </>
          ) : null}{" "}
          ويأخذ رقمه.{" "}
          {voucher.journal_purpose === "OPENING" && voucher.corrects_voucher ? (
            <>
              ويُعكس معه <VoucherName voucher={voucher.corrects_voucher} /> كله، ويبقى مقروءاً بحالته
              «معكوس».{" "}
            </>
          ) : null}
          القيد المرحَّل لا يُعدَّل ولا يُحذف.
        </>
      }
      confirmLabel="أؤكد وأرحّل"
      mutation={confirm}
      disabledReason={gate.reason}
    >
      {gate.warning}
    </ActionDialog>
  )
}

function PayAction({ voucher, onOutcome }: ActionProps) {
  const me = useCurrentUser()
  const transfer = isTransfer(voucher.type)
  // التسوية ترحيل بلا صرف. حساب النقد فيها لما أعاده الأمين وحده.
  const settlement = voucher.type === "CUSTODY_SETTLEMENT"
  const usesCash = !settlement || !isZero(voucher.cash_returned)
  const options = useVoucherOptions(voucher.type, "")
  // ما خرج على الورق قبل إدخاله: تاريخه يُكتب من الورقة بلا افتراض، كتاريخ التوقيع (القسم 8.5).
  const late = voucher.late_entry
  const [date, setDate] = React.useState(late ? "" : formatDate(me.today))
  const [cash, setCash] = React.useState(String(voucher.cash_account?.id ?? ""))
  const [method, setMethod] = React.useState<NonNullable<PayBody["payment_method"]>>(
    voucher.payment_method
  )
  const [reference, setReference] = React.useState(voucher.reference_no)
  const effective = parseDate(date)
  const pay = useVoucherMutation(
    () =>
      voucherApi.pay(voucher.id, {
        version: voucher.version,
        effective_date: effective,
        cash_account: parseInteger(cash),
        ...(transfer || settlement ? {} : { payment_method: method }),
        reference_no: reference.trim(),
      }),
    (data) => onOutcome(outcomeOf("PAY", data))
  )
  const errors = fieldErrors(pay.error)
  const accounts = options.data?.cash_accounts ?? []
  return (
    <ActionDialog
      trigger={transfer ? "تنفيذ التحويل" : settlement ? "ترحيل التسوية" : "صرف"}
      triggerVariant="primary"
      title={transfer ? "تنفيذ التحويل" : settlement ? "ترحيل تسوية العهدة" : "صرف السند"}
      description={
        <>
          المبلغ <Amount value={voucher.net_total} className="font-bold" />. تُعاد الحسبة بقواعد يوم{" "}
          {settlement ? "الترحيل" : "الصرف"}، ثم يأخذ السند رقمه ويُرحَّل قيده
          {settlement ? <> وينقص رصيد عهدة {voucher.custodian?.name}</> : null}. لا يُتراجع عنه إلا
          بعكسه.
        </>
      }
      confirmLabel={transfer ? "أكّد التحويل" : settlement ? "أكّد الترحيل" : "أكّد الصرف"}
      mutation={pay}
      canSubmit={effective !== null && (cash !== "" || !usesCash)}
    >
      <Field
        label={settlement ? "تاريخ الترحيل" : "تاريخ الصرف"}
        error={
          errors.effective_date?.[0] ??
          (date.trim() && !effective ? "اكتب التاريخ بصيغة يوم/شهر/سنة." : undefined)
        }
        hint={
          settlement
            ? "به يُرحَّل القيد."
            : late
              ? `يوم خروج المال كما في المستند الورقي \u2066${voucher.paper_ref}\u2069، وبه يُرحَّل القيد.${
                  voucher.preview.fc ? " سعر الخروج يُحسب على رصيد العملة في ذلك اليوم." : ""
                }`
              : "يوم خروج المال فعلاً، وبه يُرحَّل القيد."
        }
      >
        {(props) => <DateInput {...props} value={date} onChange={setDate} />}
      </Field>
      {usesCash ? (
        <Field
          label={
            transfer
              ? "الحساب المحوَّل منه"
              : settlement
                ? "الحساب الذي استلم النقد المُعاد"
                : "حساب الصرف"
          }
          error={errors.cash_account?.[0]}
        >
          {(props) => (
            <Select {...props} value={cash} onChange={(e) => setCash(e.target.value)}>
              {voucher.cash_account && accounts.length === 0 ? (
                <option value={voucher.cash_account.id}>
                  {`\u2066${voucher.cash_account.code}\u2069 ${voucher.cash_account.name}`}
                </option>
              ) : null}
              {accounts.map((account) => (
                <option key={account.id} value={account.id}>
                  {`\u2066${account.code}\u2069 ${account.name}`}
                </option>
              ))}
            </Select>
          )}
        </Field>
      ) : null}
      {transfer || settlement ? null : (
        <Field label="طريقة الدفع" error={errors.payment_method?.[0]}>
          {(props) => (
            <Select
              {...props}
              value={method}
              onChange={(e) => setMethod(e.target.value as typeof method)}
            >
              {options.data ? (
                options.data.payment_methods.map((row) => (
                  <option key={row.value} value={row.value}>
                    {row.label}
                  </option>
                ))
              ) : (
                <option value={voucher.payment_method}>{voucher.payment_method_label}</option>
              )}
            </Select>
          )}
        </Field>
      )}
      <Field
        label={settlement ? "مرجع المستند (اختياري)" : "رقم الشيك أو مرجع التحويل (اختياري)"}
        error={errors.reference_no?.[0]}
      >
        {(props) => (
          <Input
            {...props}
            dir="auto"
            maxLength={64}
            value={reference}
            onChange={(e) => setReference(e.target.value)}
          />
        )}
      </Field>
    </ActionDialog>
  )
}

function ReturnAction({ voucher, onOutcome }: ActionProps) {
  const [reason, setReason] = React.useState("")
  const sendBack = useVoucherMutation(
    () => voucherApi.sendBack(voucher.id, voucher.version, reason.trim()),
    (data) => onOutcome(`أُعيد السند إلى ${data.created_by} بسببه.`)
  )
  return (
    <ActionDialog
      trigger="إرجاع بسبب"
      title="إرجاع السند إلى مُعدّه"
      description="يعود السند إلى من أعدّه ليصححه ويرسله نسخة جديدة. السبب يبقى في سجل السند."
      confirmLabel="إرجاع السند"
      mutation={sendBack}
      canSubmit={reason.trim() !== ""}
      onDone={() => setReason("")}
    >
      <Field label="سبب الإرجاع" error={fieldErrors(sendBack.error).reason?.[0]}>
        {(props) => (
          <Textarea
            {...props}
            required
            maxLength={500}
            value={reason}
            onChange={(e) => setReason(e.target.value)}
          />
        )}
      </Field>
    </ActionDialog>
  )
}

function CancelAction({ voucher, onOutcome, variant = "quiet" }: ActionProps) {
  const proof = voucher.cancel_needs_proof
  const [reason, setReason] = React.useState("")
  const [file, setFile] = React.useState<AttachmentRef | null>(null)
  const cancel = useVoucherMutation(
    () =>
      voucherApi.cancel(
        voucher.id,
        proof ? { reason: reason.trim(), attachment: file?.id ?? null } : undefined
      ),
    () => onOutcome("أُلغي السند. يبقى في السجل بخطواته ونسخه.")
  )
  const errors = fieldErrors(cancel.error)
  return (
    <ActionDialog
      trigger="إلغاء السند"
      triggerVariant={variant}
      title="إلغاء السند"
      description={
        proof
          ? "التسوية حجزت مالاً صُرف فعلاً، فلا تُلغى إلا إن رُدّ إلى العهدة. اكتب السبب وأرفق ما يثبته."
          : "يخرج السند من مسار الاعتماد نهائياً، ويبقى في السجل بخطواته. لا يعود بعد إلغائه."
      }
      confirmLabel="تأكيد إلغاء السند"
      mutation={cancel}
      canSubmit={!proof || (reason.trim() !== "" && file !== null)}
    >
      {proof ? (
        <>
          <Field label="سبب الإلغاء" error={errors.reason?.[0]}>
            {(props) => (
              <Textarea
                {...props}
                required
                maxLength={500}
                value={reason}
                onChange={(e) => setReason(e.target.value)}
              />
            )}
          </Field>
          <AttachmentInput
            label="ما يثبت رد المال"
            value={file}
            onChange={setFile}
            error={errors.attachment?.[0]}
          />
        </>
      ) : null}
    </ActionDialog>
  )
}

function DeleteAction({ voucher }: { voucher: Voucher }) {
  const router = useRouter()
  const remove = useVoucherMutation(
    () => voucherApi.remove(voucher.id),
    () => router.replace(voucher.type === "PAYROLL" ? "/payroll/" : "/vouchers/")
  )
  return (
    <ActionDialog
      trigger="حذف المسودة"
      triggerVariant="quiet"
      title="حذف المسودة"
      description="لم تُرسل هذه المسودة قط، فتُحذف نهائياً هي وروابط مرفقاتها."
      confirmLabel="حذف المسودة نهائياً"
      mutation={remove}
    />
  )
}

/** إجراءات المستخدم على السند الآن كما أعادها الخادم. الخادم يعيد الفحص عند التنفيذ. */
export function VoucherActions({
  voucher,
  onOutcome,
  stacked = false,
  editing = false,
}: {
  voucher: Voucher
  onOutcome: (text: string) => void
  /** تحت بعضها في لوحة ضيقة: الأساسي أولاً. في الشريط السفلي يأتي أخيراً. */
  stacked?: boolean
  /** الشاشة نفسها هي التي تعدّل وترسل، فلا رابط إليها. */
  editing?: boolean
}) {
  const can = (action: Voucher["actions"][number]) => voucher.actions.includes(action)
  // الأرصدة الافتتاحية تُعدَّل وتُرسل من المعالج.
  const opening = voucher.journal_purpose === "OPENING"
  const editor = opening
    ? "/setup/"
    : voucher.payroll_run !== null
      ? runHref(voucher.payroll_run)
      : editHref(voucher.id)
  const props = { voucher, onOutcome }
  const primary = (
    <>
      {can("APPROVE") ? <ApproveAction {...props} /> : null}
      {can("CONFIRM") ? <ConfirmAction {...props} /> : null}
      {can("PAY") ? <PayAction key={voucher.version} {...props} /> : null}
      {can("EDIT") && !editing ? (
        <Link href={editor} className={buttonClass("primary")}>
          {opening ? "فتح المعالج" : "تعديل وإرسال"}
        </Link>
      ) : null}
    </>
  )
  return (
    <>
      {stacked ? primary : null}
      {can("RETURN") ? <ReturnAction {...props} /> : null}
      {can("CANCEL") ? <CancelAction {...props} /> : null}
      {can("REVERSE") ? (
        <Link href={requestHref(voucher.id)} className={buttonClass("secondary")}>
          طلب عكس
        </Link>
      ) : null}
      {can("DELETE") ? <DeleteAction voucher={voucher} /> : null}
      {stacked ? null : primary}
    </>
  )
}
