"use client"

import * as React from "react"
import Link from "next/link"

import { historyApi, useHistoryBatch, useHistoryMutation, type HistoryDetail } from "@/api/history"
import { ActionDialog } from "@/components/action-dialog"
import { Amount, Code, DateTimeText } from "@/components/amount"
import { AttachmentLink } from "@/components/attachment"
import { ActionBar, PageHeader } from "@/components/page"
import { QueryState } from "@/components/query-state"
import { Steps, type StepState } from "@/components/steps"
import { Button, buttonClass } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { EmptyState, InlineMessage } from "@/components/ui/feedback"
import { Detail } from "@/features/access-shared"
import { PreviewStep } from "@/features/history/preview-step"
import { ReviewStep } from "@/features/history/review-step"
import { BatchStatus, batchHref, Count } from "@/features/history/shared"
import { useQueryId } from "@/lib/use-query-id"
import { cn } from "@/lib/utils"

type Step = "preview" | "review" | "publish"
const ORDER: Step[] = ["preview", "review", "publish"]

function firstStep(batch: HistoryDetail): Step {
  if (batch.status === "UPLOADED") return "preview"
  if (batch.status === "PUBLISHED" || batch.actions.includes("PUBLISH")) return "publish"
  return "review"
}

/** ما أُنجز فعلاً، لا ما فُتح: الرجوع إلى خطوة لا يُنقص ما بعدها. */
function stateOf(batch: HistoryDetail, step: Step, shown: Step): StepState {
  if (step === shown) return "current"
  if (step === "preview") return batch.status === "UPLOADED" ? "pending" : "done"
  if (step === "review") {
    return batch.status !== "UPLOADED" && batch.waiting === 0 ? "done" : "pending"
  }
  return batch.status === "PUBLISHED" ? "done" : "pending"
}

function BatchLinks({ ids }: { ids: number[] }) {
  return ids.map((id, index) => (
    <React.Fragment key={id}>
      {index > 0 ? "، " : null}
      <Link href={batchHref(id)} className="font-bold underline underline-offset-2">
        الدفعة <Code>{id}</Code>
      </Link>
    </React.Fragment>
  ))
}

function PublishStep({ batch }: { batch: HistoryDetail }) {
  return (
    <div className="flex flex-col gap-5">
      {batch.same_file.length > 0 ? (
        <InlineMessage tone="warning">
          الملف نفسه رُفع من قبل: <BatchLinks ids={batch.same_file} />. لا يُنشر ملف مرتين.
        </InlineMessage>
      ) : null}
      {batch.same_year.length > 0 ? (
        <InlineMessage tone="warning">
          للسنة نفسها دفعة منشورة: <BatchLinks ids={batch.same_year} />. مبالغ الدفعتين تُجمع في
          المقارنة، فتأكد أنهما لا تكرران الحركات نفسها.
        </InlineMessage>
      ) : null}
      <Card title={batch.status === "PUBLISHED" ? "ما هو منشور" : "ما سيُنشر"}>
        <dl className="grid grid-cols-2 gap-4 md:grid-cols-4">
          <Detail label="السنة">
            {batch.year === null ? "—" : <Code className="font-semibold">{batch.year}</Code>}
          </Detail>
          <Detail label="حركات جاهزة">
            <Count value={batch.ready} />
          </Detail>
          <Detail label="مجموعها">
            <Amount value={batch.total} className="font-semibold" />
          </Detail>
          <Detail label="مستبعدة">
            <Count value={batch.skipped} />
          </Detail>
          {batch.published_by && batch.published_at ? (
            <Detail label="نشرها" wide>
              {batch.published_by}، <DateTimeText value={batch.published_at} />
            </Detail>
          ) : null}
          {batch.withdrawn_by && batch.withdrawn_at ? (
            <Detail label="سحبها" wide>
              {batch.withdrawn_by}، <DateTimeText value={batch.withdrawn_at} />
            </Detail>
          ) : null}
        </dl>
      </Card>
      <InlineMessage tone="info">
        النشر يُظهر المبالغ في عمود «سنة سابقة (تاريخي)» وحده. لا قيد ولا رصيد ولا متاح يتغير به،
        والسحب يخفيها كما كانت.
      </InlineMessage>
    </div>
  )
}

function statusText(batch: HistoryDetail): React.ReactNode {
  if (batch.status === "PUBLISHED") return "منشورة. تُسحب قبل أن يُعدَّل فيها شيء."
  if (batch.waiting > 0) {
    return (
      <>
        تحتاج مراجعة قبل النشر: <Count value={batch.waiting} />.
      </>
    )
  }
  return batch.actions.includes("PUBLISH")
    ? "رُوجعت الحركات كلها."
    : "رُوجعت الحركات كلها. ينشرها المدير المالي."
}

