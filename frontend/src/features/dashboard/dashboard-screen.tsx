"use client"

import Link from "next/link"

import { useConfirmations } from "@/api/access"
import { useBudgetPending } from "@/api/budget"
import { useFinancialSetup } from "@/api/finance"
import { useDashboard, type DashboardCard } from "@/api/reports"
import { useInbox } from "@/api/vouchers"
import { Amount, Code, DateText } from "@/components/amount"
import { rowsOf } from "@/components/data-table"
import { PageHeader } from "@/components/page"
import { QueryState } from "@/components/query-state"
import { useCurrentUser } from "@/components/shell/app-shell"
import { buttonClass } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { EmptyState } from "@/components/ui/feedback"
import { AssetDifferenceCard } from "@/features/registers/asset-match"
import { Drill, ReportTiles, Value } from "@/features/reports/value"
import { VoucherBadge, voucherHref } from "@/features/vouchers/shared"
import { formatAge, formatCount } from "@/lib/format"

function PendingConfirmations() {
  const confirmations = useConfirmations()
  const budget = useBudgetPending()
  // عدد طلبات لا مبلغ: مجموع القائمتين كما وصلتا.
  const count =
    confirmations.data && budget.data
      ? confirmations.data.items.filter((item) => !item.awaiting_other).length + budget.data.length
      : undefined
  return (
    <Card
      title="طلبات تنتظر تأكيدي"
      actions={
        <Link href="/confirmations/" className={buttonClass("secondary")}>
          فتح الطلبات
        </Link>
      }
    >
      {count === undefined ? (
        <p className="text-sm text-text-muted">تُقرأ من الخادم…</p>
      ) : count === 0 ? (
        <p className="text-sm text-text-secondary">لا طلب يقف عند منصبك الآن.</p>
      ) : (
        <p className="text-sm">
          <span className="text-figure font-semibold">{formatCount(count)}</span> من الطلبات تقف عند
          منصبك.
        </p>
      )}
    </Card>
  )
}

/** يظهر للمدير المالي حتى يحدد التاريخ ويراجع الشجرة. الأرصدة الافتتاحية تُتخطى (القسم 19.1). */
function FinancialSetupPrompt() {
  const { data } = useFinancialSetup()
  if (!data || (data.go_live_date && data.chart_reviewed_at)) return null
  return (
    <Card
      title="الإعداد المالي لم يكتمل"
      actions={
        <Link href="/setup/" className={buttonClass("primary")}>
          فتح المعالج
        </Link>
      }
    >
      <p className="text-sm text-text-secondary">
        {data.go_live_date
          ? "بقيت مراجعة شجرة الحسابات وربطها ببنود الموازنة."
          : "حدد تاريخ بدء التشغيل: منه تُنشأ السنة المالية الأولى وفتراتها."}
      </p>
    </Card>
  )
}

/** في الخطوة 5 من المعالج يُدخل الوكيل الموازنة ويعتمد الهيكل، ولا سند يُصرف بلا موازنة. تختفي متى أتمّ نصيبه. */
function ViceSetupPrompt() {
  const { data } = useFinancialSetup()
  if (!data?.first_year || (data.salary_structure_set && data.budget_submitted)) return null
  return (
    <Card title="إعداد ينتظرك">
      <div className="flex flex-col gap-4">
        <p className="text-sm text-text-secondary">
          أنت من يُدخل موازنة السنة ويؤكدها العميد، ومن يعتمد المرتبات التي يرسلها معدّ الرواتب. لا
          سند يُصرف بلا موازنة معتمدة.
        </p>
        <div className="flex flex-wrap gap-2">
          {data.budget_submitted ? null : (
            <Link href="/budget/" className={buttonClass("primary")}>
              إدخال الموازنة
            </Link>
          )}
          {data.salary_structure_set ? null : (
            <Link href="/payroll/structure/" className={buttonClass("secondary")}>
              الهيكل الراتبي
            </Link>
          )}
        </div>
      </div>
    </Card>
  )
}

/** حساب بلا دور سارٍ لا شيء له في القائمة. يعرف السبب، وتظهر شاشاته وحدها متى أُكِّد دوره. */
function NoRoleYet() {
  return (
    <Card>
      <EmptyState title="حسابك ينتظر دوره">
        يطلب مدير النظام دورك ثم يؤكده العميد. تظهر شاشاتك هنا متى أُكِّد، دون أن تعيد الدخول. إن طال
        الانتظار فراجع مدير النظام.
      </EmptyState>
    </Card>
  )
}

