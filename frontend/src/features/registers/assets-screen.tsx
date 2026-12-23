"use client"

import * as React from "react"
import Link from "next/link"

import type { AttachmentRef } from "@/api/access"
import { fieldErrors } from "@/api/client"
import {
  registersApi,
  useAsset,
  useAssetMatch,
  useAssets,
  useRegistersMutation,
  type Asset,
  type AssetRow,
  type AssetStatus,
} from "@/api/registers"
import { ActionDialog } from "@/components/action-dialog"
import { Amount, Code, DateText } from "@/components/amount"
import { AttachmentInput, AttachmentLink } from "@/components/attachment"
import { DataTable, TwoLine, type Column } from "@/components/data-table"
import { PageHeader } from "@/components/page"
import { QueryState } from "@/components/query-state"
import { useCurrentUser } from "@/components/shell/app-shell"
import { DateInput } from "@/components/typed-inputs"
import { Card } from "@/components/ui/card"
import { StatusBadge, type Tone } from "@/components/ui/feedback"
import { Field, Input, Select, Textarea } from "@/components/ui/field"
import { Detail, ListWithPanel } from "@/features/access-shared"
import { AssetMatchCard } from "@/features/registers/asset-match"
import { ReportLink } from "@/features/reports/shared"
import { VoucherName, voucherHref } from "@/features/vouchers/shared"
import { formatDate, optionalDate } from "@/lib/format"
import { useDebounced } from "@/lib/use-debounced"
import { useQueryId } from "@/lib/use-query-id"

const SEARCH_DELAY_MS = 250

const STATUS: Record<AssetStatus, { tone: Tone; label: string }> = {
  PENDING: { tone: "info", label: "بانتظار ترحيل الشراء" },
  IN_USE: { tone: "success", label: "في الاستخدام" },
  DAMAGED: { tone: "warning", label: "تالف" },
  DISPOSED: { tone: "neutral", label: "مستبعد" },
  RETURNED: { tone: "neutral", label: "أُعيد للمورّد" },
}
const STATUSES = Object.keys(STATUS) as AssetStatus[]
const EMPTY_FILTERS = { q: "", account: "", status: "" }

function AssetBadge({ asset }: { asset: Pick<AssetRow, "status" | "status_label"> }) {
  return <StatusBadge tone={STATUS[asset.status].tone}>{asset.status_label}</StatusBadge>
}

const columns: Column<AssetRow>[] = [
  {
    key: "description",
    header: "الأصل",
    cell: (row) => (
      <TwoLine
        title={row.description}
        sub={row.serial_no ? <Code>{row.serial_no}</Code> : undefined}
      />
    ),
  },
  {
    key: "account",
    header: "الحساب",
    cell: (row) => (
      <>
        <Code>{row.account.code}</Code> {row.account.name}
      </>
    ),
  },
  {
    key: "place",
    header: "الموقع والمسؤول",
    cell: (row) => (
      <span>
        {row.location}
        {row.keeper ? <span className="block text-text-muted">{row.keeper}</span> : null}
      </span>
    ),
  },
  {
    key: "acquired",
    header: "الاقتناء",
    cell: (row) => (row.acquired_on ? <DateText value={row.acquired_on} /> : null),
  },
  { key: "cost", header: "التكلفة", align: "end", cell: (row) => <Amount value={row.cost} /> },
  { key: "status", header: "الحالة", cell: (row) => <AssetBadge asset={row} /> },
]

function UpdateAsset({ asset }: { asset: Asset }) {
  const me = useCurrentUser()
  const empty = {
    location: asset.location,
    keeper: asset.keeper,
    status: asset.status,
    on: formatDate(me.today),
    note: "",
  }
  const [draft, setDraft] = React.useState(empty)
  const on = optionalDate(draft.on)
  const save = useRegistersMutation(() =>
    registersApi.updateAsset(asset.id, {
      location: draft.location.trim(),
      keeper: draft.keeper.trim(),
      status: draft.status,
      changed_on: on ?? null,
      note: draft.note.trim(),
    })
  )
  const errors = fieldErrors(save.error)
  const change = (patch: Partial<typeof draft>) => {
    save.reset()
    setDraft((old) => ({ ...old, ...patch }))
  }
  const same =
    draft.location.trim() === asset.location &&
    draft.keeper.trim() === asset.keeper &&
    draft.status === asset.status
  return (
    <ActionDialog
      trigger="نقل أو تغيير الحالة"
      title="نقل الأصل أو تغيير حالته"
      description="يُحفظ ما كان وما صار بتاريخه. لا أثر له في الحسابات."
      confirmLabel="حفظ التغيير"
      mutation={save}
      canSubmit={!same && on !== undefined}
      onOpenChange={(open) => {
        if (open) setDraft(empty)
      }}
    >
      <Field label="الموقع" error={errors.location?.[0]}>
        {(props) => (
          <Input
            {...props}
            value={draft.location}
            onChange={(event) => change({ location: event.target.value })}
          />
        )}
      </Field>
      <Field label="المسؤول" error={errors.keeper?.[0]}>
        {(props) => (
          <Input
            {...props}
            value={draft.keeper}
            onChange={(event) => change({ keeper: event.target.value })}
          />
        )}
      </Field>
      <div className="grid grid-cols-2 gap-4">
        <Field label="الحالة" error={errors.status?.[0]}>
          {(props) => (
            <Select
              {...props}
              value={draft.status}
              onChange={(event) => change({ status: event.target.value as AssetStatus })}
            >
              <option value="IN_USE">{STATUS.IN_USE.label}</option>
              <option value="DAMAGED">{STATUS.DAMAGED.label}</option>
            </Select>
          )}
        </Field>
        <Field label="تاريخ التغيير" error={errors.changed_on?.[0]}>
          {(props) => (
            <DateInput {...props} value={draft.on} onChange={(value) => change({ on: value })} />
          )}
        </Field>
      </div>
      <Field label="ملاحظة (اختيارية)" error={errors.note?.[0]}>
        {(props) => (
          <Input
            {...props}
            value={draft.note}
            onChange={(event) => change({ note: event.target.value })}
          />
        )}
      </Field>
    </ActionDialog>
  )
}

