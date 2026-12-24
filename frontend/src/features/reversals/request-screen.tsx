"use client"

import * as React from "react"
import Link from "next/link"
import { useRouter } from "next/navigation"

import { errorMessage, fieldErrors } from "@/api/client"
import {
  reversalApi,
  useReversalOptions,
  type ReversalCase,
  type ReversalOptions,
  type ReversalOptionLine,
  type ReversalWrite,
} from "@/api/reversals"
import { useVoucher, useVoucherMutation, type Voucher } from "@/api/vouchers"
import { ActionDialog } from "@/components/action-dialog"
import { Amount, Code } from "@/components/amount"
import { ActionBar, PageHeader } from "@/components/page"
import { QueryState } from "@/components/query-state"
import { AmountInput } from "@/components/typed-inputs"
import { buttonClass } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { Combobox, type Option } from "@/components/ui/combobox"
import { EmptyState, InlineMessage, StatusBadge } from "@/components/ui/feedback"
import { Field, Input, Select, Textarea } from "@/components/ui/field"
import { td, tdEnd, th, thEnd } from "@/features/payroll/shared"
import { CASE_EFFECT, reversalHref } from "@/features/reversals/shared"
import { PayeePicker } from "@/features/vouchers/line-table"
import { VoucherBadge, voucherHref, VoucherName } from "@/features/vouchers/shared"
import { matchesSearch } from "@/lib/arabic"
import { asMoney, formatMoney, isZero, parseAmount, parseInteger } from "@/lib/format"
import { useQueryId } from "@/lib/use-query-id"
import { useUnsaved } from "@/lib/use-unsaved"

const MIN_REASON = 5
/** كشف بموظفين أكثر من هذا يُبحث فيه بالاسم. */
const SEARCHABLE = 10

type CardChoice = { kind: "" | "RETURN" | "PRICE_REDUCTION"; amount: string }
const NO_CHOICE: CardChoice = { kind: "", amount: "" }

/** بطاقات سطر أصل ثابت: لكل بطاقة وحدها، أُعيدت بتكلفتها أو بقيت واستُرد من ثمنها (القسم 14.3). */
function AssetShares({
  line,
  choices,
  onChange,
}: {
  line: ReversalOptionLine
  choices: Record<number, CardChoice>
  onChange: (asset: number, choice: CardChoice) => void
}) {
  return (
    <ul aria-label={`بطاقات السطر ${line.line_no}`} className="flex flex-col gap-3">
      {line.assets.map((asset) => {
        const choice = choices[asset.id] ?? NO_CHOICE
        const name = [asset.description, asset.serial_no].filter(Boolean).join("، ")
        return (
          <li key={asset.id} className="flex flex-wrap items-center gap-3">
            <span className="min-w-0 flex-1">
              {asset.description}{" "}
              {asset.serial_no ? <Code className="text-text-muted">{asset.serial_no}</Code> : null}
              <span className="block text-text-muted">
                <Amount value={asset.cost} />
              </span>
            </span>
            {asset.can_return || asset.can_reduce ? (
              <>
                <div className="w-amount">
                  <Select
                    aria-label={`ما حدث للأصل: ${name}`}
                    value={choice.kind}
                    onChange={(event) =>
                      onChange(asset.id, {
                        ...choice,
                        kind: event.target.value as CardChoice["kind"],
                      })
                    }
                  >
                    <option value="">لم يُسترد منه</option>
                    {asset.can_return ? <option value="RETURN">أُعيد للمورّد</option> : null}
                    {asset.can_reduce ? (
                      <option value="PRICE_REDUCTION">بقي وخُفِّض ثمنه</option>
                    ) : null}
                  </Select>
                </div>
                {choice.kind === "PRICE_REDUCTION" ? (
                  <div className="w-amount">
                    <AmountInput
                      aria-label={`المسترد من ثمنه: ${name}`}
                      value={choice.amount}
                      onChange={(amount) => onChange(asset.id, { ...choice, amount })}
                    />
                  </div>
                ) : null}
              </>
            ) : asset.pending_request !== null ? (
              <PendingLink id={asset.pending_request} />
            ) : (
              <StatusBadge tone="neutral">
                {asset.recovered ? "استُنفد استرداده" : asset.status_label}
              </StatusBadge>
            )}
          </li>
        )
      })}
    </ul>
  )
}

