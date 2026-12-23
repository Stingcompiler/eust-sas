"use client"

import * as React from "react"
import { Trash2Icon } from "lucide-react"

import { usePayees, type PayeeKind } from "@/api/finance"
import type { LineAccount, Preview, VoucherType } from "@/api/vouchers"
import { Amount } from "@/components/amount"
import { rowsOf } from "@/components/data-table"
import { AmountInput } from "@/components/typed-inputs"
import { Combobox, type Option } from "@/components/ui/combobox"
import { AddPayee } from "@/features/payees/add-payee"
import {
  holdsDeposit,
  holdsForeign,
  isTransfer,
  linksAdvance,
  paysOvertime,
  paysRent,
  type LineDraft,
} from "@/features/vouchers/draft"
import { AssetCardsEditor } from "@/features/registers/asset-cards"
import { newCard } from "@/features/registers/cards"
import { AdvanceSelect, LeaseSelect, OvertimeSelect } from "@/features/vouchers/links"
import { useDebounced } from "@/lib/use-debounced"
import { parseAmount } from "@/lib/format"
import { cn } from "@/lib/utils"

const SEARCH_DELAY_MS = 250

type CellProps = {
  "aria-label": string
  "aria-invalid"?: boolean
  "aria-describedby"?: string
}

/** منتقي المستفيد (DESIGN_SYSTEM 7.2): بحث في السجل، وإضافة سريعة لمن له حق الإضافة. */
export function PayeePicker({
  value,
  onChange,
  onUnresolved,
  kinds,
  only,
  ...aria
}: Partial<CellProps> & {
  id?: string
  value: Option | null
  onChange: (value: Option | null) => void
  onUnresolved?: (text: string) => void
  /** أنواع يحق للمستخدم تسجيلها. فارغة فلا إضافة. */
  kinds: PayeeKind[]
  /** أنواع تُعرض وحدها. بدونها كل المستفيدين. */
  only?: PayeeKind[]
}) {
  // null: لم يُفتح البحث بعد، فلا طلب لكل سطر في السند.
  const [search, setSearch] = React.useState<string | null>(null)
  const [adding, setAdding] = React.useState<string | null>(null)
  const settled = useDebounced(search ?? "", SEARCH_DELAY_MS)
  const query = usePayees(settled, search !== null)
  const options = rowsOf(query)
    .filter(
      (payee) =>
        payee.is_active && !payee.is_system && (only === undefined || only.includes(payee.kind))
    )
    .map((payee) => ({ id: payee.id, name: payee.name, note: payee.kind_label }))

  function choose(payee: { id: number; name: string }) {
    onChange({ id: payee.id, name: payee.name })
    onUnresolved?.("")
    setAdding(null)
  }

  return (
    <div onFocus={() => setSearch((old) => old ?? "")}>
      <Combobox
        {...aria}
        value={value}
        onChange={onChange}
        onUnresolved={onUnresolved}
        options={options}
        onSearch={setSearch}
        loading={query.isFetching || settled !== (search ?? "")}
        placeholder="اسم المستفيد"
        create={
          kinds.length > 0
            ? { label: (text) => `إضافة «${text}» إلى المستفيدين`, onCreate: setAdding }
            : undefined
        }
      />
      {adding !== null ? (
        <AddPayee
          kinds={kinds}
          name={adding}
          open
          onOpenChange={(open) => {
            if (!open) setAdding(null)
          }}
          onCreated={choose}
          onPickSimilar={choose}
        />
      ) : null}
    </div>
  )
}

function Cell({
  field,
  label,
  error,
  className,
  children,
}: {
  field: string
  label: string
  error?: string
  className?: string
  children: (props: CellProps) => React.ReactNode
}) {
  const id = React.useId()
  return (
    <td className={cn("px-1 py-2 align-top", className)} data-field={field}>
      {children({
        "aria-label": label,
        "aria-invalid": error ? true : undefined,
        "aria-describedby": error ? id : undefined,
      })}
      {error ? (
        <p id={id} className="pt-1 text-sm text-danger dark:text-danger-strong">
          {error}
        </p>
      ) : null}
    </td>
  )
}