function BatchView({ batch }: { batch: HistoryDetail }) {
  const [step, setStep] = React.useState(() => firstStep(batch))
  const publish = useHistoryMutation(() => historyApi.publish(batch.id))
  const withdraw = useHistoryMutation(() => historyApi.withdraw(batch.id))
  const go = (next: Step) => {
    setStep(next)
    window.scrollTo({ top: 0 })
  }
  // المعاينة تُفتح لمن يحلل، ما لم تُنشر الدفعة من قبل. والبقية تبدأ عنده من المراجعة.
  const steps = ORDER.filter((name) => name !== "preview" || batch.actions.includes("PARSE"))
  const shown = steps.includes(step) ? step : "review"
  const parsed = batch.status !== "UPLOADED"
  const next = steps[steps.indexOf(shown) + 1]
  const back = steps[steps.indexOf(shown) - 1]
  const move = (
    <>
      {back ? (
        <Button variant="secondary" onClick={() => go(back)}>
          السابق
        </Button>
      ) : null}
      {next && parsed ? (
        <Button variant={shown === "preview" ? "secondary" : "primary"} onClick={() => go(next)}>
          التالي
        </Button>
      ) : null}
    </>
  )
  return (
    <div className="flex flex-1 flex-col">
      <div className={cn("mx-auto w-full max-w-steps", shown !== "preview" && "flex-1")}>
        <PageHeader
          title="دفعة بيانات تاريخية"
          badge={<BatchStatus batch={batch} />}
          description={
            <>
              {batch.year === null ? null : (
                <>
                  سنة <Code>{batch.year}</Code> ·{" "}
                </>
              )}
              <AttachmentLink attachment={batch.file} /> · رفعه {batch.uploaded_by}،{" "}
              <DateTimeText value={batch.uploaded_at} />
            </>
          }
          actions={
            <Link href="/history/" className={buttonClass("quiet")}>
              كل الدفعات
            </Link>
          }
        />
        <Steps
          steps={[
            { label: "1. الرفع", hint: "ملف السنة", state: "done" },
            {
              label: "2. المعاينة",
              hint: "الأوراق والأعمدة",
              state: stateOf(batch, "preview", shown),
            },
            {
              label: "3. المراجعة",
              hint: "العلامات والحسابات",
              state: stateOf(batch, "review", shown),
            },
            { label: "4. النشر", hint: "المدير المالي", state: stateOf(batch, "publish", shown) },
          ]}
        />
        {shown === "review" && !parsed ? (
          <Card>
            <EmptyState title="الملف لم يُحلَّل بعد">
              يؤكد من رفعه أوراقه وأعمدتها، ثم تظهر حركاته هنا.
            </EmptyState>
          </Card>
        ) : shown === "review" ? (
          <ReviewStep batch={batch} />
        ) : shown === "publish" ? (
          <PublishStep batch={batch} />
        ) : null}
      </div>
      {shown === "preview" ? (
        <PreviewStep batch={batch} onParsed={() => go("review")}>
          {move}
        </PreviewStep>
      ) : null}
      {shown === "preview" || !parsed ? null : (
        <ActionBar status={<p>{statusText(batch)}</p>}>
          {move}
          {shown === "publish" && batch.actions.includes("PUBLISH") ? (
            <ActionDialog
              trigger="نشر"
              triggerVariant="primary"
              title={`نشر بيانات سنة \u2066${batch.year}\u2069`}
              description={
                <>
                  الحركات الجاهزة <Count value={batch.ready} /> بمجموع{" "}
                  <Amount value={batch.total} />، تظهر في عمود «سنة سابقة (تاريخي)». الدفاتر لا
                  تتغير.
                </>
              }
              confirmLabel="نشر الدفعة"
              mutation={publish}
            />
          ) : null}
          {shown === "publish" && batch.actions.includes("WITHDRAW") ? (
            <ActionDialog
              trigger="سحب"
              title={`سحب بيانات سنة \u2066${batch.year}\u2069`}
              description="تختفي مبالغها من المقارنة فوراً، وتعود الدفعة قابلة للتعديل ثم النشر."
              confirmLabel="سحب الدفعة"
              mutation={withdraw}
            />
          ) : null}
        </ActionBar>
      )}
    </div>
  )
}

/** دفعة واحدة بخطواتها: معاينة ثم مراجعة ثم نشر (الشاشة 20، القالب هـ). */
export function BatchScreen() {
  const id = useQueryId()
  const query = useHistoryBatch(id)
  if (query.data) return <BatchView key={query.data.id} batch={query.data} />
  return (
    <>
      <PageHeader title="دفعة بيانات تاريخية" />
      <Card>
        {id === null ? (
          <EmptyState title="لا دفعة محددة">افتح الدفعة من قائمة البيانات التاريخية.</EmptyState>
        ) : (
          <QueryState query={query} />
        )}
      </Card>
    </>
  )
}
