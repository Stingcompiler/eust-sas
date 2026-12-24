"use client"

import * as React from "react"
import Link from "next/link"
import { useSearchParams } from "next/navigation"

import type { AttachmentRef } from "@/api/access"
import {
  budgetApi,
  useBudgetMutation,
  useReserve,
  type Reserve,
  type ReserveSupplement,
  type ReserveTransfer,
  type SupplementStatus,
  type TransferStatus,
} from "@/api/budget"
import { fieldErrors } from "@/api/client"
import { useAccounts, useBudgetItems } from "@/api/finance"
import { ActionDialog } from "@/components/action-dialog"
import { Amount, Code, DateText, DateTimeText } from "@/components/amount"
import { AttachmentInput, AttachmentLink } from "@/components/attachment"
import { PageHeader } from "@/components/page"
import { QueryState } from "@/components/query-state"
import { SummaryTile, SummaryTiles } from "@/components/summary-tile"
import { AmountInput, DateInput } from "@/components/typed-inputs"
import { Button } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { Combobox, type Option } from "@/components/ui/combobox"
import { EmptyState, InlineMessage, StatusBadge, type Tone } from "@/components/ui/feedback"
import { Field, Select, Textarea } from "@/components/ui/field"
import { ItemName, td, tdEnd, th, thEnd, useBudgetYear } from "@/features/budget/shared"
import { ReportLink } from "@/features/reports/shared"
import { voucherHref } from "@/features/vouchers/shared"
import { asMoney, formatMoney, isZero, parseAmount, parseDate, parseInteger } from "@/lib/format"

const TRANSFER_TONE: Record<TransferStatus, Tone> = {
  PENDING_MEMBERS: "info",
  EXECUTED: "success",
  CANCELLED: "neutral",
}
const SUPPLEMENT_TONE: Record<SupplementStatus, Tone> = {
  PENDING_DEAN: "info",
  APPROVED: "success",
  REJECTED: "neutral",
}

/** ما تبدأ به المناقلة: من سند معلَّق أو من عجز بند، أو فارغة. */
type Start = { item: Option | null; amount: string; voucher: number | null }
const BLANK: Start = { item: null, amount: "", voucher: null }

