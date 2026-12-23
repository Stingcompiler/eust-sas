import type { RouteStation } from "@/api/vouchers"
import { DateText, DateTimeText } from "@/components/amount"
import { cn } from "@/lib/utils"

type Station = RouteStation["station"]

/** ما تفعله كل محطة (WORK_ORDER 8.1). المسار نفسه ومن وقّع من الخادم. */
const DOES: Record<Station, string> = {
  PREPARER: "إعداد السند",
  VICE_DEAN_1: "موافقة أولى",
  DEAN: "تصديق",
  VICE_DEAN_2: "توجيه بالصرف",
  FINANCE_MANAGER: "إذن الصرف",
  INTERNAL_AUDITOR: "الفحص",
  TREASURER: "الصرف",
}

/** اسم المحطة منصبها. المُعدّ ليس منصباً، فاسمه اسم محطته. */
export function stationName(station: Pick<RouteStation, "station_label" | "role_label">): string {
  return station.role_label || station.station_label
}

/** في القبض والقيد اليدوي آخر محطة تؤكد ولا تصرف (القسم 8.2). */
export function stationTask(route: RouteStation[], index: number, confirms: boolean): string {
  const station = route[index]
  if (!station) return ""
  if (confirms && index > 0) return index === route.length - 1 ? "التأكيد" : "المراجعة"
  return DOES[station.station]
}

function Signature({ station }: { station: RouteStation }) {
  return (
    <>
      <span>{station.signer}</span>
      {station.acting_for ? <span>بالإنابة عن {station.acting_for}</span> : null}
      {station.paper_signed_on ? (
        <span>
          على الورق <DateText value={station.paper_signed_on} />
        </span>
      ) : null}
    </>
  )
}

/**
 * مسار الاعتماد الأفقي (DESIGN_SYSTEM 7.2): خانة لكل محطة بخط علوي، منجزة أو حالية أو منتظرة.
 * اللون لا يتغير إلا بحالة يعيدها الخادم.
 */
export function ApprovalPath({
  route,
  confirms = false,
  mine = false,
}: {
  route: RouteStation[]
  confirms?: boolean
  /** السند عند المستخدم نفسه الآن. */
  mine?: boolean
}) {
  return (
    <div className="overflow-x-auto rounded-lg bg-surface px-5 py-4 shadow-card dark:border dark:border-card-border dark:shadow-none">
      <ol aria-label="مسار الاعتماد" className="flex min-w-steps gap-2 text-sm">
        {route.map((station, index) => (
          <li
            key={station.station}
            data-state={station.state}
            aria-current={station.state === "CURRENT" ? "step" : undefined}
            className="flex flex-1 flex-col"
          >
            <span
              aria-hidden="true"
              className={cn(
                "mb-2 h-bar transition-colors duration-progress ease-standard",
                station.state === "DONE" && "bg-bar-actual",
                station.state === "CURRENT" && "bg-primary",
                station.state === "PENDING" && "bg-border-strong"
              )}
            />
            <span className={station.state === "CURRENT" ? "font-bold" : "font-semibold"}>
              {index + 1} {stationName(station)}
            </span>
            {station.state === "CURRENT" ? (
              <span className="font-semibold text-primary">
                {mine ? "أنت · الآن" : "عنده الآن"}
              </span>
            ) : (
              <span className="text-text-muted">{stationTask(route, index, confirms)}</span>
            )}
            {station.state === "DONE" ? (
              <span className="flex flex-col text-text-muted">
                <Signature station={station} />
              </span>
            ) : null}
          </li>
        ))}
      </ol>
    </div>
  )
}

/** المسار العمودي للوحات الضيقة: المحطة، ومن وقّع ومتى. */
export function ApprovalPathList({
  route,
  confirms = false,
}: {
  route: RouteStation[]
  confirms?: boolean
}) {
  return (
    <ol aria-label="مسار الاعتماد" className="flex flex-col divide-y divide-border text-sm">
      {route.map((station, index) => (
        <li
          key={station.station}
          data-state={station.state}
          aria-current={station.state === "CURRENT" ? "step" : undefined}
          className="flex items-start justify-between gap-3 py-2"
        >
          <span
            className={cn(
              station.state === "CURRENT" && "font-bold",
              station.state === "PENDING" && "text-text-muted"
            )}
          >
            {station.state === "DONE" ? <span aria-hidden="true">✓ </span> : null}
            {stationName(station)}
          </span>
          <span className="flex flex-col items-end text-text-muted">
            {station.state === "DONE" ? (
              <>
                <Signature station={station} />
                {station.at ? <DateTimeText value={station.at} /> : null}
              </>
            ) : station.state === "CURRENT" ? (
              <span className="font-semibold text-primary">عنده الآن</span>
            ) : (
              stationTask(route, index, confirms)
            )}
          </span>
        </li>
      ))}
    </ol>
  )
}
