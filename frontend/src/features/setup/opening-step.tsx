"use client"

import * as React from "react"
import Link from "next/link"
import { PlusIcon, Trash2Icon } from "lucide-react"

import { uploadAttachment } from "@/api/access"
import { errorMessage, fieldErrors } from "@/api/client"
import {
  useOpening,
  useOpeningReplies,
  useVoucher,
  useVoucherMutation,
  voucherApi,
  type Opening,
  type OpeningAccount,
  type OpeningWrite,
  type Voucher,
} from "@/api/vouchers"
import { ActionDialog } from "@/components/action-dialog"
import { Amount, Code, DateText, MonthText } from "@/components/amount"
import { AttachButton, AttachmentList } from "@/components/attachment"
import { QueryState } from "@/components/query-state"
import { useOfflineReason } from "@/components/shell/connection"
import { AmountInput, MonthSelect } from "@/components/typed-inputs"
import { Button, buttonClass } from "@/components/ui/button"
import { Combobox, type Option } from "@/components/ui/combobox"
import { DisabledReason, InlineMessage } from "@/components/ui/feedback"
import { Input } from "@/components/ui/field"
import { AssetCardList, AssetCardsEditor } from "@/features/registers/asset-cards"
import { cardsOf, newCard, readCards, type CardDraft } from "@/features/registers/cards"
import { openingDifferences } from "@/features/setup/opening-diff"
import { DraftConflict } from "@/features/vouchers/draft-conflict"
import { VoucherBadge, voucherHref } from "@/features/vouchers/shared"
import { StaffPicker } from "@/features/payroll/staff-picker"
import { PayeePicker } from "@/features/vouchers/line-table"
import { asMoney, formatMoney, latinDigits, parseAmount, parseRate, shiftMonth } from "@/lib/format"
import { useUnsaved } from "@/lib/use-unsaved"

const FORM_ID = "opening-balances"
const SIDE = { DEBIT: "مدين", CREDIT: "دائن" } as const

type RowDraft = {
  key: string
  account: Option | null
  accountText: string
  payee: Option | null
  payeeText: string
  amount: string
  fcAmount: string
  rate: string
  /** أقساط السلفة المتبقية (القسم 10.4). */
  schedule: SlotDraft[]
  /** بطاقات حساب أصل ثابت (القسم 19.1). */
  cards: CardDraft[]
}

type SlotDraft = { key: string; month: string; amount: string }

let slotCount = 0
function newSlot(patch: Partial<SlotDraft> = {}): SlotDraft {
  slotCount += 1
  return { key: `slot-${slotCount}`, month: "", amount: "", ...patch }
}

let rowCount = 0
function newRow(patch: Partial<RowDraft> = {}): RowDraft {
  rowCount += 1
  return {
    key: `opening-${rowCount}`,
    account: null,
    accountText: "",
    payee: null,
    payeeText: "",
    amount: "",
    fcAmount: "",
    rate: "",
    schedule: [],
    cards: [],
    ...patch,
  }
}

function rowsOfOpening(opening: Opening): RowDraft[] {
  const rows = opening.rows.map((row) =>
    newRow({
      account: { id: row.account.id, code: row.account.code, name: row.account.name },
      payee: row.payee,
      amount: formatMoney(asMoney(row.amount)),
      fcAmount: row.fc_amount ? formatMoney(asMoney(row.fc_amount)) : "",
      rate: row.fx_rate ?? "",
      schedule: row.schedule.map((slot) =>
        newSlot({ month: slot.month, amount: formatMoney(asMoney(slot.amount)) })
      ),
      cards: cardsOf(row.assets),
    })
  )
  return rows.length > 0 ? rows : [newRow()]
}

/** أقساط الصف كما تُرسل. مطابقة مجموعها للرصيد يفحصها الخادم (R64). */
function readSchedule(row: RowDraft, errors: Record<string, string>) {
  const schedule: { month: string; amount: string }[] = []
  for (const slot of row.schedule) {
    const amount = parseAmount(slot.amount)
    if (!slot.month || !amount) errors[`${row.key}.schedule`] = "اكتب شهر كل قسط ومبلغه."
    else schedule.push({ month: slot.month, amount })
  }
  if (row.schedule.length === 0) {
    errors[`${row.key}.schedule`] = "اكتب الأقساط المتبقية من السلفة."
  }
  return schedule
}