function DisposeAsset({ asset }: { asset: Asset }) {
  const me = useCurrentUser()
  const [decision, setDecision] = React.useState<AttachmentRef | null>(null)
  const [date, setDate] = React.useState(formatDate(me.today))
  const [note, setNote] = React.useState("")
  const on = optionalDate(date)
  const dispose = useRegistersMutation(() =>
    registersApi.disposeAsset(asset.id, {
      attachment: decision?.id ?? null,
      disposed_on: on ?? null,
      note: note.trim(),
    })
  )
  const errors = fieldErrors(dispose.error)
  return (
    <ActionDialog
      trigger="استبعاد"
      title="استبعاد الأصل"
      description={`يصير «${asset.description}» مستبعداً ولا يعود إلى الاستخدام. رصيد حسابه لا يتغير.`}
      confirmLabel="أستبعد الأصل"
      mutation={dispose}
      canSubmit={decision !== null && on !== undefined}
    >
      <AttachmentInput
        label="قرار الاستبعاد"
        value={decision}
        onChange={setDecision}
        error={errors.attachment?.[0]}
      />
      <Field label="تاريخ الاستبعاد" error={errors.disposed_on?.[0]}>
        {(props) => <DateInput {...props} value={date} onChange={setDate} />}
      </Field>
      <Field label="ملاحظة (اختيارية)" error={errors.note?.[0]}>
        {(props) => (
          <Textarea {...props} value={note} onChange={(event) => setNote(event.target.value)} />
        )}
      </Field>
    </ActionDialog>
  )
}

/** ما تغيّر في الأصل: يُذكر ما اختلف وحده. */
function Changes({ asset }: { asset: Asset }) {
  return (
    <ul className="flex flex-col divide-y divide-border text-sm">
      {asset.changes.map((row) => {
        const moved = [
          ["الموقع", row.from_location, row.to_location],
          ["المسؤول", row.from_keeper, row.to_keeper],
          ["الحالة", row.from_status_label, row.to_status_label],
        ].filter(([, from, to]) => from !== to)
        return (
          <li key={row.id} className="flex flex-col py-2">
            {moved.map(([label, from, to]) => (
              <span key={label}>
                <span className="font-semibold">{label}:</span>{" "}
                {from ? `من ${from} إلى ${to || "غير محدد"}` : to}
              </span>
            ))}
            {row.note ? <span>{row.note}</span> : null}
            <span className="text-text-muted">
              <DateText value={row.changed_on} /> · {row.recorded_by}
            </span>
          </li>
        )
      })}
    </ul>
  )
}

