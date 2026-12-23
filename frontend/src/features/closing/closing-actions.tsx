"use client"

import * as React from "react"

import type { AttachmentRef } from "@/api/access"
import { fieldErrors } from "@/api/client"
import {
  closingApi,
  useClosingMutation,
  type ClosingAction,
  type ClosingDetail,
  type ClosingRequest,
  type ClosingStage,
} from "@/api/closing"
import { useReport } from "@/api/reports"
import { ActionDialog } from "@/components/action-dialog"
import { Amount, Code, DateText } from "@/components/amount"
import { AttachmentInput } from "@/components/attachment"
import { QueryState } from "@/components/query-state"
import { InlineMessage } from "@/components/ui/feedback"
import { Checkbox, Field, Textarea } from "@/components/ui/field"
import { STAGE_NAME } from "@/features/closing/shared"
import { asMoney, formatMoney, isZero } from "@/lib/format"

type Props = { detail: ClosingDetail; onOutcome: (text: string) => void }
type PendingProps = Props & { pending: ClosingRequest }

/** الإجراء الذي يعيد فحص الشروط يتعطل بسببها. الإعادة والسحب متاحان دائماً. */
const unmet = (detail: ClosingDetail): string | null =>
  detail.blockers.length > 0 ? "شروط الإقفال لم تكتمل. عالج ما يمنع أولاً." : null

/** نتيجة السنة كما في قائمتها: مربعات تقرير الخادم نفسه، فلا حساب هنا (R64). */
export const useYearResult = (detail: Pick<ClosingDetail, "start_date" | "end_date">) =>
  useReport("income", `date_from=${detail.start_date}&date_to=${detail.end_date}&compare=no`)

function Figure({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-baseline justify-between gap-4">
      <dt className="text-text-secondary">{label}</dt>
      <dd>
        <Amount value={value} className="font-bold" />
      </dd>
    </div>
  )
}

/** أرقام الإقفال المبدئي قبل تأكيده، من تقارير الخادم. بدونها لا يُؤكَّد. */
function useSoftFigures(detail: ClosingDetail) {
  const income = useYearResult(detail)
  const reserve = useReport("reserve", `year=${detail.year}`)
  return { income, reserve, ready: Boolean(income.data && reserve.data) }
}

/** ما سيحدث بالأرقام (DESIGN_SYSTEM 7.1). */
function SoftEffect({
  detail,
  figures: { income, reserve },
}: {
  detail: ClosingDetail
  figures: ReturnType<typeof useSoftFigures>
}) {
  const left = reserve.data?.tiles.find((tile) => tile.label === "رصيد الاحتياط")?.value
  const failed = [income, reserve].find((query) => query.error) ?? income
  return (
    <div className="flex flex-col gap-3 text-sm">
      {income.data && reserve.data ? (
        <dl aria-label="أرقام الإقفال" className="flex flex-col gap-1">
          {income.data.tiles.map((tile) =>
            tile.value ? <Figure key={tile.label} label={tile.label} value={tile.value} /> : null
          )}
          {left && !isZero(left) ? <Figure label="باقي الاحتياط" value={left} /> : null}
        </dl>
      ) : (
        <QueryState query={failed} />
      )}
      <ul className="flex list-disc flex-col gap-1 ps-5">
        <li>
          يُرحَّل قيد الإقفال بتاريخ <DateText value={detail.end_date} />: تُصفَّر الإيرادات والمصروفات،
          والفرق إلى فائض السنوات السابقة.
        </li>
        <li>
          باقي الاحتياط إن وُجد يعود إلى الفائض، وإيراد العملة المعلَّق إن وُجد يُعترف به في أول السنة
          التالية.
        </li>
        <li>
          لا يُقبل بعدها في سنة <Code>{detail.year}</Code> إلا قيد تسوية نهاية السنة.
        </li>
      </ul>
      <InlineMessage tone="warning">لا رجعة في الإقفال بعد التأكيد.</InlineMessage>
    </div>
  )
}