/** الصفوف كما تُرسل، وما لا يمكن إرساله بمفتاح حقله. القواعد والفرق على 31101 من الخادم. */
function readRows(rows: RowDraft[], accounts: OpeningAccount[]) {
  const errors: Record<string, string> = {}
  const keys: string[] = []
  const body: OpeningWrite["rows"] = []
  for (const row of rows) {
    const account = accounts.find((item) => item.id === row.account?.id)
    const started = Boolean(row.accountText || row.payee || row.amount || row.fcAmount)
    if (!account) {
      if (started) errors[`${row.key}.account`] = "اختر الحساب من القائمة."
      continue
    }
    if (row.payeeText) errors[`${row.key}.payee`] = "اختر المستفيد من القائمة."
    keys.push(row.key)
    if (account.currency) {
      const fc = parseAmount(row.fcAmount)
      const rate = parseRate(row.rate)
      if (!fc || !rate) errors[`${row.key}.fc_amount`] = "اكتب الرصيد بعملته وسعر الصرف."
      body.push({ account: account.id, payee: row.payee?.id ?? null, fc_amount: fc, fx_rate: rate })
    } else {
      const amount = parseAmount(row.amount)
      if (!amount) errors[`${row.key}.amount`] = "اكتب الرصيد بأرقام وخانتين على الأكثر."
      const schedule = account.requires_schedule ? readSchedule(row, errors) : []
      const cards =
        account.kind === "FIXED_ASSET" ? readCards(row.cards) : { body: [], error: null }
      if (cards.error) errors[`${row.key}.assets`] = cards.error
      body.push({
        account: account.id,
        payee: row.payee?.id ?? null,
        amount,
        schedule,
        assets: cards.body,
      })
    }
  }
  return { body: { rows: body }, keys, errors, signature: JSON.stringify([body, errors]) }
}

