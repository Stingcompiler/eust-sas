"use client"

import * as React from "react"
import Link from "next/link"

import {
  financeApi,
  useDeductionRules,
  useFinanceMutation,
  type DeductionRule,
  type RuleVersion,
} from "@/api/finance"
import { ActionDialog } from "@/components/action-dialog"
import { Amount, Code, DateText } from "@/components/amount"
import { DataTable, type Column } from "@/components/data-table"
import { PageHeader } from "@/components/page"
import { Card } from "@/components/ui/card"
import { InlineMessage, StatusBadge } from "@/components/ui/feedback"
import { Field, Input } from "@/components/ui/field"
import { Detail, ListWithPanel } from "@/features/access-shared"
import { ReviseRule } from "@/features/deductions/rule-form"
import { matchesSearch } from "@/lib/arabic"
import { formatDate } from "@/lib/format"

/** قيمة نسخة كما وصلت من الخادم: نسبة أو مبلغ أو عدد شرائح. */
function RuleValue({ version }: { version: RuleVersion }) {
  if (version.rate !== null) return <Code>{`${version.rate}%`}</Code>
  if (version.amount !== null) return <Amount value={version.amount} />
  if (version.brackets.length === 0)
    return <span className="whitespace-nowrap text-text-muted">لم تُدخل</span>
  return (
    <>
      شرائح: <Code>{version.brackets.length}</Code>
    </>
  )
}