function PendingLink({ id }: { id: number }) {
  return (
    <Link
      href={reversalHref(id)}
      className="font-semibold text-primary-strong underline underline-offset-2"
    >
      عليه طلب لم ينتهِ
    </Link>
  )
}

/** لماذا لا يُختار هذا السطر الآن. */
function lineState(line: ReversalOptionLine) {
  // حق سطر الأصل لكل بطاقة: ما بقي منه يُختار، وحال كل بطاقة تحته.
  if (line.is_asset && line.can_recover) return null
  if (line.pending_request !== null) {
    return <PendingLink id={line.pending_request} />
  }
  if (line.recovery !== "NONE") return <StatusBadge tone="neutral">استُنفد استرداده</StatusBadge>
  if (line.reclassified) return <StatusBadge tone="outline">أُعيد تصنيفه</StatusBadge>
  return null
}

function CaseChoice({
  cases,
  value,
  onChange,
}: {
  cases: ReversalOptions["cases"]
  value: ReversalCase | ""
  onChange: (value: ReversalCase) => void
}) {
  return (
    <fieldset className="flex flex-col gap-2">
      <legend className="sr-only">نوع التصحيح</legend>
      {cases.map((row) => {
        const key = row.value as ReversalCase
        return (
          <label
            key={key}
            className="flex cursor-pointer items-start gap-3 rounded-md border border-border-strong px-3 py-2 text-sm hover:border-border-hover hover:bg-surface-alt"
          >
            <input
              type="radio"
              name="reversal-case"
              aria-labelledby={`case-${key}`}
              aria-describedby={`effect-${key}`}
              className="mt-px size-icon shrink-0 accent-primary"
              checked={value === key}
              onChange={() => onChange(key)}
            />
            <span className="flex flex-col">
              <span id={`case-${key}`} className="font-semibold">
                {row.label}
              </span>
              <span id={`effect-${key}`} className="text-text-muted">
                {CASE_EFFECT[key]}
              </span>
            </span>
          </label>
        )
      })}
    </fieldset>
  )
}

