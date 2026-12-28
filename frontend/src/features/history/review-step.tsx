"use client"

import * as React from "react"

import { errorMessage } from "@/api/client"
import {
  historyApi,
  useHistoryEntries,
  useHistoryMutation,
  useHistoryOptions,
  type EntryFilter,
  type HistoryColumn,
  type HistoryDetail,
  type HistoryEntry,
  type HistoryFlag,
  type HistoryStatus,
} from "@/api/history"
import { ActionDialog } from "@/components/action-dialog"
import { Amount, Code, DateText } from "@/components/amount"
import { DataTable, type Column } from "@/components/data-table"
import { useOfflineReason } from "@/components/shell/connection"
import { Button } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { Combobox } from "@/components/ui/combobox"
import { InlineMessage, StatusBadge, type Tone } from "@/components/ui/feedback"
import { Input, Select } from "@/components/ui/field"
import { EntryDialog } from "@/features/history/entry-dialog"
import { Count } from "@/features/history/shared"
import { td, tdEnd, th, thEnd } from "@/features/payroll/shared"
import { isZero } from "@/lib/format"
import { useDebounced } from "@/lib/use-debounced"

const STATUS_TONE: Record<HistoryStatus, Tone> = {
  NEEDS_REVIEW: "warning",
  READY: "success",
  SKIPPED: "neutral",
}

const FLAG_HINT: Record<HistoryFlag, string> = {
  MISSING_DESCRIPTION: "خلية البيان فارغة. تُقبل بلا بيان، أو يُكتب بيانها من مستندها.",
  DATE_SWAPPED: "اليوم والشهر كانا مقلوبين، فصُحِّحا على شهر الورقة.",
  DATE_INFERRED: "خلية التاريخ فارغة، فأُخذ تاريخ الصف الذي قبلها.",
  DATE_SUSPECT: "تاريخ لا يُقرأ، أو خارج شهر الورقة أو سنة الملف.",
  UNMAPPED_COLUMN: "عمودها بلا حساب. اربطه أدناه، وإلا ظهرت «غير مصنف».",
}

type SheetReport = HistoryDetail["sheets"][number]

const NOT_READ: Record<SheetReport["written_state"], string> = {
  READ: "",
  MISSING: "غير مكتوب",
  UNREADABLE: "لا يُقرأ",
  NOT_COMPARED: "أعد تحليل الملف",
}

/**
 * مجاميع أخرى كُتبت في الورقة، كلٌّ بمصدره: لا تحل محل الإجمالي المكتوب. تُعرض حين تخالف ما قُرئ،
 * أو حين لا إجمالي يُقارن به.
 */
function OtherTotals({ sheet }: { sheet: SheetReport }) {
  const rows = [
    {
      label: `مجموع خلايا الأعمدة في صف الإجمالي (الصف ${sheet.total_rows.at(-1) ?? ""})`,
      total: sheet.columns_total,
      difference: sheet.columns_difference,
    },
    {
      label: "مجموع خانات الإجمالي في صفوف الحركات",
      total: sheet.rows_total,
      difference: sheet.rows_difference,
    },
  ].flatMap(({ label, total, difference }) =>
    total !== null && difference !== null && (sheet.difference === null || !isZero(difference))
      ? [{ label, total, difference }]
      : []
  )
  if (rows.length === 0) return null
  return (
    <div className="flex flex-col gap-1 text-sm text-text-secondary">
      <p className="font-semibold">ورقة «{sheet.sheet}»: مجاميع أخرى مكتوبة فيها</p>
      <ul className="flex flex-col gap-1">
        {rows.map((row) => (
          <li key={row.label}>
            {row.label}: <Amount value={row.total} />، وفرق ما قُرئ عنها{" "}
            <Amount value={row.difference} tone={isZero(row.difference) ? undefined : "danger"} />
          </li>
        ))}
      </ul>
    </div>
  )
}

