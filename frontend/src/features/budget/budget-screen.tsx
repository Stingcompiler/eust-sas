"use client"

import * as React from "react"
import Link from "next/link"
import { PlusIcon, XIcon } from "lucide-react"

import type { AttachmentRef } from "@/api/access"
import {
  budgetApi,
  useBudget,
  useBudgetMutation,
  usePerformance,
  type Budget,
  type BudgetLine,
  type BudgetYear,
  type PerformanceItem,
} from "@/api/budget"
import { errorMessage, fieldErrors } from "@/api/client"
import { useAccounts } from "@/api/finance"
import { ActionDialog } from "@/components/action-dialog"
import { useStructureAnnual } from "@/api/payroll"
import { Amount, Code, DateTimeText } from "@/components/amount"
import { AttachmentInput, AttachmentLink } from "@/components/attachment"
import { ActionBar, PageHeader } from "@/components/page"
import { QueryState } from "@/components/query-state"
import { useCanOpen } from "@/components/shell/app-shell"
import { useOfflineReason } from "@/components/shell/connection"
import { SummaryTile, SummaryTiles } from "@/components/summary-tile"
import { AmountInput } from "@/components/typed-inputs"
import { Button, buttonClass } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { Combobox } from "@/components/ui/combobox"
import { DisabledReason, EmptyState, InlineMessage } from "@/components/ui/feedback"
import { Field, Input, Textarea } from "@/components/ui/field"
import {
  lineKey,
  lineText,
  newRevenueRow,
  NO_EDITS,
  readEdits,
  revenueRows,
  rowErrors,
  type BudgetEdits,
  type BudgetSnapshot,
  type LineField,
  type RevenueRow,
} from "@/features/budget/draft"
import {
  BudgetBadge,
  HistoricalHeader,
  HistoricalNote,
  ItemName,
  td,
  tdEnd,
  th,
  thEnd,
  useBudgetYear,
} from "@/features/budget/shared"
import { formatPercent, isZero, latinDigits } from "@/lib/format"
import { useUnsaved } from "@/lib/use-unsaved"
import { cn } from "@/lib/utils"

const FORM_ID = "budget-form"

/** أداء السنة السابقة لكل بند، يُعرض بجانب السقف أثناء الإدخال (القسم 12.1). */
type Previous = { year: number; items: Map<number, PerformanceItem> }

function usePrevious(year: number, years: BudgetYear[]): Previous | null {
  const row = years.find((item) => item.year === year - 1 && item.status === "APPROVED")
  const { data } = usePerformance(year - 1, {}, row !== undefined)
  return React.useMemo(() => {
    if (!row || !data) return null
    const items = data.chapters.flatMap((c) => c.sections.flatMap((s) => s.items))
    return { year: row.year, items: new Map(items.map((item) => [item.item.id, item])) }
  }, [row, data])
}

function Problem({ id, children }: { id: string; children?: string }) {
  if (!children) return null
  return (
    <p id={id} className="mt-1 text-sm text-danger dark:text-danger-strong">
      {children}
    </p>
  )
}