function FinalEffect({ detail }: { detail: ClosingDetail }) {
  return (
    <div className="flex flex-col gap-3 text-sm">
      <ul className="flex list-disc flex-col gap-1 ps-5">
        <li>
          لا يُرحَّل بعدها أي قيد في سنة <Code>{detail.year}</Code>، وفتراتها كلها تُقفل.
        </li>
        <li>سند لم يُرحَّل بتاريخ في السنة لن يُرحَّل: يُعاد أو يُلغى.</li>
        <li>خطأ يُكتشف بعدها يُصحَّح بقيد في السنة المفتوحة.</li>
      </ul>
      <InlineMessage tone="warning">لا رجعة في الإقفال النهائي.</InlineMessage>
    </div>
  )
}

/** ما يُعرض ولا يمنع يقرؤه المدير المالي في الصفحة، ثم يؤكد اطّلاعه عليه هنا. */
function Request({ detail, stage, onOutcome }: Props & { stage: ClosingStage }) {
  const [seen, setSeen] = React.useState(false)
  const [report, setReport] = React.useState<AttachmentRef | null>(null)
  const final = stage === "FINAL"
  const request = useClosingMutation(
    () =>
      closingApi.request(detail.year, {
        stage,
        acknowledged: seen,
        ...(final ? { external_report: report?.id ?? null } : {}),
      }),
    () => onOutcome(`قُدّم طلب ${STAGE_NAME[stage]}، وهو الآن عند المراجع الداخلي.`)
  )
  const errors = fieldErrors(request.error)
  return (
    <ActionDialog
      trigger={`طلب ${STAGE_NAME[stage]}`}
      triggerVariant="primary"
      title={`طلب ${STAGE_NAME[stage]} لسنة \u2066${detail.year}\u2069`}
      description="يراجعه المراجع الداخلي ثم يؤكده العميد. لا يتغير شيء في الدفاتر قبل تأكيد العميد."
      confirmLabel="تقديم الطلب"
      mutation={request}
      canSubmit={seen && (!final || report !== null)}
      disabledReason={unmet(detail)}
      onDone={() => {
        setSeen(false)
        setReport(null)
      }}
    >
      {final ? (
        <AttachmentInput
          label="تقرير المراجع الخارجي"
          value={report}
          onChange={setReport}
          error={errors.external_report?.[0]}
        />
      ) : null}
      <Checkbox
        label="اطّلعت على العهد القائمة والاستقطاعات والذمم والسندات في المحطات كما هي معروضة."
        checked={seen}
        onChange={(event) => setSeen(event.target.checked)}
      />
      {errors.acknowledged?.[0] ? (
        <InlineMessage tone="danger">{errors.acknowledged[0]}</InlineMessage>
      ) : null}
    </ActionDialog>
  )
}

function Withdraw({ pending, onOutcome }: PendingProps) {
  const withdraw = useClosingMutation(
    () => closingApi.withdraw(pending.id),
    () => onOutcome("سُحب طلب الإقفال. الدفاتر كما كانت.")
  )
  return (
    <ActionDialog
      trigger="سحب الطلب"
      triggerVariant="quiet"
      title={`سحب طلب ${STAGE_NAME[pending.stage]}`}
      description="ينتهي الطلب بلا أثر ويبقى في السجل. يمكن تقديم طلب جديد بعده."
      confirmLabel="تأكيد السحب"
      mutation={withdraw}
    />
  )
}

/** المراجع الداخلي أو العميد يعيد الطلب إلى المدير المالي بسببه. */
function SendBack({
  pending,
  onOutcome,
  send,
}: PendingProps & { send: (note: string) => Promise<ClosingDetail> }) {
  const [note, setNote] = React.useState("")
  const back = useClosingMutation(
    () => send(note.trim()),
    () => onOutcome("أُعيد الطلب إلى المدير المالي بسببه.")
  )
  return (
    <ActionDialog
      trigger="إعادة بسبب"
      title={`إعادة طلب ${STAGE_NAME[pending.stage]}`}
      description="ينتهي الطلب، ويصل سببك إلى المدير المالي ليستكمل ما يلزم ثم يقدّم طلباً جديداً."
      confirmLabel="إعادة الطلب"
      mutation={back}
      canSubmit={note.trim() !== ""}
      onDone={() => setNote("")}
    >
      <Field label="ما يُستكمل قبل الإقفال" error={fieldErrors(back.error).note?.[0]}>
        {(props) => (
          <Textarea
            {...props}
            required
            maxLength={500}
            value={note}
            onChange={(event) => setNote(event.target.value)}
          />
        )}
      </Field>
    </ActionDialog>
  )
}