function OpeningTable({ opening }: { opening: Opening }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse text-sm">
        <caption className="sr-only">الأرصدة الافتتاحية المحفوظة</caption>
        <tbody>
          {opening.rows.map((row, index) => (
            <tr key={index} className="border-b border-border">
              <td className="px-3 py-2">
                <Code>{row.account.code}</Code> {row.account.name}
                {row.payee ? <span className="text-text-muted"> · {row.payee.name}</span> : null}
                {row.schedule.length > 0 ? (
                  <ul className="flex flex-wrap gap-x-4 text-text-muted">
                    {row.schedule.map((slot) => (
                      <li key={slot.month}>
                        <MonthText value={slot.month} />: <Amount value={slot.amount} />
                      </li>
                    ))}
                  </ul>
                ) : null}
                {row.assets.length > 0 ? <AssetCardList cards={row.assets} /> : null}
              </td>
              <td className="px-3 py-2">{SIDE[row.side]}</td>
              <td className="px-3 py-2 text-end">
                <Amount value={row.amount} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

/** ما كوّنه الخادم من آخر حفظ: المجموع والفرق على فائض السنوات السابقة. */
function OpeningTotals({ opening }: { opening: Opening }) {
  const credit = /[1-9]/.test(opening.equity_credit)
  const gap = credit ? opening.equity_credit : opening.equity_debit
  return (
    <dl className="flex flex-wrap gap-6 text-sm">
      <div>
        <dt className="text-text-muted">مجموع القيد بعد آخر حفظ</dt>
        <dd className="text-figure font-semibold">
          <Amount value={opening.total} />
        </dd>
      </div>
      <div>
        <dt className="text-text-muted">
          الفرق على <Code>31101</Code> {/[1-9]/.test(gap) ? (credit ? "دائن" : "مدين") : null}
        </dt>
        <dd className="text-figure font-semibold">
          <Amount value={gap} />
        </dd>
      </div>
    </dl>
  )
}

function OpeningFiles({
  id,
  writeFile,
}: {
  id: number
  writeFile: (write: () => Promise<Voucher>) => Promise<Voucher>
}) {
  const voucher = useVoucher(id)
  const attach = useVoucherMutation(async (file: File) => {
    const uploaded = await uploadAttachment(file)
    return writeFile(() => voucherApi.attach(id, uploaded.id))
  })
  const detach = useVoucherMutation((file: number) => writeFile(() => voucherApi.detach(id, file)))
  const files = voucher.data?.attachments.filter((file) => !file.removed) ?? []
  return (
    <div className="flex flex-col gap-2">
      <h3 className="text-sm font-semibold text-text-secondary">مستندات الأرصدة</h3>
      {files.length > 0 ? (
        <AttachmentList
          attachments={files}
          removing={detach.isPending}
          onRemove={(file) => detach.mutate(file)}
        />
      ) : null}
      <AttachButton
        onFile={(file) => attach.mutate(file)}
        pending={attach.isPending}
        error={errorMessage(attach.error ?? detach.error)}
      />
    </div>
  )
}

/** جدول أقساط سلفة قائمة قبل بدء التشغيل: شهور متتابعة من شهر البدء. */
function ScheduleEditor({
  row,
  at,
  from,
  onChange,
}: {
  row: RowDraft
  at: string
  from: string
  onChange: (schedule: SlotDraft[]) => void
}) {
  const patch = (key: string, change: Partial<SlotDraft>) =>
    onChange(row.schedule.map((slot) => (slot.key === key ? { ...slot, ...change } : slot)))
  const last = row.schedule.at(-1)?.month
  return (
    <div className="flex flex-col items-start gap-2">
      <p className="text-text-secondary">الأقساط المتبقية، ومجموعها يساوي الرصيد:</p>
      {row.schedule.map((slot, index) => (
        <div key={slot.key} className="flex flex-wrap items-center gap-2">
          <div className="w-amount">
            <MonthSelect
              aria-label={`شهر القسط ${index + 1}، ${at}`}
              from={from}
              count={36}
              value={slot.month}
              onChange={(month) => patch(slot.key, { month })}
            />
          </div>
          <div className="w-amount">
            <AmountInput
              aria-label={`مبلغ القسط ${index + 1}، ${at}`}
              value={slot.amount}
              onChange={(amount) => patch(slot.key, { amount })}
            />
          </div>
          <button
            type="button"
            aria-label={`حذف القسط ${index + 1}، ${at}`}
            className="inline-flex size-control items-center justify-center rounded-md text-text-secondary hover:bg-surface-alt hover:text-text"
            onClick={() => onChange(row.schedule.filter((item) => item.key !== slot.key))}
          >
            <Trash2Icon aria-hidden="true" className="size-icon" strokeWidth={1.8} />
          </button>
        </div>
      ))}
      <Button
        variant="quiet"
        onClick={() =>
          onChange([...row.schedule, newSlot({ month: last ? shiftMonth(last, 1) : from })])
        }
      >
        <PlusIcon aria-hidden="true" className="size-icon" strokeWidth={1.8} />
        قسط
      </Button>
    </div>
  )
}

/** القيد الذي جاءت منه صفوف الشاشة. 0: لم يُعرض قيد بعد. */
type Seen = { id: number | null; revision: number }
const seenOf = (opening: Opening): Seen => ({
  id: opening.voucher?.id ?? null,
  revision: opening.voucher?.revision ?? 0,
})

/**
 * `seen` القيد الذي كُتبت عليه الصفوف ومراجعته، لا آخر ما قُرئ: `opening` تُعاد قراءته والصفوف
 * باقية، فلو أُرسلت مراجعته لحُفظ القديم فوق الجديد. ومعرّفه معها: قيد حُذف وأُدخل غيره يحمل الرقم
 * نفسه. اختلفا: يُعرض الفرق ولا حفظ ولا إرسال حتى يُختار.
 */
function OpeningEditor({ opening }: { opening: Opening }) {
  const offline = useOfflineReason()
  const [rows, setRows] = React.useState(() => rowsOfOpening(opening))
  const read = readRows(rows, opening.accounts)
  const [savedSignature, setSavedSignature] = React.useState(read.signature)
  const [attempted, setAttempted] = React.useState(false)
  const [seen, setSeen] = React.useState(() => seenOf(opening))
  /** آخر ما خرج للحفظ وما بُني عليه. قد يصل الخادم ويضيع رده. */
  const [sent, setSent] = React.useState<{ signature: string; on: Seen } | null>(null)
  const replies = useOpeningReplies()

  const now = seenOf(opening)
  // قراءة أقدم من آخر كتابة لنا ليست تغييراً من غيرنا.
  const moved =
    now.id !== seen.id ? now.id !== null || seen.id !== null : now.revision > seen.revision
  const theirs = React.useMemo(() => {
    const kept = rowsOfOpening(opening)
    return { rows: kept, read: readRows(kept, opening.accounts) }
  }, [opening])
  // حفظ لنا وصل وضاع رده: يُبنى عليه بلا سؤال.
  const ours =
    moved &&
    sent !== null &&
    sent.signature === theirs.read.signature &&
    (sent.on.id === null
      ? seen.id === null
      : now.id === sent.on.id && now.revision === sent.on.revision + 1)
  if (ours) {
    setSeen(now)
    setSavedSignature(theirs.read.signature)
    setSent(null)
  }
  const dirty = read.signature !== savedSignature
  useUnsaved(FORM_ID, dirty)

  /**
   * كتابات هذه النافذة واحدة بعد أخرى، كل منها على المراجعة التي ردّت بها سابقتها: مرفق اختير والحفظ
   * في الطريق كتابة من هنا، لا تغيير من نافذة أخرى.
   */
  const latest = React.useRef(seen)
  React.useEffect(() => {
    latest.current = seen
  }, [seen])
  const accept = (next: Seen) => {
    latest.current = next
    setSeen(next)
  }
  const queue = React.useRef<Promise<unknown>>(Promise.resolve())
  const inTurn = <T,>(write: () => Promise<T>): Promise<T> => {
    const turn = queue.current.then(write)
    queue.current = turn.catch(() => undefined)
    return turn
  }

  const save = useVoucherMutation((shot: ReturnType<typeof readRows>) =>
    inTurn(async () => {
      const on = latest.current
      setSent({ signature: shot.signature, on })
      const reply = await voucherApi.saveOpening({
        ...shot.body,
        voucher: on.id,
        revision: on.revision,
      })
      replies.saved(reply)
      accept(seenOf(reply))
      setSavedSignature(shot.signature)
      return reply
    })
  )
  const submit = useVoucherMutation(() =>
    inTurn(async () => {
      const { id, revision } = latest.current
      if (id === null) throw new Error("إرسال بلا أرصدة محفوظة")
      return voucherApi.submit(id, revision)
    })
  )
  /** مرفق من هنا يزيد المراجعة واحدة. إن زادت أكثر فقد كتب غيرنا بينهما، ويُعرض فرقه. */
  const writeFile = (write: () => Promise<Voucher>) =>
    inTurn(async () => {
      const voucher = await write()
      const { id, revision } = latest.current
      if (voucher.id === id && voucher.revision === revision + 1)
        accept({ id, revision: revision + 1 })
      replies.changed(voucher)
      return voucher
    })

  const conflict = moved && !save.isPending
  const resolve = (choice: "mine" | "theirs") => {
    if (choice === "theirs") {
      setRows(theirs.rows)
      setAttempted(false)
    }
    accept(now)
    setSavedSignature(theirs.read.signature)
    save.reset()
    submit.reset()
  }
  const blocked = conflict ? "راجع أولاً ما تغيّر من نافذة أخرى." : null

  const errors: Record<string, string> = attempted ? { ...read.errors } : {}
  for (const [field, messages] of Object.entries(fieldErrors(save.error))) {
    const match = /^rows\.(\d+)\.(\w+)/.exec(field)
    const key = read.keys.find((_, index) => String(index + 1) === match?.[1])
    if (key && match && messages[0]) errors[`${key}.${match[2]}`] = messages[0]
  }
  const change = (key: string, patch: Partial<RowDraft>) => {
    save.reset()
    setRows((old) => old.map((row) => (row.key === key ? { ...row, ...patch } : row)))
  }
  const problem = (key: string) =>
    errors[key] ? (
      <p id={`${key}-error`} className="pt-1 text-sm text-danger dark:text-danger-strong">
        {errors[key]}
      </p>
    ) : null
  const aria = (key: string, label: string) => ({
    "aria-label": label,
    "aria-invalid": errors[key] ? true : undefined,
    "aria-describedby": errors[key] ? `${key}-error` : undefined,
  })
  const cell = "px-1 py-2 align-top"
  const head = "px-3 py-2 text-start font-semibold"

  return (
    <div className="flex flex-col gap-4">
      {conflict ? (
        <DraftConflict
          differences={openingDifferences({ rows, read }, theirs)}
          note="لا فرق في الأرصدة. راجع مستنداتها أدناه."
          onTheirs={() => resolve("theirs")}
          onMine={() => resolve("mine")}
        />
      ) : null}
      <p className="text-sm text-text-secondary">
        اكتب رصيد كل حساب كما هو في{" "}
        {opening.go_live_date ? <DateText value={opening.go_live_date} /> : null}. يضع النظام كل
        حساب في جانب طبيعته، ويرحّل الفرق على فائض السنوات السابقة.
      </p>
      <div className="overflow-x-auto">
        <table className="w-full border-collapse text-sm">
          <caption className="sr-only">الأرصدة الافتتاحية</caption>
          <thead>
            <tr className="bg-surface-alt text-text-muted">
              <th scope="col" className={head}>
                الحساب
              </th>
              <th scope="col" className={head}>
                المستفيد
              </th>
              <th scope="col" className={head}>
                الجانب
              </th>
              <th scope="col" className="px-3 py-2 text-end font-semibold">
                الرصيد
              </th>
              <th scope="col">
                <span className="sr-only">حذف</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row, index) => {
              const account = opening.accounts.find((item) => item.id === row.account?.id)
              const at = `السطر ${index + 1}`
              const carded = account?.kind === "FIXED_ASSET"
              return (
                <React.Fragment key={row.key}>
                  <tr
                    className={
                      account?.requires_schedule || carded ? undefined : "border-b border-border"
                    }
                  >
                    <td className={`${cell} w-2/5`}>
                      <Combobox
                        {...aria(`${row.key}.account`, `الحساب، ${at}`)}
                        value={row.account}
                        onChange={(value) =>
                          change(row.key, {
                            account: value,
                            accountText: "",
                            payee: null,
                            payeeText: "",
                            fcAmount: "",
                            rate: "",
                            schedule: [],
                            cards:
                              opening.accounts.find((item) => item.id === value?.id)?.kind ===
                              "FIXED_ASSET"
                                ? [newCard()]
                                : [],
                          })
                        }
                        onUnresolved={(text) => change(row.key, { accountText: text })}
                        options={opening.accounts}
                        placeholder="الرمز أو الاسم"
                      />
                      {problem(`${row.key}.account`)}
                    </td>
                    <td className={cell}>
                      {account?.requires_schedule ? (
                        <StaffPicker
                          {...aria(`${row.key}.payee`, `الموظف، ${at}`)}
                          by="payee"
                          value={row.payee}
                          onChange={(value) => change(row.key, { payee: value, payeeText: "" })}
                          onUnresolved={(text) => change(row.key, { payeeText: text })}
                        />
                      ) : account?.requires_payee ? (
                        <PayeePicker
                          {...aria(`${row.key}.payee`, `المستفيد، ${at}`)}
                          value={row.payee}
                          onChange={(value) => change(row.key, { payee: value, payeeText: "" })}
                          onUnresolved={(text) => change(row.key, { payeeText: text })}
                          kinds={[]}
                        />
                      ) : null}
                      {problem(`${row.key}.payee`)}
                    </td>
                    <td className="px-3 py-4 align-top">
                      {account ? SIDE[account.normal_balance] : null}
                    </td>
                    <td className={cell}>
                      {account?.currency ? (
                        <div className="flex flex-col gap-1">
                          <AmountInput
                            {...aria(
                              `${row.key}.fc_amount`,
                              `الرصيد بعملة ${account.currency}، ${at}`
                            )}
                            placeholder={account.currency}
                            value={row.fcAmount}
                            onChange={(text) => change(row.key, { fcAmount: text })}
                          />
                          <Input
                            aria-label={`سعر الصرف، ${at}`}
                            dir="ltr"
                            inputMode="decimal"
                            autoComplete="off"
                            placeholder="سعر الصرف"
                            value={row.rate}
                            onChange={(e) => change(row.key, { rate: latinDigits(e.target.value) })}
                          />
                          {problem(`${row.key}.fc_amount`)}
                        </div>
                      ) : (
                        <>
                          <AmountInput
                            {...aria(`${row.key}.amount`, `الرصيد، ${at}`)}
                            value={row.amount}
                            onChange={(text) => change(row.key, { amount: text })}
                          />
                          {problem(`${row.key}.amount`)}
                        </>
                      )}
                    </td>
                    <td className="w-control py-2 align-top">
                      <button
                        type="button"
                        aria-label={`حذف ${at}`}
                        className="inline-flex size-control items-center justify-center rounded-md text-text-secondary hover:bg-surface-alt hover:text-text"
                        onClick={() => {
                          const rest = rows.filter((item) => item.key !== row.key)
                          save.reset()
                          setRows(rest.length > 0 ? rest : [newRow()])
                        }}
                      >
                        <Trash2Icon aria-hidden="true" className="size-icon" strokeWidth={1.8} />
                      </button>
                    </td>
                  </tr>
                  {account?.requires_schedule && opening.go_live_date ? (
                    <tr className="border-b border-border">
                      <td colSpan={5} className="px-3 pb-3">
                        <ScheduleEditor
                          row={row}
                          at={at}
                          from={shiftMonth(opening.go_live_date, 0)}
                          onChange={(schedule) => change(row.key, { schedule })}
                        />
                        {problem(`${row.key}.schedule`)}
                      </td>
                    </tr>
                  ) : null}
                  {carded ? (
                    <tr className="border-b border-border">
                      <td colSpan={5} className="px-3 pb-3">
                        <AssetCardsEditor
                          cards={row.cards}
                          at={at}
                          dated
                          error={errors[`${row.key}.assets`]}
                          onChange={(cards) => change(row.key, { cards })}
                        />
                      </td>
                    </tr>
                  ) : null}
                </React.Fragment>
              )
            })}
          </tbody>
        </table>
      </div>
      <Button
        variant="quiet"
        className="self-start"
        onClick={() => setRows((old) => [...old, newRow()])}
      >
        سطر جديد
      </Button>
      {opening.voucher ? <OpeningTotals opening={opening} /> : null}
      {opening.voucher ? <OpeningFiles id={opening.voucher.id} writeFile={writeFile} /> : null}
      {save.error ? <InlineMessage tone="danger">{errorMessage(save.error)}</InlineMessage> : null}
      <div className="flex flex-wrap items-start justify-end gap-2">
        <DisabledReason reason={offline ?? blocked}>
          <Button
            variant="secondary"
            loading={save.isPending}
            disabled={!dirty}
            onClick={() => {
              setAttempted(true)
              if (Object.keys(read.errors).length === 0) save.mutate(read)
            }}
          >
            حفظ الأرصدة
          </Button>
        </DisabledReason>
        {opening.voucher?.actions.includes("SUBMIT") ? (
          <ActionDialog
            trigger="إرسال للمراجع الداخلي"
            triggerVariant="primary"
            title="إرسال الأرصدة الافتتاحية"
            description={
              <>
                يُرسل قيد مجموعه <Amount value={opening.total} /> إلى المراجع الداخلي ليؤكده. بتأكيده
                يُرحَّل، ثم لا تُعدَّل الأرصدة ولا تاريخ البدء.
              </>
            }
            confirmLabel="إرسال الأرصدة"
            mutation={submit}
            disabledReason={
              blocked ?? (dirty ? "احفظ الأرصدة أولاً." : (opening.issues[0]?.message ?? null))
            }
          />
        ) : null}
      </div>
    </div>
  )
}

/**
 * الخطوة 3 من القسم المالي (القسم 19.1): المدير المالي يدخل الأرصدة ويرسلها، والمراجع الداخلي
 * يؤكدها من صندوقه. لا رقم يُحسب هنا.
 */
export function OpeningStep({ goLive }: { goLive: string | null }) {
  const query = useOpening()
  const opening = query.data
  if (!goLive) {
    return (
      <InlineMessage tone="info">
        الأرصدة بتاريخ بدء التشغيل. حدده في الخطوة 1 ثم أدخلها.
      </InlineMessage>
    )
  }
  // الصفوف تُملأ مرة عند الفتح: من الخادم الآن، لا مما قُرئ قبله.
  if (!opening || !query.isFetchedAfterMount) return <QueryState query={query} />
  if (opening.can_edit) return <OpeningEditor key={goLive} opening={opening} />
  if (!opening.voucher) {
    return <InlineMessage tone="info">لم تُدخل أرصدة بعد. يدخلها المدير المالي.</InlineMessage>
  }
  return (
    <div className="flex flex-col gap-4">
      <p className="flex flex-wrap items-center gap-2 text-sm">
        <VoucherBadge status={opening.voucher.status} label={opening.voucher.status_label} />
        {opening.voucher.status === "PAID"
          ? "رُحّل القيد الافتتاحي، فلا تُعدَّل أرصدته."
          : "القيد الافتتاحي ينتظر تأكيد المراجع الداخلي."}
      </p>
      <OpeningTable opening={opening} />
      <OpeningTotals opening={opening} />
      <div className="flex justify-end">
        <Link href={voucherHref(opening.voucher.id)} className={buttonClass("secondary")}>
          عرض القيد
        </Link>
      </div>
    </div>
  )
}