function Brackets({ version }: { version: RuleVersion }) {
  if (version.brackets.length === 0) return null
  const head = "px-2 py-2 text-end font-semibold"
  return (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse text-sm">
        <caption className="sr-only">شرائح الضريبة</caption>
        <thead>
          <tr className="bg-surface-alt text-text-muted">
            {["فوق", "حتى", "النسبة", "مبلغ ثابت"].map((label) => (
              <th key={label} scope="col" className={head}>
                {label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {version.brackets.map((row) => (
            <tr key={row.from_amount} className="border-b border-border">
              <td className="px-2 py-2 text-end">
                <Amount value={row.from_amount} />
              </td>
              <td className="px-2 py-2 text-end">
                {row.to_amount ? <Amount value={row.to_amount} /> : "بلا حد"}
              </td>
              <td className="px-2 py-2 text-end">
                <Code>{`${row.rate}%`}</Code>
              </td>
              <td className="px-2 py-2 text-end">
                <Amount value={row.fixed_amount} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function Since({ version }: { version: RuleVersion }) {
  return version.effective_from ? <DateText value={version.effective_from} /> : <>البداية</>
}

function StateBadge({ active }: { active: boolean }) {
  return active ? (
    <StatusBadge tone="success">مفعَّلة</StatusBadge>
  ) : (
    <StatusBadge tone="neutral">معطَّلة</StatusBadge>
  )
}

function NextVersion({
  version,
  canManage,
  onDone,
}: {
  version: RuleVersion
  canManage: boolean
  onDone: (text: string) => void
}) {
  const withdraw = useFinanceMutation(() => financeApi.withdrawRuleVersion(version.id))
  return (
    <section aria-label="نسخة قادمة" className="flex flex-col gap-3 border-t border-border pt-4">
      <h3 className="text-sm font-semibold text-text-secondary">
        تسري من <Since version={version} />
      </h3>
      <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
        <span className="font-semibold">
          <RuleValue version={version} />
        </span>
        <StateBadge active={version.is_active} />
      </div>
      <Brackets version={version} />
      {canManage ? (
        <div>
          <ActionDialog
            trigger="سحب النسخة"
            title="سحب النسخة القادمة"
            description="تُحذف هذه النسخة قبل أن تسري، وتبقى القاعدة على نسختها الحالية."
            confirmLabel="سحب النسخة"
            mutation={withdraw}
            onDone={() => onDone("سُحبت النسخة القادمة.")}
          />
        </div>
      ) : null}
    </section>
  )
}

function RulePanel({ rule, canManage }: { rule: DeductionRule; canManage: boolean }) {
  const [outcome, setOutcome] = React.useState<string | null>(null)
  const { current, next } = rule
  return (
    <Card title={rule.name}>
      <div className="flex flex-col gap-5">
        {outcome ? <InlineMessage tone="success">{outcome}</InlineMessage> : null}
        <dl className="grid grid-cols-2 gap-4">
          <Detail label="القيمة اليوم">
            <span className="font-semibold">
              <RuleValue version={current} />
            </span>
          </Detail>
          <Detail label="الحالة">
            <StateBadge active={rule.is_active} />
          </Detail>
          <Detail label="تنطبق على">{rule.applies_to_label}</Detail>
          <Detail label="تُحسب عن">{rule.per_label}</Detail>
          {rule.base_label ? <Detail label="الوعاء">{rule.base_label}</Detail> : null}
          <Detail label="يتحملها">{rule.borne_by_label}</Detail>
          <Detail label="حساب الالتزام">
            <Code>{rule.liability_account.code}</Code> {rule.liability_account.name}
          </Detail>
          {rule.expense_account ? (
            <Detail label="حساب المصروف">
              <Code>{rule.expense_account.code}</Code> {rule.expense_account.name}
            </Detail>
          ) : null}
        </dl>
        <Brackets version={current} />
        {rule.follows_policy ? (
          <InlineMessage tone="info">
            تُفعَّل وتُوقف من{" "}
            <Link href="/financial-policy/" className="font-bold underline underline-offset-2">
              السياسة المالية
            </Link>
            . قيمتها تُعدَّل هنا.
          </InlineMessage>
        ) : null}
        {next ? <NextVersion version={next} canManage={canManage} onDone={setOutcome} /> : null}
        {canManage ? (
          <div className="flex justify-end">
            <ReviseRule rule={rule} onDone={() => setOutcome("حُفظت النسخة الجديدة.")} />
          </div>
        ) : null}
        <section aria-label="نسخ القاعدة" className="border-t border-border pt-4">
          <h3 className="pb-1 text-sm font-semibold text-text-secondary">نسخ القاعدة</h3>
          <ul className="flex flex-col divide-y divide-border text-sm">
            {rule.versions.map((version) => (
              <li key={version.id} className="flex flex-col gap-1 py-2">
                <span className="flex flex-wrap items-baseline justify-between gap-2">
                  <span className="font-semibold">
                    <RuleValue version={version} />
                    {version.is_active || rule.follows_policy ? null : " · معطَّلة"}
                  </span>
                  <span className="text-text-secondary">
                    من <Since version={version} />
                    {version.effective_to ? (
                      <>
                        {" "}
                        إلى <DateText value={version.effective_to} />
                      </>
                    ) : null}
                  </span>
                </span>
                <span className="text-text-muted">
                  {version.created_by ?? "القيمة المقررة عند التركيب"}
                </span>
              </li>
            ))}
          </ul>
        </section>
      </div>
    </Card>
  )
}

/** قواعد الاستقطاع وشرائح الضريبة (الشاشة 10، القالب و). */
export function DeductionsScreen() {
  const query = useDeductionRules()
  const [search, setSearch] = React.useState("")
  const [selected, setSelected] = React.useState<string | null>(null)
  const rules = query.data?.rules ?? []
  const found = rules.filter((rule) =>
    matchesSearch(`${rule.code} ${rule.name} ${rule.applies_to_label}`, search)
  )
  const current = rules.find((rule) => rule.code === selected) ?? null
  const columns: Column<DeductionRule>[] = [
    {
      key: "name",
      header: "القاعدة",
      cell: (rule) => (
        <button
          type="button"
          aria-pressed={rule.code === selected}
          className="rounded-sm text-start font-semibold focus-visible:outline-2 focus-visible:outline-primary"
          onClick={() => setSelected(rule.code)}
        >
          {rule.name}
        </button>
      ),
    },
    { key: "applies", header: "تنطبق على", cell: (rule) => rule.applies_to_label },
    {
      key: "value",
      header: "القيمة",
      align: "end",
      cell: (rule) => <RuleValue version={rule.current} />,
    },
    { key: "borne", header: "يتحملها", cell: (rule) => rule.borne_by_label },
    {
      key: "state",
      header: "الحالة",
      cell: (rule) => (
        <div className="flex flex-wrap gap-1">
          <StateBadge active={rule.is_active} />
          {rule.next?.effective_from ? (
            <StatusBadge tone="info">
              تتغير في {`\u2066${formatDate(rule.next.effective_from)}\u2069`}
            </StatusBadge>
          ) : null}
        </div>
      ),
    },
  ]
  return (
    <>
      <PageHeader
        title="قواعد الاستقطاع"
        description="يحسب النظام منها الدمغة والتأمين والضريبة في كل سند، بالنسخة السارية يوم صرفه."
      />
      <ListWithPanel
        list={
          <Card>
            <div className="mb-4 w-full max-w-login">
              <Field label="بحث بالاسم أو ما تنطبق عليه">
                {(props) => (
                  <Input
                    {...props}
                    type="search"
                    value={search}
                    onChange={(event) => setSearch(event.target.value)}
                  />
                )}
              </Field>
            </div>
            <DataTable
              caption="قواعد الاستقطاع"
              columns={columns}
              query={{
                isPending: query.isPending,
                error: query.error,
                refetch: query.refetch,
                hasNextPage: false,
                isFetchingNextPage: false,
                fetchNextPage: () => undefined,
              }}
              rows={found}
              rowKey={(rule) => rule.code}
              selected={selected}
              onSelect={(rule) => setSelected(rule.code)}
              empty={
                rules.length === 0
                  ? { title: "القواعد لم تُزرع بعد", hint: "تُزرع بأمر واحد عند تركيب النظام." }
                  : { title: "لا قاعدة تطابق البحث", hint: "جرّب جزءاً من الاسم." }
              }
            />
          </Card>
        }
        panel={
          current && query.data ? (
            <RulePanel key={current.code} rule={current} canManage={query.data.can_manage} />
          ) : null
        }
      />
    </>
  )
}