function LineRow({
  line,
  structure,
  budget,
  previous,
  edits,
  errors,
  onEdit,
}: {
  line: BudgetLine
  /** مجموع الهيكل الراتبي السنوي على البند (القسم 10.1). */
  structure?: string
  budget: Budget
  previous: Previous | null
  edits: BudgetEdits | null
  errors: Record<string, string>
  onEdit: (key: string, text: string) => void
}) {
  const { item } = line
  const before = previous?.items.get(item.id)
  const cell = (field: LineField, label: string) => {
    // الاحتياط لا يُصرف منه، والبند المعطَّل لا سقف له إلا ما بقي محفوظاً فيه.
    if (field === "pre_golive_actual" && item.is_reserve) {
      return <td className={`${tdEnd} text-text-muted`}>لا يُصرف منه</td>
    }
    if (!edits || (!item.is_active && isZero(line[field]))) {
      return (
        <td className={tdEnd}>
          <Amount value={line[field]} tone={isZero(line[field]) ? "secondary" : undefined} />
        </td>
      )
    }
    const key = lineKey(item.id, field)
    const problem = errors[key] ?? (field === "ceiling" ? errors[`item-${item.id}`] : undefined)
    return (
      <td className="px-3 py-1 text-end align-top">
        <div className="ms-auto w-amount">
          <AmountInput
            aria-label={`${label}، ${item.code} ${item.name}`}
            aria-invalid={problem ? true : undefined}
            aria-describedby={problem ? `problem-${key}` : undefined}
            value={lineText(edits, line, field)}
            onChange={(text) => onEdit(key, text)}
          />
        </div>
        <Problem id={`problem-${key}`}>{problem}</Problem>
      </td>
    )
  }
  return (
    <tr className="border-b border-border transition-colors duration-hover hover:bg-row-hover">
      <th scope="row" className={`${td} text-start font-regular`}>
        <ItemName item={item} strong />
        {item.is_active ? null : <span className="text-text-muted"> · معطَّل</span>}
        {structure ? (
          <span className="block text-text-muted">
            الهيكل الراتبي السنوي: <Amount value={structure} />
          </span>
        ) : null}
      </th>
      {previous ? (
        <>
          <td className={tdEnd}>{before ? <Amount value={before.approved} /> : "—"}</td>
          <td className={tdEnd}>
            {before && !item.is_reserve ? <Amount value={before.actual} /> : "—"}
          </td>
          <td className={tdEnd}>
            {before?.ratio ? <Code>{formatPercent(before.ratio)}</Code> : "—"}
          </td>
        </>
      ) : null}
      {budget.historical ? (
        <td className={tdEnd}>
          {item.is_reserve ? (
            "—"
          ) : (
            <Amount
              value={line.historical}
              tone={isZero(line.historical) ? "secondary" : undefined}
            />
          )}
        </td>
      ) : null}
      {cell("ceiling", "السقف")}
      {budget.pre_golive ? (
        <>
          {cell("pre_golive_actual", "المنصرف قبل البدء")}
          {cell(
            "pre_golive_transfer",
            item.is_reserve ? "الخارج من الاحتياط قبل البدء" : "الوارد من الاحتياط قبل البدء"
          )}
        </>
      ) : null}
    </tr>
  )
}

function ChapterCard({
  chapter,
  structure,
  budget,
  previous,
  edits,
  errors,
  onEdit,
}: {
  chapter: Budget["chapters"][number]
  structure: ReadonlyMap<number, string>
  budget: Budget
  previous: Previous | null
  edits: BudgetEdits | null
  errors: Record<string, string>
  onEdit: (key: string, text: string) => void
}) {
  const leading = 1 + (previous ? 3 : 0) + (budget.historical ? 1 : 0)
  return (
    <Card title={chapter.name}>
      <div className="overflow-x-auto">
        <table className="w-full border-collapse text-sm">
          <caption className="sr-only">{`سقوف ${chapter.name}`}</caption>
          <thead>
            <tr className="bg-surface-alt text-text-muted">
              <th scope="col" className={th}>
                البند
              </th>
              {previous ? (
                <>
                  <th scope="col" className={thEnd}>
                    سقف <Code>{previous.year}</Code>
                  </th>
                  <th scope="col" className={thEnd}>
                    فعلي <Code>{previous.year}</Code>
                  </th>
                  <th scope="col" className={thEnd}>
                    نسبة صرفه
                  </th>
                </>
              ) : null}
              {budget.historical ? (
                <th scope="col" className="px-3 py-2 text-end font-semibold">
                  <HistoricalHeader historical={budget.historical} />
                </th>
              ) : null}
              <th scope="col" className={thEnd}>
                السقف
              </th>
              {budget.pre_golive ? (
                <>
                  <th scope="col" className={thEnd}>
                    المنصرف قبل البدء
                  </th>
                  <th scope="col" className={thEnd}>
                    من الاحتياط قبل البدء
                  </th>
                </>
              ) : null}
            </tr>
          </thead>
          {chapter.sections.map((section) => (
            <tbody key={section.id}>
              <tr className="border-b border-border">
                <th scope="rowgroup" colSpan={leading} className={`${td} text-start font-bold`}>
                  {section.name}
                </th>
                <td className={`${tdEnd} font-semibold`}>
                  <Amount value={section.total} />
                </td>
                {budget.pre_golive ? <td colSpan={2} /> : null}
              </tr>
              {section.lines.map((line) => (
                <LineRow
                  key={line.item.id}
                  line={line}
                  structure={structure.get(line.item.id)}
                  budget={budget}
                  previous={previous}
                  edits={edits}
                  errors={errors}
                  onEdit={onEdit}
                />
              ))}
            </tbody>
          ))}
          <tfoot>
            <tr className="border-t-2 border-border-strong">
              <th scope="row" colSpan={leading} className={`${td} text-start font-bold`}>
                مجموع الفصل
              </th>
              <td className={`${tdEnd} font-bold`}>
                <Amount value={chapter.total} />
              </td>
              {budget.pre_golive ? <td colSpan={2} /> : null}
            </tr>
          </tfoot>
        </table>
      </div>
    </Card>
  )
}

