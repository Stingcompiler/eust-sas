"use client"

import * as React from "react"
import { ChevronDownIcon, ChevronLeftIcon } from "lucide-react"

import { errorMessage, fieldErrors } from "@/api/client"
import {
  financeApi,
  useAccounts,
  useAccountSuggestion,
  useFinanceMutation,
  type Account,
  type AccountKind,
} from "@/api/finance"
import { ActionDialog } from "@/components/action-dialog"
import { Code } from "@/components/amount"
import { PageHeader } from "@/components/page"
import { QueryState } from "@/components/query-state"
import { useOfflineReason } from "@/components/shell/connection"
import { Button } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { DisabledReason, EmptyState, InlineMessage, StatusBadge } from "@/components/ui/feedback"
import { Checkbox, Field, Input, Select } from "@/components/ui/field"
import { Detail, ListWithPanel } from "@/features/access-shared"
import {
  BudgetLinkField,
  SpendFields,
  bodyOf,
  draftOf,
  newDraft,
} from "@/features/accounts/account-form"
import { matchesSearch } from "@/lib/arabic"
import { formatCount, parseInteger } from "@/lib/format"
import { cn } from "@/lib/utils"

const FIXED_ASSETS = "FIXED_ASSET"

function AddAccount({ accounts }: { accounts: Account[] }) {
  const [category, setCategory] = React.useState("")
  const [name, setName] = React.useState("")
  const [kind, setKind] = React.useState("")
  const [currency, setCurrency] = React.useState("")
  const [draft, setDraft] = React.useState(newDraft)
  const suggestion = useAccountSuggestion(parseInteger(category))
  const chosen = accounts.find((account) => String(account.id) === category)
  const kinds = suggestion.data?.kinds ?? []
  const effectiveKind = kinds.some((option) => option.value === kind) ? kind : kinds[0]?.value
  const fixedAsset = effectiveKind === FIXED_ASSETS
  const spends = chosen?.type === "EXPENSE" || fixedAsset
  const cash = effectiveKind === "BANK" || effectiveKind === "CASH"
  const create = useFinanceMutation(() =>
    financeApi.createAccount({
      category: chosen?.id ?? 0,
      name: name.trim(),
      kind: effectiveKind as AccountKind | undefined,
      currency: cash ? currency.trim().toUpperCase() : "",
      ...(spends
        ? bodyOf(draft)
        : {
            requires_payee: draft.requires_payee,
            requires_attachment: false,
            payment_class: "NONE" as const,
            budget_item: null,
            budget_exempt: false,
          }),
    })
  )
  const errors = fieldErrors(create.error)
  const change = (patch: Partial<typeof draft>) => setDraft((old) => ({ ...old, ...patch }))
  return (
    <ActionDialog
      trigger="حساب جديد"
      triggerVariant="primary"
      title="حساب جديد"
      description="يُضاف حساب ترحيل تحت الفئة المختارة ويقبل القيود فور حفظه. رمزه ونوعه وطبيعته من فئته ولا تتغير."
      confirmLabel="إضافة الحساب"
      mutation={create}
      canSubmit={Boolean(suggestion.data && name.trim() && (!spends || draft.link))}
      onDone={() => {
        setName("")
        setCurrency("")
        setDraft(newDraft)
      }}
    >
      <Field label="الفئة">
        {(props) => (
          <Select
            {...props}
            required
            value={category}
            onChange={(e) => setCategory(e.target.value)}
          >
            <option value="">اختر الفئة</option>
            {accounts
              .filter((account) => account.level === 3)
              .map((account) => (
                <option key={account.id} value={account.id}>
                  {`\u2066${account.code}\u2069 ${account.name}`}
                </option>
              ))}
          </Select>
        )}
      </Field>
      {suggestion.error ? (
        <InlineMessage tone="danger">{errorMessage(suggestion.error)}</InlineMessage>
      ) : null}
      {suggestion.data ? (
        <p className="text-sm">
          رمز الحساب: <Code className="font-bold">{suggestion.data.code}</Code>
        </p>
      ) : null}
      <Field label="اسم الحساب" error={errors.name?.[0]}>
        {(props) => (
          <Input {...props} required value={name} onChange={(e) => setName(e.target.value)} />
        )}
      </Field>
      {kinds.length > 1 ? (
        <Field label="النوع">
          {(props) => (
            <Select {...props} value={effectiveKind} onChange={(e) => setKind(e.target.value)}>
              {kinds.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </Select>
          )}
        </Field>
      ) : null}
      {cash ? (
        <Field
          label="العملة"
          error={errors.currency?.[0]}
          hint="اتركها فارغة للعملة الأساسية. رمز من ثلاثة حروف، ولا يتغير بعد أول قيد."
        >
          {(props) => (
            <Input
              {...props}
              dir="ltr"
              maxLength={3}
              value={currency}
              onChange={(e) => setCurrency(e.target.value)}
            />
          )}
        </Field>
      ) : null}
      {spends ? (
        <>
          <BudgetLinkField draft={draft} onChange={change} error={errors.budget_item?.[0]} />
          <SpendFields
            draft={draft}
            onChange={change}
            fixedAsset={fixedAsset}
            error={errors.payment_class?.[0]}
          />
        </>
      ) : chosen && !cash ? (
        <Checkbox
          label="يلزمه مستفيد مسجَّل في كل سطر"
          checked={draft.requires_payee}
          onChange={(e) => change({ requires_payee: e.target.checked })}
        />
      ) : null}
    </ActionDialog>
  )
}

function EditAccount({ account }: { account: Account }) {
  const offline = useOfflineReason()
  const [name, setName] = React.useState(account.name)
  const [draft, setDraft] = React.useState(() => draftOf(account))
  const save = useFinanceMutation(() =>
    financeApi.updateAccount(account.id, { name: name.trim(), ...bodyOf(draft) })
  )
  const errors = fieldErrors(save.error)
  const original = draftOf(account)
  const dirty = name !== account.name || JSON.stringify(draft) !== JSON.stringify(original)
  const change = (patch: Partial<typeof draft>) => {
    save.reset()
    setDraft((old) => ({ ...old, ...patch }))
  }
  return (
    <form
      className="flex flex-col gap-4"
      onSubmit={(event) => {
        event.preventDefault()
        save.mutate(undefined)
      }}
    >
      <Field
        label="الاسم"
        error={errors.name?.[0]}
        hint="يظهر الاسم الجديد في كل الشاشات والتقارير، ومنها ما سبق ترحيله."
      >
        {(props) => (
          <Input
            {...props}
            required
            value={name}
            onChange={(e) => {
              save.reset()
              setName(e.target.value)
            }}
          />
        )}
      </Field>
      {account.budget_linkable ? (
        <BudgetLinkField existing draft={draft} onChange={change} error={errors.budget_item?.[0]} />
      ) : null}
      {account.flags_locked ? null : (
        <SpendFields
          draft={draft}
          onChange={change}
          fixedAsset={account.kind === FIXED_ASSETS}
          payeeLocked={account.has_entries}
          error={errors.payment_class?.[0]}
        />
      )}
      {save.error ? <InlineMessage tone="danger">{errorMessage(save.error)}</InlineMessage> : null}
      {save.isSuccess && !dirty ? <InlineMessage tone="success">حُفظ التعديل.</InlineMessage> : null}
      <div className="flex justify-end">
        <DisabledReason reason={offline}>
          <Button type="submit" loading={save.isPending} disabled={!dirty}>
            حفظ التعديل
          </Button>
        </DisabledReason>
      </div>
    </form>
  )
}

function AccountPanel({ account, canManage }: { account: Account; canManage: boolean }) {
  const toggle = useFinanceMutation(() =>
    financeApi.accountAction(account.id, account.is_active ? "deactivate" : "activate")
  )
  const remove = useFinanceMutation(() => financeApi.deleteAccount(account.id))
  const label = `${account.code} ${account.name}`
  return (
    <Card title={account.name}>
      <dl className="mb-5 grid grid-cols-2 gap-4">
        <Detail label="الرمز">
          <Code>{account.code}</Code>
        </Detail>
        <Detail label="النوع">{account.type_label}</Detail>
        <Detail label="الطبيعة">{account.normal_balance_label}</Detail>
        <Detail label="العملة">
          {account.currency ? <Code>{account.currency}</Code> : "العملة الأساسية"}
        </Detail>
        {account.kind !== "GENERAL" ? <Detail label="الصنف">{account.kind_label}</Detail> : null}
        {account.payment_class !== "NONE" ? (
          <Detail label="فئة الصرف">{account.payment_class_label}</Detail>
        ) : null}
        <Detail label="القيود">{account.has_entries ? "عليه قيود" : "بلا قيود"}</Detail>
      </dl>
      {!account.is_postable ? (
        <InlineMessage tone="info">
          حساب تجميعي ثابت: لا يقبل القيود، ورصيده مجموع ما تحته.
        </InlineMessage>
      ) : !canManage ? null : (
        <div className="flex flex-col gap-5">
          {account.is_system ? (
            <InlineMessage tone="info">
              حساب نظام: يكتب عليه النظام وحده، ويتغير اسمه وربطه فقط.
            </InlineMessage>
          ) : null}
          <EditAccount key={account.id} account={account} />
          {account.is_system ? null : (
            <div className="flex flex-wrap gap-2 border-t border-border pt-4">
              <ActionDialog
                trigger={account.is_active ? "تعطيل الحساب" : "تفعيل الحساب"}
                title={`${account.is_active ? "تعطيل" : "تفعيل"} ${label}`}
                description={
                  account.is_active
                    ? "لا يقبل قيداً جديداً من لحظة التعطيل، ويبقى ما رُحِّل عليه. حساب له رصيد في سنة لم تُقفل نهائياً لا يُعطَّل."
                    : "يقبل القيود من لحظة التفعيل."
                }
                confirmLabel={account.is_active ? "تعطيل الحساب" : "تفعيل الحساب"}
                mutation={toggle}
              />
              {account.deletable ? (
                <ActionDialog
                  trigger="حذف"
                  triggerVariant="quiet"
                  title={`حذف ${label}`}
                  description="لا قيد على هذا الحساب، فيُحذف نهائياً ويعود رمزه متاحاً. لا يُستعاد بعد الحذف."
                  confirmLabel="حذف الحساب"
                  mutation={remove}
                />
              ) : null}
            </div>
          )}
        </div>
      )}
    </Card>
  )
}

function LinkCell({ account }: { account: Account }) {
  if (account.budget_item) {
    return (
      <>
        <Code className="font-semibold">{account.budget_item.code}</Code> {account.budget_item.name}
      </>
    )
  }
  if (account.budget_exempt) return <span className="text-text-muted">معفى</span>
  if (account.budget_linkable && account.is_active) {
    return <StatusBadge tone="danger">بلا بند</StatusBadge>
  }
  return null
}

const INDENTS = [1, 2, 3]

/** شجرة الحسابات (الشاشة 9، القالب و): جدول بإزاحة 24 لكل مستوى وسهم طيّ، لا مخطط شجري. */
export function AccountsScreen() {
  const query = useAccounts()
  const [search, setSearch] = React.useState("")
  const [hideInactive, setHideInactive] = React.useState(false)
  const [collapsed, setCollapsed] = React.useState<ReadonlySet<string>>(new Set())
  const [selected, setSelected] = React.useState<number | null>(null)
  const data = query.data
  const accounts = data?.accounts ?? []

  const searching = search.trim() !== ""
  const found = accounts.filter(
    (account) =>
      (!hideInactive || account.is_active) &&
      (!searching ||
        matchesSearch(`${account.code} ${account.name} ${account.budget_item?.code ?? ""}`, search))
  )
  // نتيجة البحث تظهر تحت آبائها، ولو كان الأب مطوياً أو لا يطابق.
  const visible = searching
    ? accounts.filter((account) => found.some((match) => match.code.startsWith(account.code)))
    : found.filter(
        (account) => ![...collapsed].some((c) => c !== account.code && account.code.startsWith(c))
      )

  const toggle = (code: string) =>
    setCollapsed((old) => {
      const next = new Set(old)
      if (!next.delete(code)) next.add(code)
      return next
    })
  const current = accounts.find((account) => account.id === selected) ?? null

  return (
    <>
      <PageHeader
        title="شجرة الحسابات"
        description="أربعة مستويات ثابتة. القيود على حسابات المستوى الرابع النشطة وحدها."
        actions={data?.can_manage ? <AddAccount accounts={accounts} /> : null}
      />
      {data && data.unlinked.length > 0 ? (
        <InlineMessage tone="warning" className="mb-4">
          {formatCount(data.unlinked.length)} من الحسابات النشطة بلا بند موازنة ولا إعفاء، ولا تُعتمد
          موازنة قبل ربطها: <Code>{data.unlinked.join(" ")}</Code>
        </InlineMessage>
      ) : null}
      <ListWithPanel
        list={
          <Card>
            <div className="mb-4 flex flex-wrap items-end gap-4">
              <div className="w-full max-w-login">
                <Field label="بحث بالرمز أو الاسم أو رمز البند">
                  {(props) => (
                    <Input
                      {...props}
                      type="search"
                      value={search}
                      onChange={(e) => setSearch(e.target.value)}
                    />
                  )}
                </Field>
              </div>
              <Checkbox
                className="h-control"
                label="إخفاء المعطّل"
                checked={hideInactive}
                onChange={(e) => setHideInactive(e.target.checked)}
              />
              <Button
                variant="quiet"
                disabled={searching}
                onClick={() =>
                  setCollapsed(
                    collapsed.size > 0
                      ? new Set()
                      : new Set(accounts.filter((a) => a.level === 3).map((a) => a.code))
                  )
                }
              >
                {collapsed.size > 0 ? "فتح الكل" : "طيّ الحسابات"}
              </Button>
            </div>
            {!data ? (
              <QueryState query={query} />
            ) : visible.length === 0 ? (
              <EmptyState title="لا حساب يطابق البحث">
                {accounts.length === 0
                  ? "الشجرة لم تُزرع بعد. تُزرع بأمر واحد عند تركيب النظام."
                  : "جرّب جزءاً من الاسم أو أول أرقام الرمز."}
              </EmptyState>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full border-collapse text-sm">
                  <caption className="sr-only">شجرة الحسابات</caption>
                  <thead>
                    <tr className="bg-surface-alt text-text-muted">
                      <th scope="col" className="px-3 py-2 text-start font-semibold">
                        الحساب
                      </th>
                      <th scope="col" className="px-3 py-2 text-start font-semibold">
                        بند الموازنة
                      </th>
                      <th scope="col" className="px-3 py-2 text-start font-semibold">
                        الحالة
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {visible.map((account) => {
                      const group = account.level < 4
                      const closed = !searching && collapsed.has(account.code)
                      const isSelected = account.id === selected
                      return (
                        <tr
                          key={account.id}
                          onClick={() => setSelected(account.id)}
                          className={cn(
                            "cursor-pointer border-b border-border transition-colors duration-hover hover:bg-row-hover",
                            isSelected && "bg-row-selected"
                          )}
                        >
                          <td className={cn("px-3 py-2", isSelected && "row-marker")}>
                            <div className="flex items-center">
                              {INDENTS.slice(0, account.level - 1).map((step) => (
                                <span key={step} aria-hidden="true" className="w-6 shrink-0" />
                              ))}
                              {group ? (
                                <button
                                  type="button"
                                  aria-expanded={!closed}
                                  aria-label={`${closed ? "فتح" : "طيّ"} ${account.name} ${account.code}`}
                                  disabled={searching}
                                  className="flex size-6 shrink-0 items-center justify-center rounded-sm text-text-muted hover:text-text focus-visible:outline-2 focus-visible:outline-primary"
                                  onClick={(event) => {
                                    event.stopPropagation()
                                    toggle(account.code)
                                  }}
                                >
                                  {closed ? (
                                    <ChevronLeftIcon
                                      aria-hidden="true"
                                      className="size-icon-inline"
                                    />
                                  ) : (
                                    <ChevronDownIcon
                                      aria-hidden="true"
                                      className="size-icon-inline"
                                    />
                                  )}
                                </button>
                              ) : (
                                <span aria-hidden="true" className="w-6 shrink-0" />
                              )}
                              <button
                                type="button"
                                aria-pressed={isSelected}
                                className={cn(
                                  "flex items-center gap-3 rounded-sm text-start focus-visible:outline-2 focus-visible:outline-primary",
                                  group && "font-bold",
                                  !account.is_active && "text-text-muted"
                                )}
                                onClick={() => setSelected(account.id)}
                              >
                                <Code>{account.code}</Code>
                                <span>{account.name}</span>
                              </button>
                            </div>
                          </td>
                          <td className="px-3 py-2">
                            <LinkCell account={account} />
                          </td>
                          <td className="px-3 py-2">
                            <div className="flex flex-wrap gap-1">
                              {account.is_active ? null : (
                                <StatusBadge tone="neutral">معطَّل</StatusBadge>
                              )}
                              {account.is_system ? (
                                <StatusBadge tone="outline">حساب نظام</StatusBadge>
                              ) : null}
                              {account.currency ? (
                                <StatusBadge tone="info">
                                  <Code>{account.currency}</Code>
                                </StatusBadge>
                              ) : null}
                            </div>
                          </td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </Card>
        }
        panel={
          current && data ? (
            <AccountPanel key={current.id} account={current} canManage={data.can_manage} />
          ) : null
        }
      />
    </>
  )
}