/**
 * سطور السند (DESIGN_SYSTEM 7.4): تُملأ بلوحة المفاتيح وحدها، و Enter يضيف سطراً.
 * المجموع من معاينة الخادم.
 */
export function LineTable({
  type,
  voucher,
  lines,
  accounts,
  payeeKinds,
  total,
  currency = "",
  shares,
  nets,
  returned,
  stale,
  errorFor,
  onChange,
  onAdd,
  onRemove,
  focusKey,
}: {
  type: VoucherType
  /** رقم السند المحفوظ، أو null قبل أول حفظ. */
  voucher: number | null
  lines: LineDraft[]
  accounts: LineAccount[]
  payeeKinds: PayeeKind[]
  /** مجموع السطور كما حسبه الخادم. في القيد اليدوي حين يتوازن جانباه. */
  total: string | null
  /** عملة حساب النقد الأجنبي: السطور بها، وقيمتها بالجنيه بجانبها من الخادم. */
  currency?: string
  /** حسبة الخادم لكل سطر بمفتاحه: قيمته بالجنيه واستقطاعه وصافيه. */
  shares?: Record<string, Preview["lines"][number]>
  /** مجموعا الاستقطاع والصافي في سند الصرف. */
  nets?: { foreign: string | null; deductions: string; net: string } | null
  /** في تسوية العهدة: النقد المُعاد، يدخل مجموعها مع السطور. */
  returned?: string | null
  stale: boolean
  errorFor: (key: string) => string | undefined
  onChange: (key: string, patch: Partial<LineDraft>) => void
  onAdd: () => void
  onRemove: (key: string) => void
  /** سطر أُضيف للتو، يأخذ حقل حسابه التركيز. */
  focusKey: string | null
}) {
  const journal = type === "JOURNAL"
  const single = isTransfer(type)
  const holding = holdsForeign(type, currency)
  const bodyRef = React.useRef<HTMLTableSectionElement>(null)
  React.useEffect(() => {
    if (!focusKey) return
    bodyRef.current?.querySelector<HTMLInputElement>(`[data-row="${focusKey}"] input`)?.focus()
  }, [focusKey])

  const amountFields = journal
    ? (["debit", "credit"] as const)
    : currency
      ? (["foreign"] as const)
      : (["amount"] as const)
  const amountLabel = {
    amount: single ? "المبلغ" : "الإجمالي",
    foreign: `المبلغ بعملة ${currency}`,
    debit: "مدين",
    credit: "دائن",
  }
  const fieldName = (field: (typeof amountFields)[number]) =>
    field === "foreign" ? "fc_amount" : field
  // أعمدة تسبق المبلغ: يمتد عليها اسم صف المجموع.
  const leading = (holding ? 0 : 1) + (single ? 0 : 1)
  const payment = type === "PAYMENT"
  // في الصرف استقطاع وصافٍ بجانب المبلغ، فتأتي القيمة بالجنيه تحته ويبقى للمستفيد عرضه.
  const valued = currency !== "" && !payment
  const head = "px-3 py-2 font-semibold whitespace-nowrap"
  const columns =
    leading + amountFields.length + (valued ? 1 : 0) + (payment ? 2 : 0) + (single ? 0 : 1)
  const isAsset = (id: number | undefined) =>
    accounts.find((row) => row.id === id)?.kind === "FIXED_ASSET"
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-steps border-collapse text-sm md:min-w-0">
        <caption className="sr-only">سطور السند</caption>
        <thead>
          <tr className="bg-surface-alt text-text-muted">
            {holding ? null : (
              <th scope="col" className={cn(head, "text-start")}>
                {single ? "الحساب المستلم" : "الحساب"}
              </th>
            )}
            {single ? null : (
              <th scope="col" className={cn(head, "text-start")}>
                المستفيد
              </th>
            )}
            {amountFields.map((field) => (
              <th key={field} scope="col" className={cn(head, "text-end")}>
                {amountLabel[field]}
              </th>
            ))}
            {valued ? (
              <th scope="col" className={cn(head, "text-end")}>
                القيمة بالجنيه
              </th>
            ) : null}
            {payment ? (
              <>
                <th scope="col" className={cn(head, "text-end")}>
                  استقطاع
                </th>
                <th scope="col" className={cn(head, "text-end")}>
                  الصافي
                </th>
              </>
            ) : null}
            {single ? null : (
              <th scope="col" className={head}>
                <span className="sr-only">حذف</span>
              </th>
            )}
          </tr>
        </thead>
        <tbody
          ref={bodyRef}
          onKeyDown={(event) => {
            if (event.key !== "Enter" || single) return
            if (!(event.target instanceof HTMLInputElement)) return
            event.preventDefault()
            onAdd()
          }}
        >
          {lines.map((line, index) => {
            const at = `السطر ${index + 1}`
            const account = accounts.find((row) => row.id === line.account?.id)
            // رد المعاينة لمبلغ كُتب قبله لا يُعرض بجانب المبلغ الجديد.
            const answer = shares?.[line.key]
            const link = linksAdvance(type, line)
              ? "staff_advance"
              : paysOvertime(type, line)
                ? "overtime_order"
                : paysRent(type, line) || holdsDeposit(type, line)
                  ? "lease"
                  : null
            const carded = isAsset(line.account?.id) || line.cards.length > 0
            const monthError = errorFor(`${line.key}.rent_month`)
            const current = currency ? !stale : answer?.amount === parseAmount(line.amount)
            const share = answer && current ? answer : null
            return (
              <React.Fragment key={line.key}>
                <tr data-row={line.key} className={carded ? undefined : "border-b border-border"}>
                  {holding ? null : (
                    <Cell
                      field={`${line.key}.account`}
                      label={`${single ? "الحساب المستلم" : "الحساب"}، ${at}`}
                      error={errorFor(`${line.key}.account`)}
                      className={payment ? "w-1/3" : "w-2/5"}
                    >
                      {(props) => (
                        <Combobox
                          {...props}
                          value={line.account}
                          onChange={(value) =>
                            onChange(line.key, {
                              account: value,
                              accountText: "",
                              lease: null,
                              month: "",
                              cards: isAsset(value?.id)
                                ? line.cards.length > 0
                                  ? line.cards
                                  : [newCard()]
                                : [],
                            })
                          }
                          onUnresolved={(text) => onChange(line.key, { accountText: text })}
                          options={accounts}
                          placeholder="الرمز أو الاسم"
                        />
                      )}
                    </Cell>
                  )}
                  {single ? null : (
                    <Cell
                      field={`${line.key}.payee`}
                      label={`المستفيد، ${at}`}
                      error={
                        errorFor(`${line.key}.payee`) ??
                        (link ? errorFor(`${line.key}.${link}`) : undefined) ??
                        (link === "lease" ? monthError : undefined)
                      }
                    >
                      {(props) => (
                        <div className="flex flex-col gap-2">
                          <PayeePicker
                            {...props}
                            value={line.payee}
                            onChange={(value) =>
                              onChange(line.key, {
                                payee: value,
                                payeeText: "",
                                advance: null,
                                order: null,
                                lease: null,
                                month: "",
                              })
                            }
                            onUnresolved={(text) => onChange(line.key, { payeeText: text })}
                            kinds={payeeKinds}
                          />
                          {link === "staff_advance" ? (
                            <AdvanceSelect
                              {...props}
                              aria-label={`السلفة المسدَّدة، ${at}`}
                              line={line}
                              onChange={(patch) => onChange(line.key, patch)}
                            />
                          ) : link === "overtime_order" ? (
                            <OvertimeSelect
                              {...props}
                              voucher={voucher}
                              aria-label={`أمر العمل الإضافي، ${at}`}
                              line={line}
                              onChange={(patch) => onChange(line.key, patch)}
                            />
                          ) : link === "lease" ? (
                            <LeaseSelect
                              {...props}
                              voucher={voucher}
                              rent={paysRent(type, line)}
                              aria-label={`عقد الإيجار، ${at}`}
                              monthProps={{ ...props, "aria-label": `الشهر المدفوع عنه، ${at}` }}
                              line={line}
                              onChange={(patch) => onChange(line.key, patch)}
                            />
                          ) : null}
                        </div>
                      )}
                    </Cell>
                  )}
                  {amountFields.map((field) => (
                    <Cell
                      key={field}
                      field={`${line.key}.${fieldName(field)}`}
                      label={`${amountLabel[field]}، ${at}`}
                      error={errorFor(`${line.key}.${fieldName(field)}`)}
                      className={journal || payment ? "w-1/6" : "w-1/5"}
                    >
                      {(props) => (
                        <>
                          <AmountInput
                            {...props}
                            value={line[field]}
                            onChange={(text) => onChange(line.key, { [field]: text })}
                          />
                          {field === "foreign" && !valued && share ? (
                            <p className="px-3 pt-1 text-sm text-text-muted">
                              بالجنيه <Amount value={share.amount} />
                            </p>
                          ) : null}
                        </>
                      )}
                    </Cell>
                  ))}
                  {valued ? (
                    <td className="px-3 py-2 text-end">
                      <span className="flex h-control items-center justify-end">
                        {share ? <Amount value={share.amount} /> : null}
                      </span>
                    </td>
                  ) : null}
                  {payment ? (
                    <>
                      <td className="px-3 py-2 text-end">
                        <span className="flex h-control items-center justify-end">
                          {share ? <Amount value={share.deductions} tone="secondary" /> : null}
                        </span>
                      </td>
                      <td className="px-3 py-2 text-end font-semibold">
                        <span className="flex h-control items-center justify-end">
                          {share ? <Amount value={share.net} /> : null}
                        </span>
                      </td>
                    </>
                  ) : null}
                  {single ? null : (
                    <td className="w-control py-2 align-top">
                      <button
                        type="button"
                        aria-label={`حذف ${at}${account ? `: ${account.name}` : ""}`}
                        className="inline-flex size-control items-center justify-center rounded-md text-text-secondary hover:bg-surface-alt hover:text-text"
                        onClick={() => onRemove(line.key)}
                      >
                        <Trash2Icon aria-hidden="true" className="size-icon" strokeWidth={1.8} />
                      </button>
                    </td>
                  )}
                </tr>
                {carded ? (
                  <tr className="border-b border-border">
                    <td
                      colSpan={columns}
                      className="px-3 pb-3"
                      data-field={`${line.key}.assets`}
                      // Enter في بطاقة لا يضيف سطراً إلى السند.
                      onKeyDown={(event) => {
                        if (event.key === "Enter" && event.target instanceof HTMLInputElement) {
                          event.preventDefault()
                          event.stopPropagation()
                          onChange(line.key, { cards: [...line.cards, newCard()] })
                        }
                      }}
                    >
                      <AssetCardsEditor
                        cards={line.cards}
                        at={at}
                        error={errorFor(`${line.key}.assets`)}
                        onChange={(cards) => onChange(line.key, { cards })}
                      />
                    </td>
                  </tr>
                ) : null}
              </React.Fragment>
            )
          })}
        </tbody>
        {total !== null ? (
          <tfoot aria-busy={stale || undefined}>
            {returned ? (
              <tr className="border-b border-border">
                <th scope="row" colSpan={2} className="px-3 py-2 text-start font-regular">
                  نقد مُعاد إلى الخزينة أو البنك
                </th>
                <td className="px-3 py-2 text-end">
                  <Amount value={returned} />
                </td>
                <td />
              </tr>
            ) : null}
            <tr
              className={cn(
                "border-t-2 border-border-strong font-bold",
                stale && "text-text-muted"
              )}
            >
              <th scope="row" colSpan={leading} className="px-3 py-2 text-start font-bold">
                المجموع
              </th>
              {amountFields.map((field) => (
                <td key={field} className="px-3 py-2 text-end">
                  {field === "foreign" ? (
                    nets?.foreign ? (
                      <Amount value={nets.foreign} />
                    ) : null
                  ) : (
                    <Amount value={total} />
                  )}
                </td>
              ))}
              {valued ? (
                <td className="px-3 py-2 text-end">
                  <Amount value={total} />
                </td>
              ) : null}
              {payment ? (
                <>
                  <td className="px-3 py-2 text-end">
                    {nets ? <Amount value={nets.deductions} /> : null}
                  </td>
                  <td className="px-3 py-2 text-end">
                    {nets ? <Amount value={nets.net} /> : null}
                  </td>
                </>
              ) : null}
              {single ? null : <td />}
            </tr>
          </tfoot>
        ) : null}
      </table>
    </div>
  )
}