function AssetPanel({ id }: { id: number }) {
  const query = useAsset(id)
  const asset = query.data
  if (!asset) {
    return (
      <Card title="الأصل">
        <QueryState query={query} />
      </Card>
    )
  }
  return (
    <Card title={asset.description} actions={<AssetBadge asset={asset} />}>
      <div className="flex flex-col gap-5">
        <dl className="grid grid-cols-2 gap-4">
          <Detail label="الحساب" wide>
            <Code>{asset.account.code}</Code> {asset.account.name}
          </Detail>
          <Detail label="التكلفة">
            <Amount value={asset.cost} className="font-semibold" />
          </Detail>
          {asset.acquired_on ? (
            <Detail label="تاريخ الاقتناء">
              <DateText value={asset.acquired_on} />
            </Detail>
          ) : null}
          {asset.serial_no ? (
            <Detail label="الرقم التسلسلي" wide>
              <Code>{asset.serial_no}</Code>
            </Detail>
          ) : null}
          <Detail label="الموقع">{asset.location || "غير محدد"}</Detail>
          <Detail label="المسؤول">{asset.keeper || "غير محدد"}</Detail>
          <Detail label="السند" wide>
            <Link
              href={voucherHref(asset.voucher.id)}
              className="font-semibold text-primary-strong underline-offset-2 hover:underline"
            >
              <VoucherName voucher={asset.voucher} />
            </Link>
            ، السطر <Code>{asset.voucher_line_no}</Code>
          </Detail>
          {asset.disposal_decision ? (
            <Detail label="قرار الاستبعاد" wide>
              <AttachmentLink attachment={asset.disposal_decision} />
            </Detail>
          ) : null}
        </dl>
        {asset.recoveries.length > 0 ? (
          <section className="flex flex-col gap-2">
            <h3 className="text-sm font-semibold text-text-secondary">ما استُرد</h3>
            <ul className="flex flex-col divide-y divide-border text-sm">
              {asset.recoveries.map((row) => (
                <li key={row.id} className="flex justify-between gap-4 py-2">
                  <span>{row.kind_label}</span>
                  <Amount value={row.amount} />
                </li>
              ))}
            </ul>
          </section>
        ) : null}
        {asset.changes.length > 0 ? (
          <section className="flex flex-col gap-2">
            <h3 className="text-sm font-semibold text-text-secondary">سجل التغيير</h3>
            <Changes asset={asset} />
          </section>
        ) : null}
        {asset.actions.length > 0 ? (
          <div className="flex flex-wrap justify-end gap-2">
            {asset.actions.includes("DISPOSE") ? <DisposeAsset asset={asset} /> : null}
            {asset.actions.includes("UPDATE") ? <UpdateAsset asset={asset} /> : null}
          </div>
        ) : null}
      </div>
    </Card>
  )
}

/** سجل الأصول الثابتة ومطابقته بأرصدة حساباته (الشاشة 16، القالب ب). بلا إهلاك (D32). */
export function AssetsScreen() {
  const linked = useQueryId()
  const [picked, setPicked] = React.useState<number | null>(null)
  const selected = picked ?? linked
  const [filters, setFilters] = React.useState(EMPTY_FILTERS)
  const q = useDebounced(filters.q, SEARCH_DELAY_MS)
  const assets = useAssets({ ...filters, q })
  const match = useAssetMatch()
  const filtered = Boolean(q.trim() || filters.account || filters.status)
  const change = (patch: Partial<typeof filters>) => setFilters((old) => ({ ...old, ...patch }))
  return (
    <>
      <PageHeader
        title="الأصول الثابتة"
        description="بطاقة لكل أصل بتكلفته. تُنشأ مع سند شرائه، وتدخل السجل بعد ترحيله."
        actions={<ReportLink report="assets" />}
      />
      <div className="flex flex-col gap-5">
        <AssetMatchCard query={match} />
        <ListWithPanel
          list={
            <Card>
              <div className="mb-4 flex flex-wrap gap-4">
                <Field label="بحث">
                  {(props) => (
                    <Input
                      {...props}
                      type="search"
                      placeholder="الوصف أو الرقم أو الموقع"
                      value={filters.q}
                      onChange={(event) => change({ q: event.target.value })}
                    />
                  )}
                </Field>
                <Field label="الحساب">
                  {(props) => (
                    <Select
                      {...props}
                      value={filters.account}
                      onChange={(event) => change({ account: event.target.value })}
                    >
                      <option value="">كل الحسابات</option>
                      {match.data?.accounts.map((row) => (
                        <option key={row.account.id} value={row.account.id}>
                          {`\u2066${row.account.code}\u2069 ${row.account.name}`}
                        </option>
                      ))}
                    </Select>
                  )}
                </Field>
                <Field label="الحالة">
                  {(props) => (
                    <Select
                      {...props}
                      value={filters.status}
                      onChange={(event) => change({ status: event.target.value })}
                    >
                      <option value="">كل المرحَّل</option>
                      {STATUSES.map((value) => (
                        <option key={value} value={value}>
                          {STATUS[value].label}
                        </option>
                      ))}
                    </Select>
                  )}
                </Field>
              </div>
              <DataTable
                caption="الأصول الثابتة"
                columns={columns}
                query={assets}
                rowKey={(row) => row.id}
                selected={selected}
                onSelect={(row) => setPicked(row.id)}
                empty={
                  filtered
                    ? { title: "لا أصل بهذا البحث", hint: "غيّر البحث أو الحساب أو الحالة." }
                    : {
                        title: "لا أصول بعد",
                        hint: "تُكتب البطاقات في سند الشراء، وتظهر هنا بعد ترحيله.",
                      }
                }
              />
            </Card>
          }
          panel={selected !== null ? <AssetPanel key={selected} id={selected} /> : null}
        />
      </div>
    </>
  )
}
