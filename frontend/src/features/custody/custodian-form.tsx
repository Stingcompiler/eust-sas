"use client"

import * as React from "react"
import { XIcon } from "lucide-react"

import { fieldErrors } from "@/api/client"
import {
  custodyApi,
  useCustodyMutation,
  type Custodian,
  type Custodians,
  type CustodyItem,
} from "@/api/custody"
import { ActionDialog } from "@/components/action-dialog"
import { Amount, Code } from "@/components/amount"
import { AmountInput } from "@/components/typed-inputs"
import { Combobox, type Option } from "@/components/ui/combobox"
import { Field, Select } from "@/components/ui/field"
import { PayeePicker } from "@/features/vouchers/line-table"
import { asMoney, formatMoney, parseAmount, parseInteger } from "@/lib/format"

type Limits = { account: string; perTxn: string; items: CustodyItem[]; ceiling: string }

/** بنود العهدة: يُبحث عن البند فيُضاف، وكل مضاف بزر إزالته. */
function ItemsField({
  all,
  chosen,
  onChange,
  error,
}: {
  all: CustodyItem[]
  chosen: CustodyItem[]
  onChange: (items: CustodyItem[]) => void
  error?: string
}) {
  const free = all.filter((item) => !chosen.some((row) => row.id === item.id))
  return (
    <div className="flex flex-col gap-2">
      <Field label="إضافة بند مسموح" error={error} hint="العهدة تُصرف على حسابات هذه البنود وحدها.">
        {(props) => (
          <Combobox
            {...props}
            // كل إضافة تبدأ حقلاً فارغاً.
            key={chosen.length}
            value={null}
            options={free}
            placeholder="رمز البند أو اسمه"
            onChange={(item) => {
              if (item) onChange([...chosen, item])
            }}
          />
        )}
      </Field>
      {chosen.length > 0 ? (
        <ul aria-label="البنود المسموحة" className="flex flex-col divide-y divide-border text-sm">
          {chosen.map((item) => (
            <li key={item.id} className="flex items-center justify-between gap-3 py-1">
              <span>
                <Code>{item.code}</Code> {item.name}
              </span>
              <button
                type="button"
                aria-label={`إزالة البند ${item.name}`}
                className="inline-flex size-control shrink-0 items-center justify-center rounded-md text-text-secondary hover:bg-surface-alt hover:text-text"
                onClick={() => onChange(chosen.filter((row) => row.id !== item.id))}
              >
                <XIcon aria-hidden="true" className="size-icon" strokeWidth={1.8} />
              </button>
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  )
}

function LimitFields({
  draft,
  accounts,
  items,
  errors,
  onChange,
}: {
  draft: Limits
  accounts: Custodians["free_accounts"]
  items: CustodyItem[]
  errors: Record<string, string[]>
  onChange: (patch: Partial<Limits>) => void
}) {
  return (
    <>
      <Field
        label="حساب العهدة"
        error={errors.account?.[0]}
        hint={
          accounts.length === 0
            ? "لا حساب عهدة بلا أمين. يُضاف حساب تحت الفئة 112 من شجرة الحسابات."
            : undefined
        }
      >
        {(props) => (
          <Select
            {...props}
            value={draft.account}
            onChange={(event) => onChange({ account: event.target.value })}
          >
            <option value="">اختر الحساب</option>
            {accounts.map((account) => (
              <option key={account.id} value={account.id}>
                {`\u2066${account.code}\u2069 ${account.name}`}
              </option>
            ))}
          </Select>
        )}
      </Field>
      <Field
        label="سقف العملية الواحدة"
        error={errors.per_txn_limit?.[0]}
        hint="أكبر مبلغ لسطر واحد في التسوية."
      >
        {(props) => (
          <AmountInput
            {...props}
            value={draft.perTxn}
            onChange={(perTxn) => onChange({ perTxn })}
          />
        )}
      </Field>
      <ItemsField
        all={items}
        chosen={draft.items}
        onChange={(chosen) => onChange({ items: chosen })}
        error={errors.allowed_items?.[0]}
      />
    </>
  )
}

const complete = (draft: Limits) =>
  draft.account !== "" && parseAmount(draft.perTxn) !== null && draft.items.length > 0

const bodyOf = (draft: Limits) => ({
  account: parseInteger(draft.account) ?? 0,
  per_txn_limit: parseAmount(draft.perTxn) ?? "",
  allowed_items: draft.items.map((item) => item.id),
})

const EMPTY: Limits = { account: "", perTxn: "", items: [], ceiling: "" }

/** تسجيل أمين عهدة بحدوده. سقفه لا يُكتب هنا: يأتي من سند صرف عهدته (القسم 11). */
export function NewCustodian({
  data,
  onCreated,
}: {
  data: Custodians
  onCreated: (custodian: Custodian) => void
}) {
  const [draft, setDraft] = React.useState(EMPTY)
  const [payee, setPayee] = React.useState<Option | null>(null)
  const create = useCustodyMutation(
    () => custodyApi.create({ ...bodyOf(draft), payee: payee?.id ?? 0 }),
    onCreated
  )
  const errors = fieldErrors(create.error)
  return (
    <ActionDialog
      trigger="أمين عهدة جديد"
      triggerVariant="primary"
      title="أمين عهدة جديد"
      description="تُسجَّل حدوده هنا. العهدة نفسها وسقفها بسند صرف عهدة يمر بالمحطات السبع."
      confirmLabel="تسجيل الأمين"
      mutation={create}
      canSubmit={payee !== null && complete(draft)}
      onDone={() => {
        setDraft(EMPTY)
        setPayee(null)
      }}
    >
      <Field label="الأمين" error={errors.payee?.[0]} hint="من سجل المستفيدين: موظف أو متعاون.">
        {(props) => (
          <PayeePicker
            {...props}
            value={payee}
            onChange={setPayee}
            kinds={[]}
            only={["STAFF", "PART_TIME"]}
          />
        )}
      </Field>
      <LimitFields
        draft={draft}
        accounts={data.free_accounts}
        items={data.items}
        errors={errors}
        onChange={(patch) => setDraft((old) => ({ ...old, ...patch }))}
      />
    </ActionDialog>
  )
}

const draftOf = (row: Custodian): Limits => ({
  account: String(row.account.id),
  perTxn: formatMoney(asMoney(row.per_txn_limit)),
  items: row.allowed_items,
  ceiling: "",
})

export function EditLimits({ row, data }: { row: Custodian; data: Custodians }) {
  const [draft, setDraft] = React.useState(() => draftOf(row))
  const ceiling = parseAmount(draft.ceiling)
  const update = useCustodyMutation(() =>
    custodyApi.update(row.id, {
      ...bodyOf(draft),
      is_active: row.is_active,
      ...(ceiling ? { ceiling } : {}),
    })
  )
  const errors = fieldErrors(update.error)
  const accounts = data.free_accounts.some((account) => account.id === row.account.id)
    ? data.free_accounts
    : [row.account, ...data.free_accounts]
  return (
    <ActionDialog
      trigger="تعديل الحدود"
      title={`حدود عهدة ${row.name}`}
      description="تسري على ما يُعدّ بعدها. تسوية أُرسلت بالحدود السابقة تكمل مسارها."
      confirmLabel="حفظ الحدود"
      mutation={update}
      canSubmit={complete(draft) && (!draft.ceiling.trim() || ceiling !== null)}
    >
      <LimitFields
        draft={draft}
        accounts={accounts}
        items={data.items}
        errors={errors}
        onChange={(patch) => setDraft((old) => ({ ...old, ...patch }))}
      />
      {row.can_set_ceiling ? (
        <Field
          label="سقف العهدة القائمة (اختياري)"
          error={errors.ceiling?.[0]}
          hint="لعهدة من الأرصدة الافتتاحية: يُكتب سقفها مرة واحدة، ولا يقل عن رصيدها."
        >
          {(props) => (
            <AmountInput
              {...props}
              value={draft.ceiling}
              onChange={(text) => setDraft((old) => ({ ...old, ceiling: text }))}
            />
          )}
        </Field>
      ) : null}
    </ActionDialog>
  )
}

/** إنهاء العهدة أو إعادتها. الإنهاء يلزمه رصيد صفر، ويلغي سقفها. */
export function ToggleCustodian({ row }: { row: Custodian }) {
  const toggle = useCustodyMutation(() =>
    custodyApi.update(row.id, { ...bodyOf(draftOf(row)), is_active: !row.is_active })
  )
  return row.is_active ? (
    <ActionDialog
      trigger="إنهاء العهدة"
      triggerVariant="quiet"
      title={`إنهاء عهدة ${row.name}`}
      description={
        <>
          رصيدها الآن <Amount value={row.balance} />. لا تُنهى إلا برصيد صفر وبلا سندات تنتظر، وينتهي
          سقفها معها. يبقى كشفها وجردها.
        </>
      }
      confirmLabel="إنهاء العهدة"
      mutation={toggle}
    />
  ) : (
    <ActionDialog
      trigger="إعادة العهدة"
      triggerVariant="quiet"
      title={`إعادة عهدة ${row.name}`}
      description="تعود بحدودها وبلا سقف. سقفها الجديد بسند صرف عهدة."
      confirmLabel="إعادة العهدة"
      mutation={toggle}
    />
  )
}
