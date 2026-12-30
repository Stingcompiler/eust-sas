"use client"

import * as React from "react"
import Link from "next/link"

import { errorMessage, fieldErrors } from "@/api/client"
import {
  financeApi,
  useFinanceMutation,
  useFinancialSetup,
  type FinancialSetup,
} from "@/api/finance"
import { ActionDialog } from "@/components/action-dialog"
import { Code, DateText, DateTimeText } from "@/components/amount"
import { PageHeader } from "@/components/page"
import { QueryState } from "@/components/query-state"
import { useOfflineReason } from "@/components/shell/connection"
import { Steps, type StepState } from "@/components/steps"
import { DateInput } from "@/components/typed-inputs"
import { Button, buttonClass } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { DisabledReason, InlineMessage, StatusBadge } from "@/components/ui/feedback"
import { Field } from "@/components/ui/field"
import { OpeningStep } from "@/features/setup/opening-step"
import { formatCount, formatDate, parseDate, parseInteger } from "@/lib/format"

function GoLiveStep({ data }: { data: FinancialSetup }) {
  const offline = useOfflineReason()
  // لا قيمة مقترحة: التاريخ قرار المدير المالي (D12).
  const [text, setText] = React.useState(data.go_live_date ? formatDate(data.go_live_date) : "")
  const date = parseDate(text)
  const save = useFinanceMutation(() => financeApi.setGoLive(date ?? ""))
  if (data.go_live_locked || !data.can_set_go_live) {
    return (
      <InlineMessage tone="info">
        {data.go_live_date ? (
          <>
            بدء التشغيل <DateText value={data.go_live_date} />.{" "}
            {data.go_live_locked ? "رُحِّل أول قيد، فلا يتغير التاريخ." : null}
          </>
        ) : (
          "يحدده المدير المالي."
        )}
      </InlineMessage>
    )
  }
  const year = date?.slice(0, 4)
  const month = date ? parseInteger(date.slice(5, 7)) : null
  const unchanged = date !== null && date === data.go_live_date
  return (
    <form
      className="flex flex-col gap-4"
      onSubmit={(event) => {
        event.preventDefault()
        save.mutate(undefined)
      }}
    >
      <Field
        label="تاريخ بدء التشغيل"
        error={
          fieldErrors(save.error).go_live_date?.[0] ??
          (text.trim().length >= 10 && !date ? "اكتب التاريخ بصيغة يوم/شهر/سنة." : undefined)
        }
        hint="يوم/شهر/سنة. قد يكون وسط السنة. يُصحَّح حتى ترحيل أول قيد، ثم يُقفل."
      >
        {(props) => (
          <DateInput
            {...props}
            required
            value={text}
            onChange={(value) => {
              save.reset()
              setText(value)
            }}
          />
        )}
      </Field>
      {year && month ? (
        <p className="text-sm">
          السنة المالية الأولى <Code className="font-bold">{year}</Code>.{" "}
          {month > 1 ? (
            <>
              الفترات من <Code>1</Code> إلى <Code>{month - 1}</Code> تُنشأ مقفلة وتبقى مقفلة.
            </>
          ) : (
            "كل فتراتها مفتوحة."
          )}
        </p>
      ) : null}
      {save.error ? <InlineMessage tone="danger">{errorMessage(save.error)}</InlineMessage> : null}
      {data.go_live_date && unchanged ? (
        <InlineMessage tone="success">
          حُفظ التاريخ، وأُنشئت السنة المالية <Code>{data.first_year ?? ""}</Code> وفتراتها.
        </InlineMessage>
      ) : null}
      <div className="flex justify-end">
        <DisabledReason reason={offline}>
          <Button type="submit" loading={save.isPending} disabled={!date || unchanged}>
            {data.go_live_date ? "تصحيح التاريخ" : "حفظ التاريخ وإنشاء السنة"}
          </Button>
        </DisabledReason>
      </div>
    </form>
  )
}