/** نائب بلا إنابة سارية لا شيء له في القائمة. يعرف متى تظهر شاشاته بدل صفحة خالية. */
function DormantDeputy() {
  return (
    <Card>
      <EmptyState title="لا إنابة سارية الآن">
        حسابك لنائب، ولا ينفّذ إجراءً إلا ضمن إنابة. تظهر هنا شاشات المنصب وما ينتظره يوم تبدأ إنابتك،
        وتختفي يوم تنتهي.
      </EmptyState>
    </Card>
  )
}

/** أقدم ما ينتظر المستخدم في السندات. الصندوق كاملاً في شاشته. */
function InboxCard() {
  const query = useInbox()
  const rows = rowsOf(query)
  return (
    <Card
      title="صندوق الوارد"
      actions={
        rows.length > 0 ? (
          <Link href="/inbox/" className={buttonClass("secondary")}>
            فتح الصندوق
          </Link>
        ) : null
      }
    >
      {!query.data ? (
        <QueryState query={query} />
      ) : rows.length === 0 ? (
        <EmptyState title="لا شيء ينتظرك">
          تظهر هنا السندات حين تصل إلى محطتك، وما يُعاد إليك لتصحيحه.
        </EmptyState>
      ) : (
        <ul className="flex flex-col divide-y divide-border text-sm">
          {rows.slice(0, 5).map((row) => (
            <li key={row.id} className="flex flex-wrap items-center gap-3 py-2">
              <Link
                href={voucherHref(row.id)}
                className="min-w-0 flex-1 truncate font-semibold underline-offset-2 hover:underline"
              >
                {row.description}
              </Link>
              <span className="text-text-muted">{formatAge(row.age_days)}</span>
              <VoucherBadge status={row.status} label={row.status_label} />
              <Amount value={row.net_total} />
            </li>
          ))}
        </ul>
      )}
    </Card>
  )
}

/** قائمة قصيرة من الخادم: ما يستدعي النظر وحده، وما زاد عنها في شاشتها. */
function BoardCard({ card }: { card: DashboardCard }) {
  return (
    <Card
      title={card.title}
      actions={
        <Link href={card.href} className={buttonClass("quiet")} aria-label={`فتح ${card.title}`}>
          فتح
        </Link>
      }
    >
      <ul className="flex flex-col divide-y divide-border text-sm">
        {card.rows.map((row, index) => (
          <li key={index} className="flex flex-wrap items-baseline justify-between gap-x-4 py-2">
            <span className="flex min-w-0 flex-1 flex-col">
              <span className="font-semibold">
                <Drill href={row.href}>{row.label}</Drill>
              </span>
              {row.hint ? <span className="text-text-muted">{row.hint}</span> : null}
            </span>
            <Value value={row.value} kind={row.kind} tone={row.tone} />
          </li>
        ))}
      </ul>
      {card.more > 0 ? (
        <p className="pt-2 text-sm text-text-muted">
          غير المعروض: <Code>{formatCount(card.more)}</Code>
        </p>
      ) : null}
    </Card>
  )
}

/**
 * لوحة التحكم (قالب د): مربعات الملخص ثم صندوق الوارد وما يستدعي النظر، بحسب ما يقرؤه الدور.
 * لا رقم يُعرض لا يأتي من الخادم.
 */
export function DashboardScreen() {
  const me = useCurrentUser()
  const board = useDashboard()
  const dormant = me.user.is_deputy && me.user.role && !me.acting_role
  const shows = (key: string) =>
    me.nav.some((group) => group.items.some((item) => item.key === key))
  return (
    <>
      <PageHeader
        title="لوحة التحكم"
        description={
          <>
            مرحباً {me.user.full_name}. اليوم <DateText value={me.today} />.
          </>
        }
      />
      <div className="flex flex-col gap-5">
        {board.data ? (
          <ReportTiles label="ملخص اليوم" tiles={board.data.tiles} />
        ) : (
          <QueryState query={board} />
        )}
        {me.user.role ? null : <NoRoleYet />}
        {dormant ? <DormantDeputy /> : null}
        {shows("financial-setup") ? <FinancialSetupPrompt /> : null}
        {me.acting_role === "VICE_DEAN" ? <ViceSetupPrompt /> : null}
        {shows("assets") ? <AssetDifferenceCard /> : null}
        <div className="card-grid empty:hidden">
          {shows("inbox") ? <InboxCard /> : null}
          {shows("confirmations") ? <PendingConfirmations /> : null}
          {board.data?.cards.map((card) => (
            <BoardCard key={card.key} card={card} />
          ))}
        </div>
      </div>
    </>
  )
}
