"use client"

import * as React from "react"
import Link from "next/link"

import {
  bankingApi,
  useBankingMutation,
  useReconciliation,
  type Reconciliation,
  type ReconciliationLine,
} from "@/api/banking"
import { errorMessage, fieldErrors } from "@/api/client"
import { ActionDialog } from "@/components/action-dialog"
import { Amount, Code, DateText } from "@/components/amount"
import { AttachmentInput, AttachmentLink } from "@/components/attachment"
import { ActionBar, PageHeader } from "@/components/page"
import { Paper, Signatures } from "@/components/paper"
import { QueryState } from "@/components/query-state"
import { useOfflineReason } from "@/components/shell/connection"
import { AmountInput } from "@/components/typed-inputs"
import { Button, buttonClass } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { DisabledReason, EmptyState, InlineMessage, StatusBadge } from "@/components/ui/feedback"
import { Checkbox, Field } from "@/components/ui/field"
import { Detail } from "@/features/access-shared"
import {
  editDifferences,
  editOf,
  editOnto,
  readBalance,
  type Edit,
} from "@/features/banking/reconciliation-edit"
import { monthOf, newChargeHref } from "@/features/banking/shared"
import { td, tdEnd, th, thEnd } from "@/features/payroll/shared"
import { DraftConflict } from "@/features/vouchers/draft-conflict"
import { VoucherBadge, voucherHref } from "@/features/vouchers/shared"
import { formatCount, isZero } from "@/lib/format"
import { useQueryId } from "@/lib/use-query-id"
import { useUnsaved } from "@/lib/use-unsaved"

const AMOUNT_HINT = "اكتب مبلغاً بأرقام وخانتين على الأكثر."
const linkClass = "font-semibold text-primary-strong underline-offset-2 hover:underline"

const side = (value: string) => (isZero(value) ? null : <Amount value={value} />)

function LineSource({ line }: { line: ReconciliationLine }) {
  return (
    <>
      {line.voucher ? (
        <Link href={voucherHref(line.voucher.id)} className={linkClass}>
          {line.voucher.type_label}
          {line.voucher.number !== null ? (
            <>
              {" "}
              <Code>{line.voucher.number}</Code>
            </>
          ) : null}
        </Link>
      ) : (
        <span className="font-semibold">
          قيد <Code>{`${line.entry_number}/${line.entry_year}`}</Code>
        </span>
      )}
      <span className="block text-text-muted">
        {line.description}
        {line.voucher?.reference_no ? (
          <>
            {" "}
            · <Code>{line.voucher.reference_no}</Code>
          </>
        ) : null}
      </span>
    </>
  )
}