function ChartStep({ data }: { data: FinancialSetup }) {
  const review = useFinanceMutation(() => financeApi.chartReviewed())
  const blocked = !data.can_manage_chart
    ? "المراجعة لحامل صلاحية تعديل شجرة الحسابات. يطلبها مدير النظام ويؤكدها العميد."
    : data.unlinked.length > 0
      ? "اربط كل حساب نشط ببند أو علّمه معفى أولاً."
      : null
  return (
    <div className="flex flex-col gap-4">
      <p className="text-sm text-text-secondary">
        راجع أسماء البنوك والخزائن كما هي عندكم، وعطّل ما لا تستعملونه، وتأكد من بند كل حساب مصروف
        وأصل ثابت.
      </p>
      <dl className="flex flex-wrap gap-6 text-sm">
        <div>
          <dt className="text-text-muted">حسابات الترحيل</dt>
          <dd className="text-figure font-semibold">{formatCount(data.chart_accounts)}</dd>
        </div>
        <div>
          <dt className="text-text-muted">بلا بند ولا إعفاء</dt>
          <dd className="text-figure font-semibold">{formatCount(data.unlinked.length)}</dd>
        </div>
      </dl>
      {data.unlinked.length > 0 ? (
        <InlineMessage tone="warning">
          حسابات تنتظر الربط: <Code>{data.unlinked.join(" ")}</Code>
        </InlineMessage>
      ) : null}
      {data.chart_reviewed_at ? (
        <InlineMessage tone="success">
          أُقرّت المراجعة في <DateTimeText value={data.chart_reviewed_at} />.
        </InlineMessage>
      ) : null}
      <div className="flex flex-wrap items-start justify-end gap-2">
        <Link href="/accounts/" className={buttonClass("secondary")}>
          شجرة الحسابات
        </Link>
        <Link href="/budget-items/" className={buttonClass("secondary")}>
          بنود الموازنة
        </Link>
        {data.chart_reviewed_at ? null : (
          <ActionDialog
            trigger="أقرّ بالمراجعة"
            triggerVariant="primary"
            title="إقرار مراجعة الشجرة"
            description="يُسجَّل باسمك أن الشجرة وأسماء البنوك والربط روجعت. التعديل يبقى متاحاً بعدها."
            confirmLabel="تسجيل المراجعة"
            mutation={review}
            disabledReason={blocked}
          />
        )}
      </div>
    </div>
  )
}

function DeductionsStep({ data }: { data: FinancialSetup }) {
  const review = useFinanceMutation(() => financeApi.deductionsReviewed())
  return (
    <div className="flex flex-col gap-4">
      <p className="text-sm text-text-secondary">
        راجع قيم الدمغة والتأمين كما هي مقررة عندكم، وأدخل شرائح ضريبة الدخل. الضريبة معطَّلة حتى تُدخل
        شرائحها.
      </p>
      {data.deductions_reviewed_at ? (
        <InlineMessage tone="success">
          أُقرّت المراجعة في <DateTimeText value={data.deductions_reviewed_at} />.
        </InlineMessage>
      ) : null}
      <div className="flex flex-wrap items-start justify-end gap-2">
        <Link href="/deductions/" className={buttonClass("secondary")}>
          قواعد الاستقطاع
        </Link>
        {data.deductions_reviewed_at ? null : (
          <ActionDialog
            trigger="أقرّ بمراجعة القواعد"
            triggerVariant="primary"
            title="إقرار مراجعة قواعد الاستقطاع"
            description="يُسجَّل باسمك أن القواعد وقيمها روجعت. التعديل يبقى متاحاً بعدها."
            confirmLabel="تسجيل المراجعة"
            mutation={review}
            disabledReason={
              data.can_set_deductions
                ? null
                : "المراجعة لحامل صلاحية ضبط قواعد الاستقطاع. يطلبها مدير النظام ويؤكدها العميد."
            }
          />
        )}
      </div>
    </div>
  )
}

function Progress({ done, text, pending }: { done: boolean; text: string; pending: string }) {
  return <InlineMessage tone={done ? "success" : "info"}>{done ? text : pending}</InlineMessage>
}

function StructureStep({ data }: { data: FinancialSetup }) {
  return (
    <div className="flex flex-col gap-4">
      <p className="text-sm text-text-secondary">
        معدّ الرواتب يُنشئ الدرجات العلمية والوظيفية، ثم يكتب مبالغها في الهيكل الراتبي، ثم يسجّل
        الأسماء على درجاتها. والمدير المالي يضع البدلات ويعتمد الهيكل ومرتبات الأسماء. ثم يُدخل
        الوكيل سقوف موازنة السنة بوثيقتها، والعميد يؤكدها.
      </p>
      <Progress
        done={data.salary_structure_set}
        text="الهيكل الراتبي معتمد."
        pending="الهيكل الراتبي لم يُعتمد بعد."
      />
      <Progress
        done={data.budget_approved}
        text="الموازنة معتمدة."
        pending="الموازنة لم تُعتمد بعد، ولا سند يُصرف بلا موازنة معتمدة."
      />
      <div className="flex flex-wrap justify-end gap-2">
        <Link href="/payroll/grades/" className={buttonClass("secondary")}>
          الدرجات
        </Link>
        <Link href="/payroll/structure/" className={buttonClass("secondary")}>
          الهيكل الراتبي
        </Link>
        <Link href="/payroll/allowances/" className={buttonClass("secondary")}>
          البدلات والبنود
        </Link>
        <Link href="/payroll/employees/" className={buttonClass("secondary")}>
          العاملون
        </Link>
        <Link href="/budget/" className={buttonClass("secondary")}>
          الموازنة
        </Link>
      </div>
    </div>
  )
}