function RequestForm({ voucher, options }: { voucher: Voucher; options: ReversalOptions }) {
  const router = useRouter()
  const payroll = options.employees.length > 0
  const [kind, setKind] = React.useState<ReversalCase | "">("")
  const [picked, setPicked] = React.useState<ReadonlySet<number>>(new Set())
  const [amounts, setAmounts] = React.useState<Record<number, string>>({})
  const [cards, setCards] = React.useState<Record<number, CardChoice>>({})
  const [target, setTarget] = React.useState<Option | null>(null)
  const [cash, setCash] = React.useState("")
  const [debtor, setDebtor] = React.useState<Option | null>(null)
  const [reason, setReason] = React.useState("")
  const [search, setSearch] = React.useState("")
  useUnsaved("reversal-request", kind !== "" || picked.size > 0 || reason.trim() !== "")

  const recovering = kind === "RECOVERED" || kind === "NOT_RECOVERED"
  const free = (line: ReversalOptionLine) =>
    kind === "RECLASSIFY" ? line.can_reclassify : line.can_recover
  const units = payroll
    ? options.employees.map((row) => ({ id: row.id, free: row.can_recover }))
    : options.lines.map((row) => ({ id: row.id, free: free(row) }))
  // تغيّر نوع التصحيح يغيّر ما يُختار: ما لم يعد متاحاً لا يُرسل.
  const chosen = units.filter((row) => row.free && picked.has(row.id)).map((row) => row.id)
  const every = units.length > 0 && chosen.length === units.length
  const lines = options.lines.filter((line) => chosen.includes(line.id))
  const typed = (line: ReversalOptionLine) => amounts[line.id] ?? formatMoney(asMoney(line.amount))
  const shared = (line: ReversalOptionLine) => recovering && line.is_asset
  const sharesOf = (line: ReversalOptionLine) =>
    line.assets.flatMap((asset) => {
      const choice = cards[asset.id] ?? NO_CHOICE
      const open = choice.kind === "RETURN" ? asset.can_return : asset.can_reduce
      return choice.kind && open ? [{ asset: asset.id, ...choice, kind: choice.kind }] : []
    })
  const badShare = (share: { kind: string; amount: string }) => {
    const amount = parseAmount(share.amount)
    return share.kind === "PRICE_REDUCTION" && (amount === null || isZero(amount))
  }
  const badAmount = (line: ReversalOptionLine) => {
    if (shared(line)) return false
    const amount = parseAmount(typed(line))
    return recovering && (amount === null || isZero(amount))
  }
  const partial =
    recovering && lines.some((line) => !line.is_asset && parseAmount(typed(line)) !== line.amount)
  // السند كله: كل أصل فيه أُعيد. غير ذلك طلب على ما حُدد من سطوره وبطاقاته.
  const allReturned = lines
    .filter(shared)
    .every((line) => line.assets.every((asset) => cards[asset.id]?.kind === "RETURN"))
  // سطر الأصل ينتقل إلى حساب أصل، ومعه بطاقاته. فلا يُعاد تصنيفه مع سطر مصروف في طلب واحد.
  const moving = kind === "RECLASSIFY"
  const mixed = moving && new Set(lines.map((line) => line.is_asset)).size > 1
  const targets =
    moving && lines.some((line) => line.is_asset) ? options.asset_accounts : options.target_accounts
  const aim = targets.find((row) => row.id === target?.id) ?? null
  const needsDebtor = kind === "NOT_RECOVERED" && !payroll && lines.some((line) => !line.payee)

  const missing =
    kind === ""
      ? "اختر نوع التصحيح."
      : chosen.length === 0
        ? payroll
          ? "اختر موظفاً واحداً على الأقل."
          : "اختر سطراً واحداً على الأقل."
        : lines.some(badAmount)
          ? "اكتب المبلغ المسترد لكل سطر اخترته."
          : lines.some((line) => shared(line) && sharesOf(line).length === 0)
            ? "حدد ما أُعيد أو خُفِّض ثمنه من بطاقات كل سطر أصل اخترته."
            : lines.some((line) => shared(line) && sharesOf(line).some(badShare))
              ? "اكتب المسترد من ثمن كل أصل بقي."
              : mixed
                ? "سطر الأصل الثابت يُعاد تصنيفه في طلب وحده، لا مع سطر مصروف."
                : moving && !aim
                  ? "اختر الحساب الصحيح."
                  : kind === "RECOVERED" && !cash
                    ? "اختر الحساب الذي يستلم المبلغ."
                    : needsDebtor && !debtor
                      ? "اختر من يُحمَّل الذمة."
                      : reason.trim().length < MIN_REASON
                        ? "اكتب سبب العكس."
                        : null

  const send = useVoucherMutation(
    () => {
      const body: ReversalWrite = {
        case: kind || "RECLASSIFY",
        scope: every && !partial && allReturned ? "WHOLE" : "LINES",
        reason: reason.trim(),
        lines: lines.map((line) =>
          shared(line)
            ? {
                line: line.id,
                assets: sharesOf(line).map((share) => ({
                  asset: share.asset,
                  kind: share.kind,
                  amount: share.kind === "RETURN" ? null : parseAmount(share.amount),
                })),
              }
            : { line: line.id, amount: recovering ? parseAmount(typed(line)) : null }
        ),
        employees: payroll ? chosen : [],
        target_account: moving ? (aim?.id ?? null) : null,
        recovered_to_account: kind === "RECOVERED" ? parseInteger(cash) : null,
        debtor: needsDebtor ? (debtor?.id ?? null) : null,
      }
      return reversalApi.request(voucher.id, body)
    },
    (row) => router.push(reversalHref(row.id))
  )
  const errors = fieldErrors(send.error)
  const toggle = (id: number) => {
    const next = new Set(picked)
    if (!next.delete(id)) next.add(id)
    setPicked(next)
  }
  const pickAll = () =>
    setPicked(every ? new Set() : new Set(units.filter((row) => row.free).map((row) => row.id)))
  const people = options.employees.filter((row) => matchesSearch(row.payee.name, search))
  const allBox = (
    <input
      type="checkbox"
      className="size-icon accent-primary"
      aria-label={payroll ? "كل الموظفين" : "كل السطور"}
      checked={every}
      disabled={kind === "" || !units.some((row) => row.free)}
      onChange={pickAll}
    />
  )

  return (
    <form noValidate className="flex flex-1 flex-col" onSubmit={(event) => event.preventDefault()}>
      <PageHeader
        title="طلب عكس"
        badge={<VoucherBadge status={voucher.status} label={voucher.status_label} />}
        description={
          <>
            <VoucherName voucher={voucher} /> · {voucher.description}
          </>
        }
      />
      <div className="flex flex-col items-start gap-5 xl:flex-row">
        <div className="flex w-full min-w-0 flex-1 flex-col gap-5">
          <Card title="نوع التصحيح">
            <CaseChoice cases={options.cases} value={kind} onChange={setKind} />
          </Card>
          <Card title={payroll ? "الموظفون" : "السطور"}>
            {kind === "" ? (
              <p className="pb-3 text-sm text-text-muted">اختر نوع التصحيح أولاً.</p>
            ) : null}
            {payroll ? (
              <div className="flex flex-col gap-4">
                {options.employees.length > SEARCHABLE ? (
                  <Field label="بحث">
                    {(props) => (
                      <Input
                        {...props}
                        type="search"
                        placeholder="اسم الموظف"
                        value={search}
                        onChange={(event) => setSearch(event.target.value)}
                      />
                    )}
                  </Field>
                ) : null}
                <div className="overflow-x-auto">
                  <table className="w-full border-collapse text-sm">
                    <caption className="sr-only">موظفو الكشف</caption>
                    <thead>
                      <tr className="bg-surface-alt text-text-muted">
                        <th scope="col" className={th}>
                          {allBox}
                        </th>
                        <th scope="col" className={th}>
                          الموظف
                        </th>
                        <th scope="col" className={thEnd}>
                          الاستحقاق
                        </th>
                        <th scope="col" className={thEnd}>
                          الصافي
                        </th>
                      </tr>
                    </thead>
                    <tbody>
                      {people.map((row) => (
                        <tr key={row.id} className="border-b border-border">
                          <td className={td}>
                            <input
                              type="checkbox"
                              className="size-icon accent-primary"
                              aria-label={`اختيار ${row.payee.name}`}
                              checked={chosen.includes(row.id)}
                              disabled={kind === "" || !row.can_recover}
                              onChange={() => toggle(row.id)}
                            />
                          </td>
                          <td className={td}>
                            {row.payee.name}
                            {row.can_recover ? null : (
                              <span className="block text-text-muted">
                                {row.pending_request !== null ? (
                                  <Link
                                    href={reversalHref(row.pending_request)}
                                    className="font-semibold text-primary-strong underline underline-offset-2"
                                  >
                                    عليه طلب لم ينتهِ
                                  </Link>
                                ) : (
                                  "عُكس مرتبه من قبل"
                                )}
                              </span>
                            )}
                          </td>
                          <td className={tdEnd}>
                            <Amount value={row.gross} />
                          </td>
                          <td className={tdEnd}>
                            <Amount value={row.net} />
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full border-collapse text-sm">
                  <caption className="sr-only">سطور السند</caption>
                  <thead>
                    <tr className="bg-surface-alt text-text-muted">
                      <th scope="col" className={th}>
                        {allBox}
                      </th>
                      <th scope="col" className={th}>
                        الحساب الذي يحمله الآن
                      </th>
                      <th scope="col" className={thEnd}>
                        المبلغ
                      </th>
                      {recovering ? (
                        <th scope="col" className={thEnd}>
                          {kind === "RECOVERED" ? "المسترد" : "ما يُحمَّل ذمة"}
                        </th>
                      ) : null}
                    </tr>
                  </thead>
                  <tbody>
                    {options.lines.map((line) => {
                      const on = chosen.includes(line.id)
                      return (
                        <React.Fragment key={line.id}>
                          <tr className={on && shared(line) ? undefined : "border-b border-border"}>
                            <td className={td}>
                              <input
                                type="checkbox"
                                className="size-icon accent-primary"
                                aria-label={`اختيار السطر ${line.line_no}: ${line.account.name}`}
                                checked={on}
                                disabled={kind === "" || !free(line)}
                                onChange={() => toggle(line.id)}
                              />
                            </td>
                            <td className={td}>
                              <Code>{line.account.code}</Code> {line.account.name}
                              {line.payee ? (
                                <span className="block text-text-muted">{line.payee.name}</span>
                              ) : null}
                              <span className="block text-text-muted">{lineState(line)}</span>
                            </td>
                            <td className={tdEnd}>
                              <Amount value={line.amount} />
                            </td>
                            {recovering ? (
                              <td className="w-1/4 px-3 py-2">
                                {on && !shared(line) ? (
                                  <AmountInput
                                    aria-label={`المبلغ، السطر ${line.line_no}`}
                                    aria-invalid={badAmount(line) || undefined}
                                    value={typed(line)}
                                    onChange={(text) =>
                                      setAmounts((old) => ({ ...old, [line.id]: text }))
                                    }
                                  />
                                ) : null}
                              </td>
                            ) : null}
                          </tr>
                          {on && shared(line) ? (
                            <tr className="border-b border-border">
                              <td />
                              <td colSpan={3} className={td}>
                                <AssetShares
                                  line={line}
                                  choices={cards}
                                  onChange={(asset, choice) =>
                                    setCards((old) => ({ ...old, [asset]: choice }))
                                  }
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
            )}
            {(errors.lines?.[0] ?? errors.employees?.[0]) ? (
              <div className="pt-3">
                <InlineMessage tone="danger">
                  {errors.lines?.[0] ?? errors.employees?.[0]}
                </InlineMessage>
              </div>
            ) : null}
            {partial ? (
              <p className="pt-3 text-sm text-text-muted">
                استرداد أقل من السطر يستنفد حق استرداده، ولا يُعكس معه استقطاع.
              </p>
            ) : null}
          </Card>
          <Card title="التفاصيل">
            <div className="grid gap-4 md:grid-cols-2">
              {moving ? (
                <Field label="الحساب الصحيح" error={errors.target_account?.[0]}>
                  {(props) => (
                    <Combobox
                      {...props}
                      value={aim}
                      onChange={setTarget}
                      options={targets}
                      placeholder="الرمز أو الاسم"
                    />
                  )}
                </Field>
              ) : null}
              {kind === "RECOVERED" ? (
                <Field label="الحساب الذي يستلم المبلغ" error={errors.recovered_to_account?.[0]}>
                  {(props) => (
                    <Select
                      {...props}
                      value={cash}
                      onChange={(event) => setCash(event.target.value)}
                    >
                      <option value="">اختر الحساب</option>
                      {options.cash_accounts.map((account) => (
                        <option key={account.id} value={account.id}>
                          {`\u2066${account.code}\u2069 ${account.name}`}
                        </option>
                      ))}
                    </Select>
                  )}
                </Field>
              ) : null}
              {needsDebtor ? (
                <Field
                  label="من يُحمَّل الذمة"
                  error={errors.debtor?.[0]}
                  hint="لسطر بلا مستفيد. غيره يُحمَّل مستفيده."
                >
                  {(props) => (
                    <PayeePicker {...props} value={debtor} onChange={setDebtor} kinds={[]} />
                  )}
                </Field>
              ) : null}
              <div className="md:col-span-2">
                <Field label="سبب العكس" error={errors.reason?.[0]}>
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
              </div>
            </div>
          </Card>
        </div>
        <div className="flex w-full shrink-0 flex-col gap-5 xl:w-side">
          <Card title="بعد تقديم الطلب">
            <ol className="flex flex-col divide-y divide-border text-sm">
              <li className="py-2">يوافق المدير المالي.</li>
              <li className="py-2">
                يوافق المراجع الداخلي
                {kind === "RECOVERED" ? "." : "، ويُرحَّل القيد العكسي فوراً."}
              </li>
              {kind === "RECOVERED" ? (
                <li className="py-2">
                  يؤكد أمين الخزينة استلام النقد، ويُرحَّل القيد بتاريخه ويُطبع الإيصال.
                </li>
              ) : null}
            </ol>
            <p className="pt-3 text-sm text-text-muted">
              لكل سطر إعادة تصنيف واحدة واسترداد واحد، وفي سطر الأصل الثابت استرداد واحد لكل بطاقة.
              والقيد العكسي لا يُعكس. مقدّم الطلب لا يوافق عليه.
            </p>
          </Card>
        </div>
      </div>
      <ActionBar
        status={
          send.error ? (
            <InlineMessage tone="danger">{errorMessage(send.error)}</InlineMessage>
          ) : (
            <p>السند لا يتغير قبل ترحيل القيد العكسي.</p>
          )
        }
      >
        <Link href={voucherHref(voucher.id)} className={buttonClass("secondary")}>
          إلغاء
        </Link>
        <ActionDialog
          trigger="تقديم الطلب"
          triggerVariant="primary"
          title="تقديم طلب العكس"
          description={
            <>
              {options.cases.find((row) => row.value === kind)?.label} من{" "}
              <VoucherName voucher={voucher} />. ينتقل الطلب إلى المدير المالي، وتسحبه إن شئت قبل
              ترحيله.
            </>
          }
          confirmLabel="أقدّم الطلب"
          mutation={send}
          disabledReason={missing}
        />
      </ActionBar>
    </form>
  )
}

/** نموذج طلب العكس (الشاشة 14، القالب أ)، من سند مرحَّل (`?id=` رقم السند). */
export function ReversalRequestScreen() {
  const id = useQueryId()
  const voucher = useVoucher(id)
  const options = useReversalOptions(id)
  if (id !== null && voucher.data && options.data?.can_request) {
    return <RequestForm key={id} voucher={voucher.data} options={options.data} />
  }
  return (
    <>
      <PageHeader title="طلب عكس" />
      <Card>
        {id === null ? (
          <EmptyState title="لا سند بهذا العنوان">افتح سنداً مرحَّلاً واختر «طلب عكس».</EmptyState>
        ) : options.data && voucher.data ? (
          <>
            <EmptyState title="لا يُطلب عكس هذا السند">
              {options.data.blocked_reason || "يطلب العكس مُعدّ هذا النوع من السندات بدوره."}
            </EmptyState>
            <div className="flex justify-center">
              <Link href={voucherHref(id)} className={buttonClass("secondary")}>
                رجوع إلى السند
              </Link>
            </div>
          </>
        ) : (
          <QueryState query={options.data ? voucher : options} />
        )}
      </Card>
    </>
  )
}