/** المراجع الداخلي يسجّل قرار الاجتماع بمحضره (القسم 12.3). المبلغ يُكتب كما في المحضر. */
function TransferDialog({
  reserve,
  start,
  onClose,
}: {
  reserve: Reserve
  start: Start
  onClose: () => void
}) {
  const template = useBudgetItems()
  const accounts = useAccounts()
  const [item, setItem] = React.useState(start.item)
  const [amount, setAmount] = React.useState(start.amount)
  const [voucher, setVoucher] = React.useState(start.voucher)
  const [date, setDate] = React.useState("")
  const [attendees, setAttendees] = React.useState("")
  const [minutes, setMinutes] = React.useState<AttachmentRef | null>(null)
  const [cash, setCash] = React.useState("")
  const value = parseAmount(amount)
  const day = parseDate(date)
  const create = useBudgetMutation(() =>
    budgetApi.createTransfer(reserve.year, {
      to_item: item?.id ?? 0,
      amount: value ?? "",
      meeting_date: day ?? "",
      attendees: attendees.trim(),
      minutes: minutes?.id ?? 0,
      held_voucher: voucher,
      to_cash_account: parseInteger(cash),
    })
  )
  const errors = fieldErrors(create.error)
  const items = (template.data?.chapters ?? [])
    .flatMap((chapter) => chapter.sections.flatMap((section) => section.items))
    .filter((row) => row.is_active && !row.is_reserve)
  const held = reserve.held.filter((row) => row.item.id === item?.id)
  const cashAccounts = (accounts.data?.accounts ?? []).filter(
    (row) => row.is_active && !row.currency && ["BANK", "CASH"].includes(row.kind)
  )
  return (
    <ActionDialog
      open
      onOpenChange={(open) => {
        if (!open) onClose()
      }}
      title="مناقلة من الاحتياط"
      description={
        <>
          المتاح في الاحتياط <Amount value={reserve.available} />.{" "}
          {reserve.member_confirmation
            ? "تنتظر تأكيد أعضاء اللجنة، ثم تنفّذها أنت."
            : "تُنفَّذ فور تسجيلها، ويتولد قيدها."}
        </>
      }
      confirmLabel={reserve.member_confirmation ? "تسجيل المناقلة" : "تنفيذ المناقلة"}
      mutation={create}
      canSubmit={Boolean(
        item && value && day && attendees.trim() && minutes && (cash || !reserve.needs_cash_account)
      )}
    >
      <Field label="البند المستفيد" error={errors.to_item?.[0]}>
        {(props) => (
          <Combobox
            {...props}
            value={item}
            onChange={(next) => {
              setItem(next)
              setVoucher(null)
            }}
            options={items}
            placeholder="رمز البند أو اسمه"
          />
        )}
      </Field>
      {held.length > 0 ? (
        <Field label="السند المعلَّق (اختياري)" error={errors.held_voucher?.[0]}>
          {(props) => (
            <Select
              {...props}
              value={voucher ?? ""}
              onChange={(event) => setVoucher(parseInteger(event.target.value))}
            >
              <option value="">بلا سند محدد</option>
              {held.map((row) => (
                <option key={row.voucher} value={row.voucher}>
                  {row.title}: {row.description}
                </option>
              ))}
            </Select>
          )}
        </Field>
      ) : null}
      <div className="grid gap-4 md:grid-cols-2">
        <Field label="المبلغ" error={errors.amount?.[0]}>
          {(props) => <AmountInput {...props} value={amount} onChange={setAmount} />}
        </Field>
        <Field label="تاريخ الاجتماع" error={errors.meeting_date?.[0]}>
          {(props) => <DateInput {...props} value={date} onChange={setDate} />}
        </Field>
      </div>
      <Field label="الحضور" error={errors.attendees?.[0]}>
        {(props) => (
          <Textarea {...props} value={attendees} onChange={(e) => setAttendees(e.target.value)} />
        )}
      </Field>
      {reserve.needs_cash_account ? (
        <Field
          label="الحساب الذي يستلم المال"
          hint="للاحتياط حساب مستقل، فينتقل المال مع المناقلة."
          error={errors.to_cash_account?.[0]}
        >
          {(props) => (
            <Select {...props} value={cash} onChange={(event) => setCash(event.target.value)}>
              <option value="">اختر الحساب</option>
              {cashAccounts.map((row) => (
                <option key={row.id} value={row.id}>
                  {row.name}
                </option>
              ))}
            </Select>
          )}
        </Field>
      ) : null}
      <AttachmentInput
        label="محضر الاجتماع"
        value={minutes}
        onChange={setMinutes}
        error={errors.minutes?.[0]}
      />
    </ActionDialog>
  )
}

function SupplementDialog({ reserve }: { reserve: Reserve }) {
  const [amount, setAmount] = React.useState("")
  const [note, setNote] = React.useState("")
  const [decision, setDecision] = React.useState<AttachmentRef | null>(null)
  const value = parseAmount(amount)
  const create = useBudgetMutation(() =>
    budgetApi.createSupplement(reserve.year, {
      amount: value ?? "",
      decision: decision?.id ?? 0,
      note: note.trim(),
    })
  )
  const errors = fieldErrors(create.error)
  return (
    <ActionDialog
      trigger="اعتماد إضافي"
      title="اعتماد إضافي للاحتياط"
      description="يزيد سقف الاحتياط وحده بقرار مرفق. لا يسري قبل تأكيد العميد."
      confirmLabel="إرسال إلى العميد"
      mutation={create}
      canSubmit={Boolean(value && decision)}
      onDone={() => {
        setAmount("")
        setNote("")
        setDecision(null)
      }}
    >
      <Field label="المبلغ" error={errors.amount?.[0]}>
        {(props) => <AmountInput {...props} value={amount} onChange={setAmount} />}
      </Field>
      <AttachmentInput
        label="القرار"
        value={decision}
        onChange={setDecision}
        error={errors.decision?.[0]}
      />
      <Field label="ملاحظة (اختياري)">
        {(props) => <Textarea {...props} value={note} onChange={(e) => setNote(e.target.value)} />}
      </Field>
    </ActionDialog>
  )
}