function CustodyStep({ data }: { data: FinancialSetup }) {
  return (
    <div className="flex flex-col gap-4">
      <p className="text-sm text-text-secondary">
        لكل عهدة أمينها وسقف عمليته وبنودها. عهدة لها رصيد افتتاحي يُكتب سقفها هنا مرة واحدة،
        والجديدة سقفها بسند صرفها.
      </p>
      {data.custodians > 0 ? (
        <InlineMessage tone="success">
          أمناء العهد النشطون: <Code>{String(data.custodians)}</Code>
        </InlineMessage>
      ) : null}
      {data.can_manage_custody ? null : (
        <InlineMessage tone="info">
          يسجّلهم حامل صلاحية ضبط حدود العهد. يطلبها مدير النظام ويؤكدها العميد.
        </InlineMessage>
      )}
      <div className="flex justify-end">
        <Link href="/custody/" className={buttonClass("secondary")}>
          أمناء العهد
        </Link>
      </div>
    </div>
  )
}

/**
 * القسم المالي من معالج الإعداد (الشاشة 19، القالب هـ، القسم 19.1). كل خطوة تُتخطّى وتُكمل لاحقاً.
 */
export function FinancialSetupScreen() {
  const query = useFinancialSetup()
  const data = query.data
  if (!data) {
    return (
      <div className="mx-auto max-w-steps">
        <PageHeader title="معالج الإعداد المالي" />
        <Card>
          <QueryState query={query} />
        </Card>
      </div>
    )
  }
  const order = [
    Boolean(data.go_live_date),
    Boolean(data.chart_reviewed_at),
    data.opening_status === "PAID",
    Boolean(data.deductions_reviewed_at),
    data.salary_structure_set && data.budget_approved,
    data.custodians > 0,
  ]
  const firstOpen = order.indexOf(false)
  const state = (index: number): StepState =>
    order[index] ? "done" : index === firstOpen ? "current" : "pending"
  return (
    <div className="mx-auto max-w-steps">
      <PageHeader
        title="معالج الإعداد المالي"
        badge={<StatusBadge tone="outline">القسم المالي</StatusBadge>}
        description="كل خطوة تُتخطّى وتُكمل لاحقاً."
      />
      <Steps
        steps={[
          { label: "1. السنة الأولى وتاريخ البدء", hint: "المدير المالي", state: state(0) },
          { label: "2. مراجعة الشجرة والربط", hint: "حامل صلاحية الشجرة", state: state(1) },
          { label: "3. الأرصدة الافتتاحية", hint: "يؤكدها المراجع الداخلي", state: state(2) },
          { label: "4. قواعد الاستقطاع", hint: "حامل صلاحية القواعد", state: state(3) },
          {
            label: "5. الهيكل والموازنة",
            hint: "معدّ الرواتب والمدير المالي والوكيل",
            state: state(4),
          },
          { label: "6. أمناء العهد", hint: "حامل صلاحية الحدود", state: state(5) },
        ]}
      />
      <div className="flex flex-col gap-5">
        <Card title="1. السنة المالية الأولى وتاريخ بدء التشغيل">
          <GoLiveStep key={data.go_live_date ?? ""} data={data} />
        </Card>
        <Card title="2. مراجعة الشجرة وأسماء البنوك وربط البنود">
          <ChartStep data={data} />
        </Card>
        <Card title="3. الأرصدة الافتتاحية">
          <OpeningStep goLive={data.go_live_date} />
        </Card>
        <Card title="4. قواعد الاستقطاع وشرائح الضريبة">
          <DeductionsStep data={data} />
        </Card>
        <Card title="5. الهيكل الراتبي والموازنة">
          <StructureStep data={data} />
        </Card>
        <Card title="6. أمناء العهد وسقوفهم وبنودهم">
          <CustodyStep data={data} />
        </Card>
      </div>
    </div>
  )
}