function Review({ detail, pending, onOutcome }: PendingProps) {
  const review = useClosingMutation(
    () => closingApi.review(pending.id, true),
    () => onOutcome("سُجّلت مراجعتك، والطلب الآن عند العميد.")
  )
  return (
    <ActionDialog
      trigger="تمرير إلى العميد"
      triggerVariant="primary"
      title={`مراجعة طلب ${STAGE_NAME[pending.stage]}`}
      description={
        <>
          تؤكد أنك راجعت شروط الإقفال وما عُرض معها لسنة <Code>{detail.year}</Code>. تُقفل السنة حين
          يؤكد العميد.
        </>
      }
      confirmLabel="راجعته، يُمرَّر إلى العميد"
      mutation={review}
      disabledReason={unmet(detail)}
    />
  )
}

/** رسالة ما بعد التأكيد بأرقام القيود التي رحّلها الخادم. */
function closedMessage(data: ClosingDetail, stage: ClosingStage): string {
  if (stage === "FINAL") return `أُقفلت سنة ${data.year} نهائياً.`
  const [entry] = data.entries.filter((row) => row.kind === "CLOSING" && !row.supplementary)
  return entry
    ? `أُقفلت سنة ${data.year} مبدئياً بالقيد ${entry.number}/${entry.year} بمبلغ ${formatMoney(asMoney(entry.total))}.`
    : `أُقفلت سنة ${data.year} مبدئياً.`
}

function Decide({ detail, pending, onOutcome }: PendingProps) {
  const decide = useClosingMutation(
    () => closingApi.decide(pending.id, true),
    (data) => onOutcome(closedMessage(data, pending.stage))
  )
  const figures = useSoftFigures(detail)
  const final = pending.stage === "FINAL"
  return (
    <ActionDialog
      trigger={`تأكيد ${STAGE_NAME[pending.stage]}`}
      triggerVariant="primary"
      title={`تأكيد ${STAGE_NAME[pending.stage]} لسنة \u2066${detail.year}\u2069`}
      confirmLabel={final ? "أقفل السنة نهائياً" : "أقفل السنة مبدئياً"}
      mutation={decide}
      canSubmit={final || figures.ready}
      disabledReason={unmet(detail)}
    >
      {final ? <FinalEffect detail={detail} /> : <SoftEffect detail={detail} figures={figures} />}
    </ActionDialog>
  )
}

/** إجراءات المستخدم الآن كما أعادها الخادم، والأساسي آخرها. الخادم يعيد الفحص عند التنفيذ. */
export function ClosingActions(props: Props) {
  const { detail, onOutcome } = props
  const { pending } = detail
  const can = (action: ClosingAction) => detail.actions.includes(action)
  return (
    <>
      {pending ? (
        <>
          {can("WITHDRAW") ? <Withdraw {...props} pending={pending} /> : null}
          {can("REVIEW") ? (
            <>
              <SendBack
                {...props}
                pending={pending}
                send={(note) => closingApi.review(pending.id, false, note)}
              />
              <Review {...props} pending={pending} />
            </>
          ) : null}
          {can("DECIDE") ? (
            <>
              <SendBack
                {...props}
                pending={pending}
                send={(note) => closingApi.decide(pending.id, false, note)}
              />
              <Decide {...props} pending={pending} />
            </>
          ) : null}
        </>
      ) : null}
      {can("REQUEST_SOFT") ? <Request detail={detail} stage="SOFT" onOutcome={onOutcome} /> : null}
      {can("REQUEST_FINAL") ? (
        <Request detail={detail} stage="FINAL" onOutcome={onOutcome} />
      ) : null}
    </>
  )
}