/** أفعال المناقلة بحسب ما يعيده الخادم للمستخدم. */
function TransferActions({
  transfer,
}: {
  transfer: Pick<ReserveTransfer, "id" | "to_item" | "can_confirm" | "can_execute" | "can_withdraw">
}) {
  const confirm = useBudgetMutation(() => budgetApi.transferAction(transfer.id, "confirm"))
  const execute = useBudgetMutation(() => budgetApi.transferAction(transfer.id, "execute"))
  const withdraw = useBudgetMutation(() => budgetApi.transferAction(transfer.id, "withdraw"))
  const what = `المناقلة إلى ${transfer.to_item.code} ${transfer.to_item.name}`
  return (
    <div className="flex flex-wrap justify-end gap-2">
      {transfer.can_withdraw ? (
        <ActionDialog
          trigger="سحب"
          triggerFor={what}
          triggerVariant="quiet"
          title="سحب المناقلة"
          description="لا تُنفَّذ، وتبقى في السجل مسحوبة. ما سُجّل من تأكيدات لا ينتقل إلى مناقلة غيرها."
          confirmLabel="سحب المناقلة"
          mutation={withdraw}
        />
      ) : null}
      {transfer.can_confirm ? (
        <ActionDialog
          trigger="تأكيد"
          triggerFor={what}
          title="تأكيد المناقلة"
          description="تؤكد أن اللجنة قررتها كما في المحضر. ينفّذها المراجع الداخلي بعد اكتمال التأكيد."
          confirmLabel="تأكيد المناقلة"
          mutation={confirm}
        />
      ) : null}
      {transfer.can_execute ? (
        <ActionDialog
          trigger="تنفيذ"
          triggerFor={what}
          triggerVariant="primary"
          title="تنفيذ المناقلة"
          description="يزيد المتاح في البند وينقص الاحتياط، ويتولد القيد. لا رجعة فيه."
          confirmLabel="تنفيذ المناقلة"
          mutation={execute}
        />
      ) : null}
    </div>
  )
}

function SupplementActions({ row }: { row: ReserveSupplement }) {
  const [note, setNote] = React.useState("")
  const confirm = useBudgetMutation(() => budgetApi.supplementAction(row.id, "confirm"))
  const reject = useBudgetMutation(() => budgetApi.supplementAction(row.id, "reject", note.trim()))
  if (!row.can_decide) return null
  const what = `الاعتماد الإضافي ${formatMoney(asMoney(row.amount))}`
  return (
    <div className="flex flex-wrap justify-end gap-2">
      <ActionDialog
        trigger="رفض"
        triggerFor={what}
        triggerVariant="quiet"
        title="رفض الاعتماد الإضافي"
        description="لا يتغير سقف الاحتياط."
        confirmLabel="رفض الاعتماد"
        mutation={reject}
      >
        <Field label="السبب (اختياري)">
          {(props) => (
            <Textarea {...props} value={note} onChange={(e) => setNote(e.target.value)} />
          )}
        </Field>
      </ActionDialog>
      <ActionDialog
        trigger="تأكيد"
        triggerFor={what}
        triggerVariant="primary"
        title="تأكيد الاعتماد الإضافي"
        description={
          <>
            يزيد سقف الاحتياط بمبلغ <Amount value={row.amount} />، ويتولد قيده.
          </>
        }
        confirmLabel="تأكيد الاعتماد"
        mutation={confirm}
      />
    </div>
  )
}