function LinesCard({
  rec,
  cleared,
  onChange,
}: {
  rec: Reconciliation
  cleared: ReadonlySet<number>
  /** بدونه القراءة وحدها. */
  onChange?: (cleared: ReadonlySet<number>) => void
}) {
  const every = rec.lines.length > 0 && rec.lines.every((line) => cleared.has(line.id))
  const toggle = (id: number) => {
    const next = new Set(cleared)
    if (!next.delete(id)) next.add(id)
    onChange?.(next)
  }
  return (
    <Card
      title="سطور الدفاتر"
      actions={
        onChange && rec.lines.length > 1 ? (
          <Checkbox
            label="كلها ظهرت في الكشف"
            checked={every}
            onChange={() => onChange(every ? new Set() : new Set(rec.lines.map((line) => line.id)))}
          />
        ) : null
      }
    >
      {rec.lines.length === 0 ? (
        <EmptyState title="لا حركة على الحساب حتى آخر الشهر">
          أدخل رصيد الكشف وملفه، ثم احفظ ليُحسب الفرق.
        </EmptyState>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-sm">
            <caption className="sr-only">سطور الدفاتر على الحساب</caption>
            <thead>
              <tr className="bg-surface-alt text-text-muted">
                <th scope="col" className={th}>
                  في الكشف
                </th>
                <th scope="col" className={th}>
                  التاريخ
                </th>
                <th scope="col" className={th}>
                  السند
                </th>
                <th scope="col" className={thEnd}>
                  إيداع
                </th>
                <th scope="col" className={thEnd}>
                  مدفوع
                </th>
              </tr>
            </thead>
            <tbody>
              {rec.lines.map((line) => (
                <tr key={line.id} className="border-b border-border">
                  <td className={td}>
                    <input
                      type="checkbox"
                      className="size-icon accent-primary"
                      aria-label={`ظهر في الكشف: ${line.description}`}
                      checked={cleared.has(line.id)}
                      disabled={!onChange}
                      onChange={() => toggle(line.id)}
                    />
                  </td>
                  <td className={`${td} whitespace-nowrap`}>
                    <DateText value={line.date} />
                    {line.carried ? (
                      <span className="block pt-1">
                        <StatusBadge tone="outline">منقول معلَّقاً</StatusBadge>
                      </span>
                    ) : null}
                  </td>
                  <td className={td}>
                    <LineSource line={line} />
                  </td>
                  <td className={tdEnd}>{side(line.debit)}</td>
                  <td className={tdEnd}>{side(line.credit)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <p className="pt-3 text-sm text-text-muted">
        ما لم يظهر في الكشف يبقى معلَّقاً وينتقل إلى مطابقة الشهر التالي.
      </p>
    </Card>
  )
}

function ChargesCard({ rec, canEdit }: { rec: Reconciliation; canEdit: boolean }) {
  return (
    <Card
      title="عمولات البنك في هذا الشهر"
      actions={
        canEdit ? (
          <Link href={newChargeHref(rec.id)} className={buttonClass("quiet")}>
            تسجيل عمولة
          </Link>
        ) : null
      }
    >
      {rec.charges.length === 0 ? (
        <p className="text-sm text-text-muted">
          لا عمولة مربوطة بهذه المطابقة. عمولة في الكشف وليست في الدفاتر تُسجَّل بسندها وبتاريخها فيه،
          والإيداع بسند قبض.
        </p>
      ) : (
        <ul className="flex flex-col divide-y divide-border text-sm">
          {rec.charges.map((charge) => (
            <li key={charge.id} className="flex flex-wrap items-center justify-between gap-3 py-2">
              <span>
                <Link href={voucherHref(charge.id)} className={linkClass}>
                  {charge.description}
                </Link>
                {charge.effective_date ? (
                  <span className="block text-text-muted">
                    <DateText value={charge.effective_date} />
                  </span>
                ) : null}
              </span>
              <span className="flex items-center gap-3">
                <VoucherBadge status={charge.status} label={charge.status_label} />
                <Amount value={charge.amount} className="font-semibold" />
              </span>
            </li>
          ))}
        </ul>
      )}
    </Card>
  )
}

/** مذكرة التسوية: من رصيد الدفاتر إلى رصيد الكشف. كل رقم من الخادم (R64). */
function MemoFigures({ rec }: { rec: Reconciliation }) {
  const row = "flex items-baseline justify-between gap-3 text-sm"
  return (
    <dl className="flex flex-col gap-2">
      <div className={row}>
        <dt className="text-text-secondary">رصيد الدفاتر</dt>
        <dd>
          <Amount value={rec.book_balance} />
        </dd>
      </div>
      <div className={row}>
        <dt className="text-text-secondary">إيداعات لم تظهر (−)</dt>
        <dd>
          <Amount value={rec.deposits_outstanding} />
        </dd>
      </div>
      <div className={row}>
        <dt className="text-text-secondary">مدفوعات لم تظهر (+)</dt>
        <dd>
          <Amount value={rec.payments_outstanding} />
        </dd>
      </div>
      <div className={row}>
        <dt className="text-text-secondary">رصيد كشف البنك</dt>
        <dd>
          {rec.statement_balance === null ? (
            <span className="text-text-muted">لم يُدخل</span>
          ) : (
            <Amount value={rec.statement_balance} />
          )}
        </dd>
      </div>
      <div className={`${row} border-t border-border pt-2 font-bold`}>
        <dt>الفرق غير المفسَّر</dt>
        <dd>
          {rec.unexplained === null ? (
            <span className="text-text-muted">بعد إدخال الرصيد</span>
          ) : (
            <Amount
              value={rec.unexplained}
              tone={isZero(rec.unexplained) ? undefined : "danger"}
              className="text-figure"
            />
          )}
        </dd>
      </div>
    </dl>
  )
}

function OutstandingTable({ title, lines }: { title: string; lines: ReconciliationLine[] }) {
  return (
    <section className="flex flex-col gap-2">
      <h3 className="text-base font-bold">{title}</h3>
      {lines.length === 0 ? (
        <p className="text-sm">لا شيء.</p>
      ) : (
        <table className="w-full border-collapse text-sm">
          <caption className="sr-only">{title}</caption>
          <thead>
            <tr className="bg-surface-alt text-text-muted">
              <th scope="col" className={th}>
                التاريخ
              </th>
              <th scope="col" className={th}>
                السند
              </th>
              <th scope="col" className={thEnd}>
                المبلغ
              </th>
            </tr>
          </thead>
          <tbody>
            {lines.map((line) => (
              <tr key={line.id} className="border-b border-border">
                <td className={td}>
                  <DateText value={line.date} />
                </td>
                <td className={td}>
                  <LineSource line={line} />
                </td>
                <td className={tdEnd}>
                  <Amount value={isZero(line.debit) ? line.credit : line.debit} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  )
}

function Memo({ rec }: { rec: Reconciliation }) {
  const waiting = rec.lines.filter((line) => !line.cleared)
  return (
    <Paper
      label="مذكرة التسوية المطبوعة"
      title="مذكرة تسوية البنك"
      note={`${monthOf(rec)} · ${rec.status_label}`}
    >
      <p className="text-base font-semibold">
        <Code>{rec.account.code}</Code> {rec.account.name} · حتى <DateText value={rec.end_date} />
      </p>
      <MemoFigures rec={rec} />
      <OutstandingTable
        title="إيداعات لم تظهر في الكشف"
        lines={waiting.filter((line) => !isZero(line.debit))}
      />
      <OutstandingTable
        title="مدفوعات لم تظهر في الكشف"
        lines={waiting.filter((line) => !isZero(line.credit))}
      />
      <Signatures
        rows={[
          { task: "أعدّها", by: rec.prepared_by },
          { task: "اعتمدها المدير المالي", by: rec.approved_by },
        ]}
      />
    </Paper>
  )
}

/**
 * يُعتمد ما كان معروضاً عند فتح المربع، لا آخر ما قُرئ: الرفض يعيد القراءة خلف المربع المفتوح، فلو
 * أُرسل الأحدث لاعتمدت الضغطة الثانية سطراً لم يُرَ. إغلاق المربع يُظهر السطور، وفتحه يأخذها.
 */
function Approve({ rec, onDone }: { rec: Reconciliation; onDone: (text: string) => void }) {
  const [shown, setShown] = React.useState(rec)
  const approve = useBankingMutation(
    () => bankingApi.approve(shown.id, { version: shown.version, lines_key: shown.lines_key }),
    () => onDone(`اعتُمدت مطابقة ${monthOf(rec)}.`)
  )
  return (
    <ActionDialog
      trigger="اعتماد المطابقة"
      triggerVariant="primary"
      onOpenChange={(open) => {
        if (open) setShown(rec)
      }}
      title="اعتماد مطابقة البنك"
      description={
        <>
          رصيد الكشف{" "}
          {shown.statement_balance !== null ? (
            <Amount value={shown.statement_balance} className="font-bold" />
          ) : null}{" "}
          في آخر {monthOf(rec)} بلا فرق غير مفسَّر. أي قيد يُرحَّل بعدها على الحساب بتاريخ في هذا الشهر
          أو قبله يعيدها مسودة.
        </>
      }
      confirmLabel="أعتمد المطابقة"
      mutation={approve}
    />
  )
}

function Editor({ rec }: { rec: Reconciliation }) {
  const offline = useOfflineReason()
  const [edit, setEdit] = React.useState<Edit | null>(null)
  const [done, setDone] = React.useState<string | null>(null)
  const canEdit = rec.actions.includes("EDIT")
  const shown = canEdit && edit ? edit : editOf(rec)
  const { bad: badBalance } = readBalance(shown.balance)
  useUnsaved("reconciliation", edit !== null)

  const save = useBankingMutation(
    (body: Edit) =>
      bankingApi.update(rec.id, {
        version: body.base.version,
        statement_balance: readBalance(body.balance).value,
        statement_file: body.file?.id ?? null,
        cleared: [...body.cleared],
      }),
    () => {
      setEdit(null)
      setDone("حُفظت المطابقة وأُعيد حساب الفرق.")
    }
  )
  const errors = fieldErrors(save.error)
  const change = (patch: Partial<Edit>) => {
    setDone(null)
    save.reset()
    setEdit((old) => ({ ...(old ?? editOf(rec)), ...patch }))
  }
  // المطابقة تغيّرت بعد أن بدأ التعديل: لا حفظ حتى يرى صاحبه الفرق ويختار.
  const conflict = edit !== null && rec.version > edit.base.version && !save.isPending
  const differences = edit && conflict ? editDifferences(edit, rec) : []
  const blocked = conflict ? "راجع أولاً ما تغيّر في المطابقة." : null
  const resolve = (next: Edit | null) => {
    save.reset()
    setEdit(next)
  }
  const balanced = rec.unexplained !== null && isZero(rec.unexplained)
  return (
    <>
      <div className="flex flex-1 flex-col print:hidden">
        <PageHeader
          title={`مطابقة ${monthOf(rec)}`}
          badge={
            <span className="flex flex-wrap gap-2">
              <StatusBadge tone={rec.status === "APPROVED" ? "success" : "outline"}>
                {rec.status_label}
              </StatusBadge>
              {rec.unexplained === null || balanced ? null : (
                <StatusBadge tone="danger">
                  فرق غير مفسَّر <Amount value={rec.unexplained} />
                </StatusBadge>
              )}
            </span>
          }
          description={
            <>
              <Code>{rec.account.code}</Code> {rec.account.name} · من{" "}
              <DateText value={rec.start_date} /> إلى <DateText value={rec.end_date} />
            </>
          }
          actions={
            <>
              <Link href="/banking/" className={buttonClass("quiet")}>
                كل المطابقات
              </Link>
              <DisabledReason reason={blocked ?? (edit ? "احفظ التغيير قبل الطباعة." : null)}>
                <Button variant="secondary" onClick={() => window.print()}>
                  طباعة المذكرة
                </Button>
              </DisabledReason>
            </>
          }
        />
        <div className="flex flex-col gap-5">
          {done ? <InlineMessage tone="success">{done}</InlineMessage> : null}
          {edit && conflict ? (
            <DraftConflict
              title="تغيّرت المطابقة أثناء التعديل"
              intro={
                differences.length === 0
                  ? "تغيّرت المطابقة بعد أن بدأت التعديل هنا، وما كتبته هو ما في الخادم الآن."
                  : canEdit
                    ? "حُفظت المطابقة من نافذة أخرى، أو رُحّلت عليها عمولة، بعد أن بدأت التعديل هنا. لم يُحفظ ما في هذه النافذة. راجع الفرق، ثم احفظ."
                    : `حالة المطابقة الآن «${rec.status_label}»، فلا يُحفظ عليها تعديل. لم يُحفظ ما في هذه النافذة.`
              }
              differences={differences}
              onTheirs={() => resolve(null)}
              onMine={
                canEdit
                  ? () => resolve(differences.length > 0 ? editOnto(edit, rec) : null)
                  : undefined
              }
            />
          ) : null}
          <div className="flex flex-col items-start gap-5 xl:flex-row">
            <div className="flex w-full min-w-0 flex-1 flex-col gap-5">
              <Card title="كشف البنك">
                {canEdit ? (
                  <div className="grid gap-4 md:grid-cols-2">
                    <Field
                      label="رصيد الكشف في آخر الشهر"
                      error={
                        errors.statement_balance?.[0] ?? (badBalance ? AMOUNT_HINT : undefined)
                      }
                      hint="كما طبعه البنك. المكشوف بإشارة سالب."
                    >
                      {(props) => (
                        <AmountInput
                          {...props}
                          value={shown.balance}
                          onChange={(text) => change({ balance: text })}
                        />
                      )}
                    </Field>
                    <AttachmentInput
                      label="ملف الكشف"
                      value={shown.file}
                      onChange={(file) => change({ file })}
                      error={errors.statement_file?.[0]}
                    />
                  </div>
                ) : (
                  <dl className="grid grid-cols-2 gap-4">
                    <Detail label="رصيد الكشف في آخر الشهر">
                      {rec.statement_balance === null ? (
                        "لم يُدخل بعد"
                      ) : (
                        <Amount value={rec.statement_balance} className="font-semibold" />
                      )}
                    </Detail>
                    <Detail label="ملف الكشف">
                      {rec.statement_file ? (
                        <AttachmentLink attachment={rec.statement_file} />
                      ) : (
                        "لم يُرفع بعد"
                      )}
                    </Detail>
                  </dl>
                )}
              </Card>
              <LinesCard
                rec={rec}
                cleared={shown.cleared}
                onChange={canEdit ? (cleared) => change({ cleared }) : undefined}
              />
              <ChargesCard rec={rec} canEdit={canEdit} />
            </div>
            <div className="flex w-full shrink-0 flex-col gap-5 xl:w-side">
              <Card
                title="مذكرة التسوية"
                actions={balanced ? <StatusBadge tone="success">بلا فرق</StatusBadge> : null}
              >
                <MemoFigures rec={rec} />
                {edit && canEdit ? (
                  <p role="status" className="pt-3 text-sm text-text-secondary">
                    الأرقام لآخر حفظ. احفظ ليُحسب الفرق بما في النموذج.
                  </p>
                ) : null}
              </Card>
              {rec.status === "DRAFT" && rec.blockers.length > 0 ? (
                <Card title="ما يمنع الاعتماد">
                  <ul className="flex flex-col gap-2">
                    {rec.blockers.map((blocker) => (
                      <li key={blocker.code}>
                        <InlineMessage tone="warning">{blocker.message}</InlineMessage>
                      </li>
                    ))}
                  </ul>
                </Card>
              ) : null}
              <Card title="المسؤولون">
                <dl className="grid grid-cols-2 gap-4">
                  <Detail label="أعدّها">{rec.prepared_by}</Detail>
                  <Detail label="اعتمدها">{rec.approved_by ?? "لم تُعتمد بعد"}</Detail>
                </dl>
              </Card>
            </div>
          </div>
        </div>
        {rec.actions.length > 0 || conflict ? (
          <ActionBar
            status={
              conflict ? (
                <InlineMessage tone="warning">
                  تغيّرت المطابقة بعد أن بدأت التعديل. راجع ما تغيّر في أعلى الصفحة.
                </InlineMessage>
              ) : save.error ? (
                <InlineMessage tone="danger">{errorMessage(save.error)}</InlineMessage>
              ) : edit ? (
                <p>
                  في النموذج تغيير لم يُحفظ. المعلَّم <Code>{formatCount(edit.cleared.size)}</Code> من{" "}
                  <Code>{formatCount(rec.lines.length)}</Code>.
                </p>
              ) : canEdit ? (
                <p>علّم ما ظهر في الكشف ثم احفظ. الاعتماد للمدير المالي.</p>
              ) : null
            }
          >
            {canEdit ? (
              <>
                {edit && !conflict ? (
                  <Button
                    variant="secondary"
                    disabled={save.isPending}
                    onClick={() => {
                      save.reset()
                      setEdit(null)
                    }}
                  >
                    تراجع
                  </Button>
                ) : null}
                <DisabledReason reason={offline ?? blocked}>
                  <Button
                    loading={save.isPending}
                    disabled={!edit || badBalance}
                    onClick={() => {
                      if (edit) save.mutate(edit)
                    }}
                  >
                    حفظ وحساب الفرق
                  </Button>
                </DisabledReason>
              </>
            ) : null}
            {rec.actions.includes("APPROVE") ? <Approve rec={rec} onDone={setDone} /> : null}
          </ActionBar>
        ) : null}
      </div>
      <Memo rec={rec} />
    </>
  )
}

/** مطابقة شهر لحساب بنك (الشاشة 12، القالب أ). الخادم يحسب المعلَّق والفرق وما يمنع الاعتماد. */
export function ReconciliationScreen() {
  const id = useQueryId()
  const query = useReconciliation(id)
  if (id !== null && query.data) return <Editor key={id} rec={query.data} />
  return (
    <>
      <PageHeader title="مطابقة البنك" />
      <Card>
        {id === null ? (
          <EmptyState title="لا مطابقة بهذا العنوان">افتحها من شاشة مطابقة البنك.</EmptyState>
        ) : (
          <QueryState query={query} />
        )}
      </Card>
    </>
  )
}