function RevenueView({ budget }: { budget: Budget }) {
  if (budget.revenue.length === 0) {
    return <p className="text-sm text-text-muted">لم تُدخل تقديرات للإيرادات.</p>
  }
  return (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse text-sm">
        <caption className="sr-only">تقديرات الإيرادات</caption>
        <tbody>
          {budget.revenue.map((row) => (
            <tr key={row.account.id} className="border-b border-border">
              <th scope="row" className={`${td} text-start font-regular`}>
                <ItemName item={row.account} />
              </th>
              <td className={`${tdEnd} text-text-muted`}>
                {row.fc_amount !== null && row.fx_rate !== null ? (
                  <>
                    <Amount value={row.fc_amount} /> بسعر <Code>{row.fx_rate}</Code>
                  </>
                ) : null}
              </td>
              <td className={tdEnd}>
                <Amount value={row.amount} />
              </td>
            </tr>
          ))}
        </tbody>
        <tfoot>
          <tr className="border-t-2 border-border-strong">
            <th scope="row" colSpan={2} className={`${td} text-start font-bold`}>
              مجموع التقديرات
            </th>
            <td className={`${tdEnd} font-bold`}>
              <Amount value={budget.totals.revenue} />
            </td>
          </tr>
        </tfoot>
      </table>
    </div>
  )
}