/** ما قُرئ من كل ورقة، وفرقه عن الإجمالي المكتوب فيها. كل رقم من الخادم (R64). */
export function SheetsCard({ batch }: { batch: HistoryDetail }) {
  const odd = batch.sheets.filter((sheet) => sheet.unread_count > 0 || sheet.formulas > 0)
  return (
    <Card title="تقرير التحليل">
      <div className="flex flex-col gap-4">
        <div tabIndex={0} role="region" aria-label="ما قُرئ من كل ورقة" className="overflow-x-auto">
          <table className="w-full border-collapse text-sm">
            <caption className="sr-only">ما قُرئ من كل ورقة</caption>
            <thead>
              <tr className="bg-surface-alt text-text-muted">
                <th scope="col" className={th}>
                  الورقة
                </th>
                <th scope="col" className={thEnd}>
                  الحركات
                </th>
                <th scope="col" className={thEnd}>
                  مجموع ما قُرئ
                </th>
                <th scope="col" className={thEnd}>
                  الإجمالي في الورقة
                </th>
                <th scope="col" className={thEnd}>
                  الفرق
                </th>
              </tr>
            </thead>
            <tbody>
              {batch.sheets.map((sheet) => (
                <tr key={sheet.sheet} className="border-b border-border">
                  <th scope="row" className={`${td} text-start font-semibold`}>
                    {sheet.sheet}
                  </th>
                  <td className={tdEnd}>
                    <Count value={sheet.entries} />
                  </td>
                  <td className={tdEnd}>
                    <Amount value={sheet.total} />
                  </td>
                  <td className={tdEnd}>
                    {sheet.written_total === null ? (
                      <span className="text-text-muted">{NOT_READ[sheet.written_state]}</span>
                    ) : (
                      <Amount value={sheet.written_total} />
                    )}
                    {sheet.written_cell ? (
                      <span className="block text-text-muted">
                        الخلية <Code>{sheet.written_cell}</Code>
                      </span>
                    ) : null}
                  </td>
                  <td className={tdEnd}>
                    {sheet.difference === null ? (
                      <span className="text-text-muted">لم يُقارن</span>
                    ) : isZero(sheet.difference) ? (
                      <StatusBadge tone="success">مطابق</StatusBadge>
                    ) : (
                      <Amount value={sheet.difference} tone="danger" className="font-semibold" />
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {batch.sheets.map((sheet) => (
          <OtherTotals key={sheet.sheet} sheet={sheet} />
        ))}
        {odd.map((sheet) => (
          <div key={sheet.sheet} className="flex flex-col gap-1 text-sm">
            {sheet.unread_count > 0 ? (
              <details>
                <summary className="cursor-pointer font-semibold text-primary-strong">
                  ورقة «{sheet.sheet}»: خلايا لم تُقرأ مبلغاً <Count value={sheet.unread_count} />
                </summary>
                <ul className="flex flex-wrap gap-4 pt-2 text-text-secondary">
                  {sheet.unread.map((cell) => (
                    <li key={cell.cell}>
                      <Code className="font-semibold">{cell.cell}</Code>: <bdi>{cell.text}</bdi>
                    </li>
                  ))}
                </ul>
              </details>
            ) : null}
            {sheet.formulas > 0 ? (
              <p className="text-text-secondary">
                ورقة «{sheet.sheet}»: خلايا فيها معادلات <Count value={sheet.formulas} />، قُرئت
                قيمتها المحفوظة في الملف.
              </p>
            ) : null}
          </div>
        ))}
      </div>
    </Card>
  )
}

function FlagRow({ batch, row }: { batch: HistoryDetail; row: HistoryDetail["flags"][number] }) {
  const accept = useHistoryMutation(() =>
    historyApi.resolve(batch.id, { status: "READY", flag: row.flag })
  )
  const skip = useHistoryMutation(() =>
    historyApi.resolve(batch.id, { status: "SKIPPED", flag: row.flag })
  )
  const editable = batch.actions.includes("REVIEW")
  return (
    <li className="flex flex-wrap items-center justify-between gap-3 py-3 text-sm">
      <div className="flex min-w-0 flex-1 flex-col gap-1">
        <span className="font-semibold">
          {row.label} · <Count value={row.entries} />
        </span>
        <span className="text-text-muted">{FLAG_HINT[row.flag]}</span>
        {row.blocked > 0 ? (
          <span className="text-danger dark:text-danger-strong">
            خارج سنة الملف <Count value={row.blocked} />: تُصحَّح أو تُستبعد، ولا تُقبل كما هي.
          </span>
        ) : null}
      </div>
      {editable ? (
        <div className="flex gap-2">
          {row.blocked < row.entries ? (
            <ActionDialog
              trigger="قبولها"
              triggerFor={row.label}
              title={`قبول: ${row.label}`}
              description="تصير الحركات التي تنتظر بهذه العلامة جاهزة للنشر كما هي، ولو كانت عليها علامة أخرى."
              confirmLabel="قبول الحركات"
              mutation={accept}
            />
          ) : null}
          <ActionDialog
            trigger="استبعادها"
            triggerFor={row.label}
            triggerVariant="quiet"
            title={`استبعاد: ${row.label}`}
            description="لا تُحسب الحركات المستبعدة في المقارنة. تستطيع إعادتها واحدة واحدة قبل النشر."
            confirmLabel="استبعاد الحركات"
            mutation={skip}
          />
        </div>
      ) : null}
    </li>
  )
}

function ColumnsCard({ batch }: { batch: HistoryDetail }) {
  const offline = useOfflineReason()
  const options = useHistoryOptions()
  const map = useHistoryMutation(
    ({ header, account }: { header: string; account: number | null }) =>
      historyApi.mapColumn(batch.id, header, account)
  )
  const editable = batch.actions.includes("REVIEW")
  const picker = (row: HistoryColumn) => {
    const [only] = row.accounts
    if (!editable) {
      return row.accounts.length > 0
        ? row.accounts.map((account) => (
            <span key={account.id} className="block">
              <Code>{account.code}</Code> {account.name}
            </span>
          ))
        : "غير مصنف"
    }
    return (
      <>
        <Combobox
          aria-label={`حساب العمود ${row.header}`}
          value={row.accounts.length === 1 && only ? only : null}
          options={options.data?.accounts ?? []}
          onChange={(account) => {
            if ((account?.id ?? null) !== (only?.id ?? null) || row.accounts.length > 1) {
              map.mutate({ header: row.header, account: account?.id ?? null })
            }
          }}
          disabled={offline !== null || map.isPending || !options.data}
          placeholder={row.accounts.length > 1 ? "أكثر من حساب" : "بلا حساب: غير مصنف"}
          empty="لا حساب مصروف أو أصل بهذا الاسم."
        />
        {row.accounts.length > 1 ? (
          <span className="block text-text-muted">
            راجعت بعض حركاته على حساب آخر. ربط العمود لا يغيّرها.
          </span>
        ) : null}
      </>
    )
  }
  return (
    <Card title="أعمدة البنود وحساباتها">
      <div className="flex flex-col gap-3">
        <p className="text-sm text-text-secondary">
          كل عنوان عمود يُربط بحساب، والحساب يحدد بند الموازنة. الربط يُحفظ للملفات التالية.
        </p>
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-sm">
            <caption className="sr-only">ربط الأعمدة بالحسابات</caption>
            <thead>
              <tr className="bg-surface-alt text-text-muted">
                <th scope="col" className={th}>
                  العمود في الملف
                </th>
                <th scope="col" className={thEnd}>
                  الحركات
                </th>
                <th scope="col" className={thEnd}>
                  المجموع
                </th>
                <th scope="col" className={`${th} w-1/2`}>
                  الحساب
                </th>
              </tr>
            </thead>
            <tbody>
              {batch.columns.map((row) => (
                <tr key={row.header} className="border-b border-border">
                  <th scope="row" className={`${td} text-start font-semibold`}>
                    {row.header}
                  </th>
                  <td className={tdEnd}>
                    <Count value={row.entries} />
                  </td>
                  <td className={tdEnd}>
                    <Amount value={row.total} />
                  </td>
                  <td className={td}>{picker(row)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {map.error ? <InlineMessage tone="danger">{errorMessage(map.error)}</InlineMessage> : null}
      </div>
    </Card>
  )
}

function EntriesCard({ batch }: { batch: HistoryDetail }) {
  const [filter, setFilter] = React.useState<Omit<EntryFilter, "search">>({
    status: batch.waiting > 0 ? "NEEDS_REVIEW" : "",
    flag: "",
    column: "",
  })
  const [search, setSearch] = React.useState("")
  const settled = useDebounced(search.trim(), 400)
  const [editing, setEditing] = React.useState<HistoryEntry | null>(null)
  const query = useHistoryEntries(batch.id, { ...filter, search: settled })
  const options = useHistoryOptions()
  const editable = batch.actions.includes("REVIEW")
  const columns: Column<HistoryEntry>[] = [
    {
      key: "date",
      header: "التاريخ",
      cell: (row) => (row.date ? <DateText value={row.date} /> : "—"),
    },
    {
      key: "description",
      header: "البيان",
      cell: (row) => (
        <span className="flex flex-col gap-1">
          <span>{row.description || <span className="text-text-muted">بلا بيان</span>}</span>
          <span className="text-text-muted">
            {row.account ? (
              <>
                <Code>{row.account.code}</Code> {row.account.name}
              </>
            ) : (
              `${row.column} · غير مصنف`
            )}
          </span>
        </span>
      ),
    },
    {
      key: "amount",
      header: "المبلغ",
      align: "end",
      cell: (row) => <Amount value={row.amount} />,
    },
    {
      key: "status",
      header: "الحالة",
      cell: (row) => (
        <span className="flex flex-col items-start gap-1">
          <StatusBadge tone={STATUS_TONE[row.status]}>{row.status_label}</StatusBadge>
          {row.flags.map((flag) => (
            <span key={flag.flag} className="text-text-muted">
              {flag.label}
            </span>
          ))}
        </span>
      ),
    },
    {
      key: "source",
      header: "موضعها",
      cell: (row) => (
        <span className="text-text-muted">
          {row.sheet} · <Code>{row.row}</Code>
        </span>
      ),
    },
  ]
  if (editable) {
    columns.push({
      key: "edit",
      header: "",
      align: "end",
      cell: (row) => (
        <Button
          variant="quiet"
          disabled={!options.data}
          aria-label={`مراجعة الصف ${row.row} من ${row.sheet}، ${row.column}`}
          onClick={() => setEditing(row)}
        >
          مراجعة
        </Button>
      ),
    })
  }
  return (
    <Card title="الحركات">
      <div className="flex flex-col gap-4">
        <div className="grid gap-3 md:grid-cols-4">
          <Select
            aria-label="الحالة"
            value={filter.status}
            onChange={(event) =>
              setFilter({ ...filter, status: event.target.value as EntryFilter["status"] })
            }
          >
            <option value="">كل الحالات</option>
            <option value="NEEDS_REVIEW">تحتاج مراجعة</option>
            <option value="READY">جاهزة</option>
            <option value="SKIPPED">مستبعدة</option>
          </Select>
          <Select
            aria-label="العلامة"
            value={filter.flag}
            onChange={(event) =>
              setFilter({ ...filter, flag: event.target.value as EntryFilter["flag"] })
            }
          >
            <option value="">كل العلامات</option>
            <option value="MISSING_DESCRIPTION">بلا بيان</option>
            <option value="DATE_SWAPPED">تاريخ مقلوب صُحِّح</option>
            <option value="DATE_INFERRED">تاريخ من صف سابق</option>
            <option value="DATE_SUSPECT">تاريخ مشكوك فيه</option>
            <option value="UNMAPPED_COLUMN">عمود بلا حساب</option>
          </Select>
          <Select
            aria-label="العمود"
            value={filter.column}
            onChange={(event) => setFilter({ ...filter, column: event.target.value })}
          >
            <option value="">كل الأعمدة</option>
            {batch.columns.map((row) => (
              <option key={row.header} value={row.header}>
                {row.header}
              </option>
            ))}
          </Select>
          <Input
            type="search"
            aria-label="بحث في البيان"
            placeholder="بحث في البيان"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
          />
        </div>
        <DataTable
          caption="الحركات التاريخية"
          columns={columns}
          query={query}
          rowKey={(row) => row.id}
          empty={{ title: "لا حركة بهذا الاختيار" }}
        />
      </div>
      {editing && options.data ? (
        <EntryDialog
          key={editing.id}
          entry={editing}
          options={options.data}
          onClose={() => setEditing(null)}
        />
      ) : null}
    </Card>
  )
}

/** المراجعة: ما ينتظر أولاً، ثم الأعمدة وحساباتها، ثم الحركات واحدة واحدة. */
export function ReviewStep({ batch }: { batch: HistoryDetail }) {
  return (
    <div className="flex flex-col gap-5">
      <SheetsCard batch={batch} />
      <Card title="ما يحتاج مراجعة">
        {batch.flags.length > 0 ? (
          <ul className="flex flex-col divide-y divide-border">
            {batch.flags.map((row) => (
              <FlagRow key={row.flag} batch={batch} row={row} />
            ))}
          </ul>
        ) : (
          <p className="text-sm text-text-secondary">رُوجعت الحركات كلها.</p>
        )}
      </Card>
      <ColumnsCard batch={batch} />
      <EntriesCard batch={batch} />
    </div>
  )
}