/** ما يحتاج تغطية: سندات وقفت على الموازنة، وبنود متاحها سالب. */
function Needs({ reserve, onCover }: { reserve: Reserve; onCover: (start: Start) => void }) {
  const cover = (start: Start) =>
    reserve.can_transfer ? (
      <Button variant="secondary" onClick={() => onCover(start)}>
        تغطية بمناقلة
      </Button>
    ) : null
  return (
    <Card title="ما يحتاج تغطية">
      {reserve.held.length === 0 && reserve.deficits.length === 0 ? (
        <p className="text-sm text-text-muted">لا سند معلَّق على الموازنة، ولا بند تجاوز سقفه.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-sm">
            <caption className="sr-only">سندات معلَّقة وبنود عاجزة</caption>
            <thead>
              <tr className="bg-surface-alt text-text-muted">
                <th scope="col" className={th}>
                  البند
                </th>
                <th scope="col" className={th}>
                  السبب
                </th>
                <th scope="col" className={thEnd}>
                  التجاوز
                </th>
                {reserve.can_transfer ? (
                  <th scope="col" className={thEnd}>
                    الإجراء
                  </th>
                ) : null}
              </tr>
            </thead>
            <tbody>
              {reserve.held.map((row) => (
                <tr key={`${row.voucher}-${row.item.id}`} className="border-b border-border">
                  <th scope="row" className={`${td} text-start font-regular`}>
                    <ItemName item={row.item} strong />
                  </th>
                  <td className={td}>
                    <Link
                      href={voucherHref(row.voucher)}
                      className="font-semibold text-primary-strong underline-offset-2 hover:underline"
                    >
                      {row.title}
                    </Link>{" "}
                    <span className="text-text-muted">معلَّق · {row.description}</span>
                  </td>
                  <td className={tdEnd}>
                    <Amount value={row.overrun} tone="danger" />
                  </td>
                  {reserve.can_transfer ? (
                    <td className="px-3 py-1 text-end">
                      {cover({
                        item: row.item,
                        amount: formatMoney(asMoney(row.overrun)),
                        voucher: row.voucher,
                      })}
                    </td>
                  ) : null}
                </tr>
              ))}
              {reserve.deficits.map((row) => (
                <tr key={row.item.id} className="border-b border-border">
                  <th scope="row" className={`${td} text-start font-regular`}>
                    <ItemName item={row.item} strong />
                  </th>
                  <td className={td}>المنصرف والمحجوز فوق السقف</td>
                  <td className={tdEnd}>
                    <Amount value={row.amount} tone="danger" />
                  </td>
                  {reserve.can_transfer ? (
                    <td className="px-3 py-1 text-end">
                      {cover({
                        item: row.item,
                        amount: formatMoney(asMoney(row.amount)),
                        voucher: null,
                      })}
                    </td>
                  ) : null}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  )
}

function Transfers({ reserve }: { reserve: Reserve }) {
  const acts = reserve.transfers.some((r) => r.can_confirm || r.can_execute || r.can_withdraw)
  return (
    <Card title="المناقلات">
      {reserve.transfers.length === 0 ? (
        <EmptyState title="لا مناقلة في هذه السنة">
          يسجّلها المراجع الداخلي بمحضر الاجتماع الذي قررها.
        </EmptyState>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full table-wide border-collapse text-sm">
            <caption className="sr-only">مناقلات الاحتياط</caption>
            <thead>
              <tr className="bg-surface-alt text-text-muted">
                <th scope="col" className={th}>
                  البند المستفيد
                </th>
                <th scope="col" className={thEnd}>
                  المبلغ
                </th>
                <th scope="col" className={th}>
                  الاجتماع
                </th>
                <th scope="col" className={th}>
                  المحضر
                </th>
                <th scope="col" className={th}>
                  الحالة
                </th>
                {acts ? (
                  <th scope="col" className={thEnd}>
                    الإجراء
                  </th>
                ) : null}
              </tr>
            </thead>
            <tbody>
              {reserve.transfers.map((row) => (
                <tr key={row.id} className="border-b border-border align-top">
                  <th scope="row" className={`${td} text-start font-regular`}>
                    <ItemName item={row.to_item} strong />
                    {row.held_voucher ? (
                      <>
                        {" · "}
                        <Link
                          href={voucherHref(row.held_voucher)}
                          className="font-semibold text-primary-strong underline-offset-2 hover:underline"
                        >
                          السند
                        </Link>
                      </>
                    ) : null}
                  </th>
                  <td className={tdEnd}>
                    <Amount value={row.amount} />
                  </td>
                  <td className={td}>
                    <DateText value={row.meeting_date} />
                    <span className="block text-text-muted">{row.attendees}</span>
                  </td>
                  <td className={td}>
                    <AttachmentLink attachment={row.minutes} />
                  </td>
                  <td className={td}>
                    <StatusBadge tone={TRANSFER_TONE[row.status]}>{row.status_label}</StatusBadge>
                    <span className="mt-1 block text-text-muted">
                      {row.executed_at ? (
                        <>
                          <DateTimeText value={row.executed_at} />
                          {row.entry ? (
                            <>
                              {" · القيد "}
                              <Code>{row.entry}</Code>
                            </>
                          ) : null}
                        </>
                      ) : null}
                      {row.confirmations.length > 0 && !row.executed_at ? (
                        <span className="block">
                          أكدها: {row.confirmations.map((seat) => seat.label).join("، ")}
                        </span>
                      ) : null}
                      {row.waiting.length > 0 ? (
                        <span className="block">بقي: {row.waiting.join("، ")}</span>
                      ) : null}
                    </span>
                  </td>
                  {acts ? (
                    <td className="px-3 py-1 text-end">
                      <TransferActions transfer={row} />
                    </td>
                  ) : null}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  )
}

function Supplements({ reserve }: { reserve: Reserve }) {
  const acts = reserve.supplement_requests.some((row) => row.can_decide)
  return (
    <Card title="الاعتمادات الإضافية">
      {reserve.supplement_requests.length === 0 ? (
        <p className="text-sm text-text-muted">
          لا اعتماد إضافي. يُدخله الوكيل بقرار مرفق ويؤكده العميد، للاحتياط وحده.
        </p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full table-wide border-collapse text-sm">
            <caption className="sr-only">الاعتمادات الإضافية للاحتياط</caption>
            <thead>
              <tr className="bg-surface-alt text-text-muted">
                <th scope="col" className={thEnd}>
                  المبلغ
                </th>
                <th scope="col" className={th}>
                  القرار
                </th>
                <th scope="col" className={th}>
                  أدخله
                </th>
                <th scope="col" className={th}>
                  الحالة
                </th>
                {acts ? (
                  <th scope="col" className={thEnd}>
                    الإجراء
                  </th>
                ) : null}
              </tr>
            </thead>
            <tbody>
              {reserve.supplement_requests.map((row) => (
                <tr key={row.id} className="border-b border-border align-top">
                  <td className={tdEnd}>
                    <Amount value={row.amount} />
                  </td>
                  <td className={td}>
                    <AttachmentLink attachment={row.decision} />
                    {row.note ? <span className="block text-text-muted">{row.note}</span> : null}
                  </td>
                  <td className={td}>
                    {row.entered_by}
                    <span className="block text-text-muted">
                      <DateTimeText value={row.created_at} />
                    </span>
                  </td>
                  <td className={td}>
                    <StatusBadge tone={SUPPLEMENT_TONE[row.status]}>{row.status_label}</StatusBadge>
                    {row.decided_at ? (
                      <span className="mt-1 block text-text-muted">
                        <DateTimeText value={row.decided_at} />
                        {row.entry ? (
                          <>
                            {" · القيد "}
                            <Code>{row.entry}</Code>
                          </>
                        ) : null}
                      </span>
                    ) : null}
                  </td>
                  {acts ? (
                    <td className="px-3 py-1 text-end">
                      <SupplementActions row={row} />
                    </td>
                  ) : null}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  )
}

function ReserveView({
  reserve,
  asked,
  start,
  onStart,
}: {
  reserve: Reserve
  /** سند وصل من رابطه في صندوق الوارد: يفتح النموذج به. */
  asked: number | null
  start: Start | null
  onStart: (start: Start | null) => void
}) {
  const wanted = reserve.held.find((row) => row.voucher === asked)
  const opened = React.useRef(false)
  React.useEffect(() => {
    if (opened.current || !wanted || !reserve.can_transfer) return
    opened.current = true
    onStart({
      item: wanted.item,
      amount: formatMoney(asMoney(wanted.overrun)),
      voucher: wanted.voucher,
    })
  }, [wanted, reserve.can_transfer, onStart])
  return (
    <div className="flex flex-col gap-5">
      {reserve.approved ? null : (
        <InlineMessage tone="info">
          الموازنة لم تُعتمد بعد، فلا مناقلة ولا اعتماد إضافي.
        </InlineMessage>
      )}
      <SummaryTiles label="موقف الاحتياط">
        <SummaryTile
          label="السقف المصدَّق"
          value={<Amount value={reserve.ceiling} />}
          hint="كما في الموازنة"
        />
        <SummaryTile
          label="الاعتمادات الإضافية"
          value={<Amount value={reserve.supplements} />}
          hint="المؤكدة وحدها"
        />
        <SummaryTile
          label="نُقل إلى البنود"
          value={<Amount value={reserve.transferred} />}
          hint="المناقلات المنفَّذة"
        />
        <SummaryTile
          inverse
          label="الاحتياط المتاح"
          value={<Amount value={reserve.available} />}
          hint={isZero(reserve.available) ? "لا يكفي لمناقلة" : "يُنقل منه ولا يُصرف منه"}
        />
      </SummaryTiles>
      <Needs reserve={reserve} onCover={onStart} />
      <Transfers reserve={reserve} />
      <Supplements reserve={reserve} />
      {start ? (
        <TransferDialog
          key={`${start.voucher}-${start.item?.id}`}
          reserve={reserve}
          start={start}
          onClose={() => onStart(null)}
        />
      ) : null}
    </div>
  )
}

/** الاحتياط: موقفه ومناقلاته واعتماداته الإضافية (الشاشة 8، القالب أ). */
export function ReserveScreen() {
  const { query, row, picker } = useBudgetYear()
  const reserve = useReserve(row?.year ?? 0, Boolean(row?.status))
  const asked = parseInteger(useSearchParams().get("voucher") ?? "")
  const [start, setStart] = React.useState<Start | null>(null)
  const data = row?.status ? reserve.data : undefined
  return (
    <>
      <PageHeader
        title="الاحتياط"
        description="التغطية من الاحتياط وحده، بقرار اجتماع ومحضره."
        actions={
          <>
            {picker()}
            {data ? <ReportLink report="reserve" params={{ year: data.year }} /> : null}
            {data?.can_supplement ? <SupplementDialog key={data.year} reserve={data} /> : null}
            {data?.can_transfer ? (
              <Button onClick={() => setStart(BLANK)}>مناقلة جديدة</Button>
            ) : null}
          </>
        }
      />
      {data ? (
        <ReserveView
          key={data.year}
          reserve={data}
          asked={asked}
          start={start}
          onStart={setStart}
        />
      ) : (
        <Card>
          {query.data && !row?.status ? (
            <EmptyState title={row ? `لا موازنة لسنة ${row.year} بعد` : "لا سنة مالية بعد"}>
              يظهر الاحتياط هنا بعد إدخال موازنة السنة.
            </EmptyState>
          ) : (
            <QueryState query={query.data ? reserve : query} />
          )}
        </Card>
      )}
    </>
  )
}