function RevenueForm({
  rows,
  errors,
  onChange,
}: {
  rows: RevenueRow[]
  errors: Record<string, string>
  onChange: (rows: RevenueRow[]) => void
}) {
  const accounts = useAccounts()
  const options = (accounts.data?.accounts ?? []).filter(
    (account) => account.type === "REVENUE" && account.is_postable && account.is_active
  )
  const patch = (key: string, change: Partial<RevenueRow>) =>
    onChange(rows.map((row) => (row.key === key ? { ...row, ...change } : row)))
  return (
    <div className="flex flex-col items-start gap-3">
      <p className="text-sm text-text-muted">
        تُعرض مع الموازنة ولا رقابة عليها. ما يُقدَّر بعملة أجنبية يحسب الخادم مبلغه بالعملة الأساسية.
      </p>
      {rows.length > 0 ? (
        <div className="w-full overflow-x-auto">
          <table className="w-full border-collapse text-sm">
            <caption className="sr-only">تقديرات الإيرادات</caption>
            <thead>
              <tr className="bg-surface-alt text-text-muted">
                <th scope="col" className={th}>
                  الحساب
                </th>
                <th scope="col" className={thEnd}>
                  التقدير
                </th>
                <th scope="col" className={thEnd}>
                  أو بعملة وسعرها
                </th>
                <th scope="col" className={th}>
                  <span className="sr-only">حذف</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row, index) => {
                const at = `التقدير ${index + 1}`
                const problem = errors[row.key]
                const aria = {
                  "aria-invalid": problem ? true : undefined,
                  "aria-describedby": problem ? `problem-${row.key}` : undefined,
                }
                const foreign = Boolean(row.fcAmount || row.rate)
                return (
                  <tr key={row.key} className="border-b border-border">
                    <td className="w-full px-3 py-1 align-top">
                      <Combobox
                        {...aria}
                        aria-label={`الحساب، ${at}`}
                        value={row.account}
                        onChange={(account) => patch(row.key, { account, accountText: "" })}
                        onUnresolved={(accountText) => {
                          if (accountText) patch(row.key, { accountText })
                        }}
                        options={options}
                        placeholder="رمز حساب الإيراد أو اسمه"
                      />
                      <Problem id={`problem-${row.key}`}>{problem}</Problem>
                    </td>
                    <td className="px-3 py-1 align-top">
                      <div className="ms-auto w-amount">
                        <AmountInput
                          {...aria}
                          aria-label={`المبلغ، ${at}`}
                          placeholder={foreign ? "يحسبه الخادم" : undefined}
                          disabled={foreign}
                          value={foreign ? row.computed : row.amount}
                          onChange={(amount) => patch(row.key, { amount })}
                        />
                      </div>
                    </td>
                    <td className="px-3 py-1 align-top">
                      <div className="ms-auto flex w-amount flex-col gap-1">
                        <AmountInput
                          placeholder="المبلغ"
                          aria-label={`مبلغ العملة، ${at}`}
                          value={row.fcAmount}
                          onChange={(fcAmount) => patch(row.key, { fcAmount, computed: "" })}
                        />
                        <Input
                          placeholder="سعر الصرف"
                          aria-label={`سعر الصرف، ${at}`}
                          dir="ltr"
                          inputMode="decimal"
                          autoComplete="off"
                          value={row.rate}
                          onChange={(event) =>
                            patch(row.key, { rate: latinDigits(event.target.value), computed: "" })
                          }
                        />
                      </div>
                    </td>
                    <td className="py-1 align-top">
                      <button
                        type="button"
                        aria-label={`حذف ${at}`}
                        className="inline-flex size-control items-center justify-center rounded-md text-text-secondary hover:bg-surface-alt hover:text-text"
                        onClick={() => onChange(rows.filter((item) => item.key !== row.key))}
                      >
                        <XIcon aria-hidden="true" className="size-icon" strokeWidth={1.8} />
                      </button>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      ) : null}
      <Button variant="secondary" onClick={() => onChange([...rows, newRevenueRow()])}>
        <PlusIcon aria-hidden="true" className="size-icon" strokeWidth={1.8} />
        إضافة تقدير
      </Button>
    </div>
  )
}

function Decision({ budget }: { budget: Budget }) {
  const [note, setNote] = React.useState("")
  const confirm = useBudgetMutation(() => budgetApi.decide(budget.year, "confirm"))
  const giveBack = useBudgetMutation(() => budgetApi.decide(budget.year, "return", note.trim()))
  return (
    <>
      <ActionDialog
        trigger="إعادة إلى الوكيل"
        title={`إعادة موازنة ${budget.year}`}
        description="تعود مسودةً عند الوكيل بملاحظتك، ثم يرسلها من جديد."
        confirmLabel="إعادة الموازنة"
        mutation={giveBack}
        canSubmit={Boolean(note.trim())}
      >
        <Field label="الملاحظة" error={fieldErrors(giveBack.error).note?.[0]}>
          {(props) => (
            <Textarea {...props} required value={note} onChange={(e) => setNote(e.target.value)} />
          )}
        </Field>
      </ActionDialog>
      <ActionDialog
        trigger="اعتماد الموازنة"
        triggerVariant="primary"
        title={`اعتماد موازنة ${budget.year}`}
        description="لا يُعدَّل سقف بعد الاعتماد، وزيادة بند تكون بمناقلة من الاحتياط وحدها. ويتولد قيد تخصيص الاحتياط."
        confirmLabel="اعتماد الموازنة"
        mutation={confirm}
      >
        <dl className="flex flex-col gap-2 text-sm">
          <div className="flex justify-between gap-4">
            <dt className="text-text-muted">مجموع البنود</dt>
            <dd>
              <Amount value={budget.totals.expenses} />
            </dd>
          </div>
          <div className="flex justify-between gap-4">
            <dt className="text-text-muted">الاحتياط</dt>
            <dd>
              <Amount value={budget.totals.reserve} />
            </dd>
          </div>
          <div className="flex justify-between gap-4 border-t border-border pt-2 font-semibold">
            <dt>الإجمالي</dt>
            <dd>
              <Amount value={budget.totals.total} />
            </dd>
          </div>
        </dl>
      </ActionDialog>
    </>
  )
}

const DESCRIPTION: Record<Budget["status"], string> = {
  DRAFT: "الوكيل يُدخل سقف كل بند ويرفق وثيقة اللجنة، والعميد يعتمد.",
  PENDING_DEAN: "أُرسلت إلى العميد، ولا تُعدَّل حتى يبت فيها.",
  APPROVED: "السقوف ثابتة. زيادة بند تكون بمناقلة من الاحتياط.",
}

/** إدخال الموازنة وتأكيدها (الشاشة 8، القالب أ). المجاميع من آخر حفظ في الخادم (R64). */
function BudgetForm({
  budget,
  row,
  years,
  picker,
}: {
  budget: Budget
  row: BudgetYear
  years: BudgetYear[]
  picker: (locked?: boolean) => React.ReactNode
}) {
  const canOpen = useCanOpen()
  const offline = useOfflineReason()
  const [edits, setEdits] = React.useState<BudgetEdits>(NO_EDITS)
  const [saved, setSaved] = React.useState(false)
  const editable = budget.can_edit
  const previous = usePrevious(budget.year, editable ? years : [])
  const annual = useStructureAnnual(budget.year, editable)
  const structure = new Map(annual.data?.map((entry) => [entry.item.id, entry.amount]))
  const snapshot = React.useMemo(() => readEdits(budget, edits), [budget, edits])
  const dirty = editable && snapshot.dirty

  type Shot = { snapshot: BudgetSnapshot; edits: BudgetEdits }
  // ما كُتب أثناء الحفظ يبقى: لا يُفرَّغ إلا ما أُرسل.
  const settle = (shot: Shot) => setEdits((now) => (now === shot.edits ? NO_EDITS : now))
  const save = useBudgetMutation(
    (shot: Shot) => budgetApi.save(budget.year, shot.snapshot.body),
    (_, shot) => {
      settle(shot)
      setSaved(true)
    }
  )
  const submit = useBudgetMutation(async (shot: Shot) => {
    if (shot.snapshot.dirty) {
      await budgetApi.save(budget.year, shot.snapshot.body)
      settle(shot)
    }
    return budgetApi.submit(budget.year)
  })
  const busy = save.isPending || submit.isPending
  const failure = submit.error ?? save.error
  const errors = {
    ...rowErrors(fieldErrors(failure), (submit.error ? submit : save).variables?.snapshot),
    ...snapshot.errors,
  }
  const localError = Object.values(snapshot.errors)[0] ?? null

  useUnsaved(FORM_ID, dirty)

  function change(next: (old: BudgetEdits) => BudgetEdits) {
    if (failure) {
      save.reset()
      submit.reset()
    }
    setSaved(false)
    setEdits(next)
  }
  function saveNow() {
    if (!dirty || busy || offline || localError) return
    submit.reset()
    save.mutate({ snapshot, edits })
  }
  const saveShortcut = React.useEffectEvent((event: KeyboardEvent) => {
    if (!(event.ctrlKey || event.metaKey) || event.code !== "KeyS") return
    event.preventDefault()
    saveNow()
  })
  React.useEffect(() => {
    if (!editable) return
    const listener = (event: KeyboardEvent) => saveShortcut(event)
    window.addEventListener("keydown", listener)
    return () => window.removeEventListener("keydown", listener)
  }, [editable])

  const document = edits.document === undefined ? budget.document : edits.document
  const saveReason = offline ?? localError
  const submitReason =
    offline ?? localError ?? (dirty ? null : (budget.blockers[0]?.message ?? null))

  // السنة الأولى فيها ثلاثة حقول لكل بند، فتأخذ الجداول العرض كله وتعلوها كروت الجانب.
  const wide = budget.pre_golive
  const side = (
    <aside
      className={
        wide
          ? "shared-row w-full items-start gap-5"
          : "flex w-full flex-col gap-5 xl:w-side xl:shrink-0"
      }
    >
      <Card title="وثيقة لجنة الموازنة">
        {editable ? (
          <AttachmentInput
            label="الوثيقة"
            value={document}
            onChange={(file: AttachmentRef | null) => change((old) => ({ ...old, document: file }))}
          />
        ) : document ? (
          <AttachmentLink attachment={document} />
        ) : (
          <p className="text-sm text-text-muted">لم تُرفق.</p>
        )}
      </Card>
      {budget.status === "DRAFT" ? (
        <Card title="قبل الإرسال">
          {budget.blockers.length === 0 ? (
            <p className="text-sm">اكتمل ما يلزم الإرسال.</p>
          ) : (
            <ul className="flex flex-col gap-3 text-sm">
              {budget.blockers.map((blocker) => (
                <li key={blocker.code} className="flex gap-2">
                  <span aria-hidden="true" className="text-warning-strong">
                    ▲
                  </span>
                  <span>
                    {blocker.message}
                    {blocker.accounts.length > 0 && canOpen("/accounts/") ? (
                      <>
                        {" "}
                        <Link
                          href="/accounts/"
                          className="font-semibold text-primary-strong underline underline-offset-2"
                        >
                          شجرة الحسابات
                        </Link>
                      </>
                    ) : null}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </Card>
      ) : null}
      <Card title="الخطوات">
        <ol className="flex flex-col gap-2 text-sm">
          <li>أدخلها {budget.entered_by}</li>
          {budget.submitted_at ? (
            <li>
              أُرسلت إلى العميد <DateTimeText value={budget.submitted_at} />
            </li>
          ) : null}
          {budget.confirmed_at ? (
            <li>
              اعتمدها {budget.confirmed_by} <DateTimeText value={budget.confirmed_at} />
            </li>
          ) : null}
        </ol>
      </Card>
    </aside>
  )

  return (
    <div className="flex flex-1 flex-col">
      <PageHeader
        title="موازنة السنة"
        badge={
          <BudgetBadge row={{ ...row, status: budget.status, status_label: budget.status_label }} />
        }
        description={DESCRIPTION[budget.status]}
        actions={
          <>
            {picker(dirty)}
            {budget.status === "APPROVED" ? (
              <Link
                href={`/budget/report/?year=${budget.year}`}
                className={buttonClass("secondary")}
              >
                تقرير الأداء
              </Link>
            ) : null}
          </>
        }
      />
      <div className="flex flex-col gap-5">
        {budget.status === "DRAFT" && budget.note ? (
          <InlineMessage tone="warning">أعادها العميد: {budget.note}</InlineMessage>
        ) : null}

        <SummaryTiles label="مجاميع الموازنة">
          <SummaryTile
            label="مجموع البنود"
            value={<Amount value={budget.totals.expenses} />}
            hint="عدا الاحتياط"
          />
          <SummaryTile
            label="الإجمالي"
            value={<Amount value={budget.totals.total} />}
            hint={dirty ? "من آخر حفظ" : "البنود والاحتياط"}
          />
          <SummaryTile
            label="تقديرات الإيرادات"
            value={<Amount value={budget.totals.revenue} />}
            hint="للعرض، لا رقابة عليها"
          />
          <SummaryTile
            inverse
            label="الاحتياط"
            value={<Amount value={budget.totals.reserve} />}
            hint="يُنقل منه إلى البنود"
          />
        </SummaryTiles>

        <div className={cn("flex flex-col items-start gap-5", !wide && "xl:flex-row")}>
          {wide ? side : null}
          <div className="flex w-full min-w-0 flex-1 flex-col gap-5">
            {budget.historical ? <HistoricalNote historical={budget.historical} /> : null}
            {budget.chapters.map((chapter) => (
              <ChapterCard
                key={chapter.no}
                chapter={chapter}
                structure={structure}
                budget={budget}
                previous={previous}
                edits={editable ? edits : null}
                errors={errors}
                onEdit={(key, text) =>
                  change((old) => ({ ...old, lines: { ...old.lines, [key]: text } }))
                }
              />
            ))}
            <Card title="تقديرات الإيرادات">
              {editable ? (
                <RevenueForm
                  rows={edits.revenue ?? revenueRows(budget)}
                  errors={errors}
                  onChange={(revenue) => change((old) => ({ ...old, revenue }))}
                />
              ) : (
                <RevenueView budget={budget} />
              )}
            </Card>
          </div>
          {wide ? null : side}
        </div>
      </div>

      {editable || budget.can_decide ? (
        <ActionBar
          status={
            failure ? (
              <InlineMessage tone="danger">{errorMessage(failure)}</InlineMessage>
            ) : busy ? (
              "تُحفظ الموازنة…"
            ) : dirty ? (
              "في الموازنة تغيير لم يُحفظ. المجاميع من آخر حفظ."
            ) : saved ? (
              <InlineMessage tone="success">حُفظت الموازنة، والمجاميع محدَّثة.</InlineMessage>
            ) : null
          }
        >
          {editable ? (
            <>
              {dirty ? (
                <Button variant="quiet" disabled={busy} onClick={() => change(() => NO_EDITS)}>
                  تراجع عن التغيير
                </Button>
              ) : null}
              <DisabledReason reason={dirty ? saveReason : null}>
                <Button
                  variant="secondary"
                  loading={save.isPending}
                  disabled={!dirty || busy}
                  onClick={saveNow}
                >
                  حفظ
                </Button>
              </DisabledReason>
              <DisabledReason reason={submitReason}>
                <Button
                  loading={submit.isPending}
                  disabled={busy}
                  onClick={() => {
                    save.reset()
                    submit.mutate({ snapshot, edits })
                  }}
                >
                  إرسال إلى العميد
                </Button>
              </DisabledReason>
            </>
          ) : (
            <Decision budget={budget} />
          )}
        </ActionBar>
      ) : null}
    </div>
  )
}

function CreateBudget({ row }: { row: BudgetYear }) {
  const offline = useOfflineReason()
  const create = useBudgetMutation(() => budgetApi.create(row.year))
  return (
    <Card>
      <EmptyState title={`لا موازنة لسنة ${row.year} بعد`}>
        {row.can_create
          ? "تُنشأ مسودةً بكل بنود القالب، ثم تُدخل سقوفها."
          : "يُدخلها الوكيل ويعتمدها العميد. ولا يمر سند على بند قبل اعتمادها."}
      </EmptyState>
      {row.can_create ? (
        <div className="flex flex-col items-center gap-3">
          <DisabledReason reason={offline}>
            <Button loading={create.isPending} onClick={() => create.mutate(undefined)}>
              إنشاء موازنة <Code>{row.year}</Code>
            </Button>
          </DisabledReason>
          {create.error ? (
            <InlineMessage tone="danger">{errorMessage(create.error)}</InlineMessage>
          ) : null}
        </div>
      ) : null}
    </Card>
  )
}

export function BudgetScreen() {
  const canOpen = useCanOpen()
  const { query, years, row, picker } = useBudgetYear()
  const budget = useBudget(row?.year ?? 0, Boolean(row?.status))
  if (row?.status && budget.data) {
    return (
      <BudgetForm key={row.year} budget={budget.data} row={row} years={years} picker={picker} />
    )
  }
  return (
    <>
      <PageHeader
        title="موازنة السنة"
        badge={row ? <BudgetBadge row={row} /> : null}
        description="سقف كل بند للسنة، يُدخله الوكيل ويعتمده العميد."
        actions={picker()}
      />
      {!query.data || row?.status ? (
        <Card>
          <QueryState query={query.data ? budget : query} />
        </Card>
      ) : row ? (
        <CreateBudget key={row.year} row={row} />
      ) : (
        <Card>
          <EmptyState title="لا سنة مالية بعد">
            تُنشأ السنة حين يحدد المدير المالي تاريخ بدء التشغيل في{" "}
            {canOpen("/setup/") ? (
              <Link href="/setup/" className="font-semibold underline underline-offset-2">
                معالج الإعداد المالي
              </Link>
            ) : (
              "معالج الإعداد المالي"
            )}
            .
          </EmptyState>
        </Card>
      )}
    </>
  )
}
