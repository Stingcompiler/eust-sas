"use client"

import * as React from "react"
import Link from "next/link"
import { usePathname } from "next/navigation"
import { useQueryClient } from "@tanstack/react-query"
import {
  BellIcon,
  CalendarIcon,
  CheckIcon,
  ChevronLeftIcon,
  LogOutIcon,
  MoonIcon,
  SunIcon,
  UserIcon,
} from "lucide-react"

import {
  authApi,
  queryKeys,
  useMe,
  useNotifications,
  type Me,
  type UiTheme,
  type UiWeight,
} from "@/api/auth"
import { ConnectionLostError, isUnauthenticated } from "@/api/client"
import { useConfirmationsCount } from "@/api/access"
import { useInboxCount } from "@/api/vouchers"
import { useWriteMutation } from "@/api/mutation"
import { Code, DateText, DateTimeText } from "@/components/amount"
import { OrgLogo } from "@/components/org-logo"
import { navIcon } from "@/components/shell/icons"
import { LeaveGuard } from "@/components/shell/leave-guard"
import { MenuDrawer } from "@/components/shell/menu-drawer"
import { PushControl } from "@/components/shell/push-control"
import { OfflineState, StatusBars, useConnectionState } from "@/components/shell/connection"
import { SessionGate, toLogin } from "@/components/shell/session-gate"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogTrigger } from "@/components/ui/dialog"
import { EmptyState, Skeleton } from "@/components/ui/feedback"
import { PasswordForm } from "@/features/account/password-form"
import { formatCount } from "@/lib/format"
import { useCurrentPageTitle, usePageTitle, useTitleCount } from "@/lib/page-title"
import { retryNow } from "@/lib/pwa/connection"
import { dropForeignPush } from "@/lib/pwa/push"
import { activateUpdate } from "@/lib/pwa/update"
import { applyTheme, currentTheme, subscribeTheme } from "@/lib/theme"
import { cn } from "@/lib/utils"

const MeContext = React.createContext<Me | null>(null)

/** المستخدم الحالي داخل الهيكل. يُضمن وجوده لأن الهيكل لا يرسم المحتوى قبله. */
export function useCurrentUser(): Me {
  const me = React.useContext(MeContext)
  if (!me) throw new Error("useCurrentUser خارج AppShell")
  return me
}

const iconButton =
  "inline-flex size-control shrink-0 items-center justify-center rounded-md text-text-secondary transition-colors duration-hover hover:bg-surface-alt hover:text-text disabled:cursor-not-allowed disabled:text-text-muted disabled:hover:bg-transparent"

/** بند القائمة المفتوح: أطول مسار يبدأ به العنوان، فلا يُعلَّم `/budget/` مع `/budget/reserve/`. */
function activeHref(me: Me, pathname: string): string | null {
  return me.nav
    .flatMap((group) => group.items.map((item) => item.href))
    .filter((href) => (href === "/" ? pathname === "/" : pathname.startsWith(href)))
    .reduce<string | null>((best, href) => (best && best.length >= href.length ? best : href), null)
}

/** عدد بجانب بند القائمة (DESIGN_SYSTEM 6.1). */
function NavCount({ count, more = false }: { count: number | undefined; more?: boolean }) {
  if (!count) return null
  return (
    <span className="ms-auto rounded-pill bg-primary px-2 text-sm font-bold text-on-primary">
      <span className="bidi-isolate">
        {formatCount(count)}
        {more ? "+" : ""}
      </span>
      <span className="sr-only"> تنتظرك</span>
    </span>
  )
}

/** ما ينتظر المستخدم في صندوق الوارد. صفحة الخادم الأولى خمسون. */
function InboxCount() {
  const { data } = useInboxCount(useConnectionState() === "online")
  return <NavCount count={data?.count} more={data?.more} />
}

/** ما ينتظر تأكيد المستخدم. */
function ConfirmationsCount() {
  const { data } = useConfirmationsCount(useConnectionState() === "online")
  return <NavCount count={data} />
}

/** البند المفتوح يُرى في قائمة أطول من الشاشة. تُمرَّر القائمة وحدها، ولا تتحرك إن كان ظاهراً. */
function useActiveInView(current: string | null) {
  const ref = React.useRef<HTMLDivElement>(null)
  React.useEffect(() => {
    const list = ref.current
    const link = list?.querySelector('[aria-current="page"]')
    if (!list || !link) return
    const item = link.getBoundingClientRect()
    const view = list.getBoundingClientRect()
    if (item.top >= view.top && item.bottom <= view.bottom) return
    list.scrollTop += item.top - view.top - (view.height - item.height) / 2
  }, [current])
  return ref
}

function useLogout() {
  const queryClient = useQueryClient()
  return useWriteMutation({
    mutationFn: authApi.logout,
    onSettled: () => {
      // عند الخروج تُفرَّغ ذاكرة الاستعلامات، ولا شيء آخر حُفظ (ARCHITECTURE 12.1).
      queryClient.clear()
      // تحميل كامل لا انتقال داخلي: لا يبقى في الصفحة شيء من الجلسة السابقة.
      // eslint-disable-next-line @next/next/no-location-assign-relative-destination
      window.location.assign("/login/")
    },
  })
}

function Sidebar({ me, onNavigate }: { me: Me; onNavigate?: () => void }) {
  const current = activeHref(me, usePathname())
  const list = useActiveInView(current)
  const logout = useLogout()
  const offline = useConnectionState() !== "online"

  return (
    <nav
      aria-label="القائمة الرئيسية"
      className="flex h-full w-sidebar flex-col bg-sidebar safe-bottom text-sidebar-text"
    >
      <div className="flex items-start gap-3 px-5 py-5">
        <OrgLogo src={me.org.logo} />
        <div className="flex min-w-0 flex-1 flex-col gap-1">
          {me.org.name ? (
            <>
              <span className="font-display text-md font-bold">{me.org.name}</span>
              <span className="text-sm text-sidebar-muted">النظام المالي</span>
            </>
          ) : (
            <span className="font-display text-md font-bold">النظام المالي</span>
          )}
          {/* لا يسعها الشريط العلوي على الهاتف مع اسم الصفحة. */}
          <span className="flex items-center gap-2 text-sm text-sidebar-muted md:hidden">
            السنة <YearText me={me} />
          </span>
        </div>
      </div>
      <div className="mx-5 h-px bg-sidebar-divider" />
      <div ref={list} className="flex-1 overflow-y-auto px-3 py-4">
        {me.nav.map((group) => (
          <div key={group.key} className="mb-4">
            <p className="px-3 pb-2 text-sm font-semibold text-sidebar-muted">{group.label}</p>
            <ul className="flex flex-col gap-1">
              {group.items.map((item) => {
                const Icon = navIcon(item.icon)
                const active = item.href === current
                return (
                  <li key={item.key}>
                    <Link
                      href={item.href}
                      onClick={(event) => {
                        onNavigate?.()
                        // تحديث منتظر يُفعَّل عند الانتقال إن لم يكن نموذج فيه تغيير (R70).
                        if (activateUpdate(item.href)) event.preventDefault()
                      }}
                      aria-current={active ? "page" : undefined}
                      className={cn(
                        "flex h-control items-center gap-3 rounded-md px-3 text-sm transition-colors duration-hover",
                        active
                          ? "bg-sidebar-active font-bold text-sidebar-active-text"
                          : "hover:bg-sidebar-hover"
                      )}
                    >
                      <Icon
                        aria-hidden="true"
                        className={cn("size-icon shrink-0", active && "text-primary")}
                        strokeWidth={1.8}
                      />
                      <span>{item.label}</span>
                      {item.key === "inbox" ? <InboxCount /> : null}
                      {item.key === "confirmations" ? <ConfirmationsCount /> : null}
                    </Link>
                  </li>
                )
              })}
            </ul>
          </div>
        ))}
      </div>
      <div className="m-3 flex items-center gap-3 rounded-md bg-sidebar-raised p-3">
        <span className="inline-flex size-control shrink-0 items-center justify-center rounded-pill bg-sidebar-hover">
          <UserIcon aria-hidden="true" className="size-icon" strokeWidth={1.8} />
        </span>
        <Link
          href="/account/"
          onClick={onNavigate}
          aria-label={`حسابي: ${me.user.full_name}`}
          className="flex min-w-0 flex-1 flex-col rounded-sm hover:underline"
        >
          <span className="truncate text-sm font-semibold">{me.user.full_name}</span>
          <span className="truncate text-sm text-sidebar-muted">
            {me.user.role_label ?? "بلا دور"}
            {me.user.is_deputy ? " (نائب)" : ""}
          </span>
        </Link>
        <button
          type="button"
          aria-label="تسجيل الخروج"
          disabled={offline || logout.isPending}
          onClick={() => logout.mutate(undefined)}
          className="inline-flex size-control items-center justify-center rounded-md text-sidebar-muted hover:bg-sidebar-hover hover:text-sidebar-text disabled:cursor-not-allowed disabled:opacity-50"
        >
          <LogOutIcon aria-hidden="true" className="size-icon rtl:-scale-x-100" strokeWidth={1.8} />
        </button>
      </div>
    </nav>
  )
}

function Breadcrumb({ me }: { me: Me }) {
  const href = activeHref(me, usePathname())
  const title = useCurrentPageTitle()
  const current = me.nav
    .flatMap((group) => group.items.map((item) => ({ group, item })))
    .find(({ item }) => item.href === href)
  return (
    <nav aria-label="مسار الموقع" className="flex min-w-0 items-center gap-2 text-sm">
      {current ? (
        <>
          <span className="hidden shrink-0 text-text-secondary md:inline">
            {current.group.label}
          </span>
          <CrumbArrow />
          <span className="truncate font-bold">{current.item.label}</span>
        </>
      ) : title ? (
        // صفحة ليست في القائمة (حسابي مثلاً): باسمها، ومنها طريق إلى اللوحة.
        <>
          <Link href="/" className="hidden shrink-0 text-text-secondary hover:underline md:inline">
            لوحة التحكم
          </Link>
          <CrumbArrow />
          <span className="truncate font-bold">{title}</span>
        </>
      ) : (
        <Link href="/" className="font-bold">
          لوحة التحكم
        </Link>
      )}
    </nav>
  )
}

function CrumbArrow() {
  return (
    <ChevronLeftIcon
      aria-hidden="true"
      className="hidden size-icon-inline shrink-0 text-text-muted md:block"
    />
  )
}

const YEAR_STATUS = {
  OPEN: { label: "مفتوحة", dot: "bg-success-strong" },
  SOFT_CLOSED: { label: "مقفلة مبدئياً", dot: "bg-warning-strong" },
  CLOSED: { label: "مقفلة نهائياً", dot: "bg-text-muted" },
} as const

/** السنة وحالتها. النقطة زينة بجانب النص، ولا تُرى على كحلي القائمة. */
function YearText({ me, dot = false }: { me: Me; dot?: boolean }) {
  // سنة اليوم إن كانت مفتوحة، وإلا أقدم سنة مفتوحة.
  const year =
    me.open_years.find((open) => me.today.startsWith(`${open.year}-`)) ?? me.open_years[0]
  if (!year) return <span>لا سنة مالية مفتوحة</span>
  return (
    <>
      <Code>{year.year}</Code>
      {dot ? (
        <span
          aria-hidden="true"
          className={cn("size-2 rounded-pill", YEAR_STATUS[year.status].dot)}
        />
      ) : null}
      <span>{YEAR_STATUS[year.status].label}</span>
    </>
  )
}

/** DESIGN_SYSTEM 6.2. شاشات الموازنة تختار سنتها في رأسها، وتبقى في رابطها. */
function YearBox({ me }: { me: Me }) {
  return (
    <span className="hidden h-control items-center gap-2 rounded-md border border-border px-3 text-sm text-text-secondary md:inline-flex">
      <CalendarIcon aria-hidden="true" className="size-icon" strokeWidth={1.8} />
      <YearText me={me} dot />
    </span>
  )
}

function ThemeButton() {
  const queryClient = useQueryClient()
  const theme = React.useSyncExternalStore(subscribeTheme, currentTheme, () => "light" as const)
  const offline = useConnectionState() !== "online"
  const save = useWriteMutation({
    mutationFn: (value: UiTheme) => authApi.setTheme(value),
    onSuccess: (data) => {
      queryClient.setQueryData<Me>(queryKeys.me, (me) =>
        me ? { ...me, ui_theme: data.ui_theme } : me
      )
    },
  })
  const next: UiTheme = theme === "dark" ? "LIGHT" : "DARK"
  return (
    <button
      type="button"
      className={iconButton}
      aria-label={theme === "dark" ? "الوضع الفاتح" : "الوضع الداكن"}
      disabled={offline || save.isPending}
      onClick={() => {
        applyTheme(next)
        save.mutate(next)
      }}
    >
      {theme === "dark" ? (
        <SunIcon aria-hidden="true" className="size-icon" strokeWidth={1.8} />
      ) : (
        <MoonIcon aria-hidden="true" className="size-icon" strokeWidth={1.8} />
      )}
    </button>
  )
}

function NotificationsButton({ me }: { me: Me }) {
  const online = useConnectionState() === "online"
  const notifications = useNotifications(online)
  const { data } = notifications
  const unread = data?.unread ?? me.unread_notifications
  const queryClient = useQueryClient()
  const [open, setOpen] = React.useState(false)
  useTitleCount(unread)
  React.useEffect(() => {
    void dropForeignPush().catch(() => undefined)
  }, [])
  const markRead = useWriteMutation({
    mutationFn: (id: number) => authApi.markRead([id]),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: queryKeys.notifications }),
  })
  const markAll = useWriteMutation({
    mutationFn: (upTo: number) => authApi.markAllRead(upTo),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: queryKeys.notifications }),
  })
  const newest = data?.items[0]?.id
  return (
    <Dialog
      open={open}
      onOpenChange={(open) => {
        setOpen(open)
        // القائمة تُقرأ من الخادم عند فتحها، لا من آخر سؤال دوري.
        if (open) void notifications.refetch()
      }}
    >
      <DialogTrigger
        className={cn(iconButton, unread > 0 && "w-auto gap-1 px-2")}
        aria-label={unread > 0 ? `الإشعارات، ${formatCount(unread)} جديدة` : "الإشعارات"}
      >
        <BellIcon aria-hidden="true" className="size-icon" strokeWidth={1.8} />
        {unread > 0 ? (
          <span
            aria-hidden="true"
            className="rounded-pill bg-danger-strong px-2 text-sm font-bold text-on-primary"
          >
            {unread > 99 ? "99+" : formatCount(unread)}
          </span>
        ) : null}
      </DialogTrigger>
      <DialogContent title="الإشعارات">
        <PushControl />
        {unread > 0 && newest !== undefined ? (
          <Button
            variant="quiet"
            className="self-start"
            disabled={!online}
            loading={markAll.isPending}
            onClick={() => markAll.mutate(newest)}
          >
            تعليم الكل مقروءاً
          </Button>
        ) : null}
        {data && data.items.length > 0 ? (
          <ul className="flex flex-col divide-y divide-border">
            {data.items.map((item) => (
              <li key={item.id} className="py-3">
                {item.link?.startsWith("/") ? (
                  <Link
                    href={item.link}
                    className={cn(
                      "text-sm underline-offset-2 hover:underline",
                      !item.read_at && "font-bold"
                    )}
                    onClick={() => {
                      setOpen(false)
                      if (online && !item.read_at) markRead.mutate(item.id)
                    }}
                  >
                    {item.title}
                  </Link>
                ) : (
                  <p className={cn("text-sm", !item.read_at && "font-bold")}>{item.title}</p>
                )}
                {item.body ? <p className="text-sm text-text-secondary">{item.body}</p> : null}
                <p className="text-sm text-text-muted">
                  <DateTimeText value={item.created_at} />
                </p>
              </li>
            ))}
          </ul>
        ) : (
          <EmptyState title="لا إشعارات">
            ستظهر هنا السندات التي تنتظرك ونتائج ما أرسلته.
          </EmptyState>
        )}
      </DialogContent>
    </Dialog>
  )
}

function Topbar({ me }: { me: Me }) {
  return (
    <header className="flex h-topbar shrink-0 items-center justify-between gap-4 border-b border-border bg-surface-bar px-content-x print:hidden">
      <div className="flex min-w-0 items-center gap-2">
        <MenuDrawer triggerClassName={cn(iconButton, "xl:hidden")}>
          {(close) => <Sidebar me={me} onNavigate={close} />}
        </MenuDrawer>
        <Breadcrumb me={me} />
      </div>
      <div className="flex shrink-0 items-center gap-2">
        <YearBox me={me} />
        <ThemeButton />
        <NotificationsButton me={me} />
      </div>
    </header>
  )
}

/**
 * حالة الإنابة تحت الشريط العلوي (R34): النائب يعرف بمن ينوب وإلى متى، والأصيل يعرف أن توقيعه
 * معطَّل وأين ينهي الإنابة، والنائب الخامل يعرف لماذا لا ينفّذ.
 */
function DelegationBar({ me }: { me: Me }) {
  const bar = "flex min-h-control flex-wrap items-center gap-3 px-content-x py-1 text-sm"
  if (me.delegation?.side === "DEPUTY") {
    return (
      <div role="status" className={cn(bar, "bg-info-soft text-info-strong")}>
        <p className="flex-1">
          تنوب عن {me.delegation.counterpart} حتى <DateText value={me.delegation.end_date} />. كل
          إجراء تنفّذه يُسجَّل بالإنابة.
        </p>
      </div>
    )
  }
  if (me.delegation?.side === "PRINCIPAL") {
    return (
      <div role="status" className={cn(bar, "bg-warning-soft text-warning-strong")}>
        <p className="flex-1">
          توقيعك معطَّل: ينوب عنك {me.delegation.counterpart} حتى{" "}
          <DateText value={me.delegation.end_date} />. أنهِ الإنابة ليعود توقيعك.
        </p>
        <Link href="/delegations/" className="font-bold underline underline-offset-2">
          الإنابة
        </Link>
      </div>
    )
  }
  if (me.user.is_deputy && me.user.role && !me.acting_role) {
    return (
      <div role="status" className={cn(bar, "bg-neutral-soft text-neutral-strong")}>
        <p className="flex-1">حساب نائب خامل: لا ينفّذ إجراءً إلا ضمن إنابة مفعَّلة في تاريخ اليوم.</p>
      </div>
    )
  }
  return null
}

/**
 * كلمة مرور مؤقتة من مدير النظام: لا شيء يُفتح قبل تغييرها، والخادم يرفض ما عداه. خطوة من خطوات
 * الدخول (القالب ز) لا صفحة من صفحات النظام: قائمة جانبية لا يُفتح منها شيء تشغل مكانها بلا نفع.
 */
function PasswordGate({ me }: { me: Me }) {
  const logout = useLogout()
  const offline = useConnectionState() !== "online"
  usePageTitle("غيّر كلمة المرور المؤقتة")
  return (
    <div className="flex min-h-dvh flex-col bg-bg text-text">
      <StatusBars />
      <main className="flex flex-1 flex-col items-center justify-center gap-4 p-6">
        <section className="grid w-login max-w-full gap-6 rounded-lg bg-surface p-8 shadow-card md:w-link md:grid-cols-2 md:gap-8 dark:border dark:border-card-border dark:shadow-none">
          <div className="flex flex-col gap-5">
            <div className="flex items-center gap-3">
              {me.org.logo ? (
                <OrgLogo src={me.org.logo} />
              ) : (
                // eslint-disable-next-line @next/next/no-img-element -- تصدير ثابت بلا تحسين صور
                <img src="/icons/icon.svg" alt="" className="size-logo-bar rounded-md" />
              )}
              <p className="flex min-w-0 flex-col">
                <span className="font-display text-md font-bold">
                  {me.org.name || "النظام المالي"}
                </span>
                <span className="text-sm text-text-secondary">{me.user.full_name}</span>
              </p>
            </div>
            <div className="flex flex-col gap-2">
              <h1 className="font-display text-xl font-bold">غيّر كلمة المرور المؤقتة</h1>
              <p className="text-base text-text-secondary">
                كلمة مرورك الحالية وضعها مدير النظام. اختر كلمة تعرفها وحدك للمتابعة.
              </p>
            </div>
            <ul className="flex flex-col gap-2 text-sm text-text-secondary">
              {[
                "لا تشارك كلمتك مع أحد: كل إجراء يُسجَّل باسمك.",
                "بعد تغييرها تُفتح شاشاتك مباشرة.",
                "إن نسيتها لاحقاً فمدير النظام يضع لك كلمة مؤقتة جديدة.",
              ].map((line) => (
                <li key={line} className="flex items-start gap-2">
                  <CheckIcon
                    aria-hidden="true"
                    className="mt-1 size-icon-inline shrink-0 text-primary-strong"
                    strokeWidth={1.8}
                  />
                  {line}
                </li>
              ))}
            </ul>
          </div>
          <PasswordForm />
        </section>
        <Button
          variant="quiet"
          disabled={offline}
          loading={logout.isPending}
          onClick={() => logout.mutate(undefined)}
        >
          تسجيل الخروج
        </Button>
      </main>
    </div>
  )
}

function ShellSkeleton() {
  return (
    <div className="flex min-h-dvh bg-bg" aria-busy="true">
      <div className="hidden w-sidebar bg-sidebar xl:block" />
      <div className="flex flex-1 flex-col">
        <div className="h-topbar border-b border-border bg-surface-bar" />
        <div className="flex flex-col gap-4 p-content-x">
          <Skeleton className="h-control w-side" />
          <Skeleton className="h-side w-full" />
        </div>
      </div>
    </div>
  )
}

/**
 * وزن الخط من حساب المستخدم (السؤال 265). لا يُحفظ في الجهاز، ويُزال عند الخروج من الهيكل:
 * جهاز مشترك لا يحمل اختيار مستخدم إلى شاشة الدخول ولا إلى من بعده.
 */
function useAccountWeight(weight: UiWeight | undefined) {
  React.useLayoutEffect(() => {
    if (!weight || weight === "NORMAL") return
    const root = document.documentElement
    root.dataset.weight = weight.toLowerCase()
    return () => {
      delete root.dataset.weight
    }
  }, [weight])
}

/**
 * الهيكل العام (DESIGN_SYSTEM 6): شريط جانبي 248 وشريط علوي 60.
 * عند التحميل يطلب /api/auth/me/: 401 يحوّل إلى الدخول، وخطأ الشبكة يعرض صفحة الانقطاع.
 */
export function AppShell({ children }: { children: React.ReactNode }) {
  const me = useMe()
  const main = React.useRef<HTMLElement>(null)

  React.useEffect(() => {
    // قبل أن تُعرض الصفحة. بعدها يتولى SessionGate انتهاء الجلسة.
    if (!me.data && me.error && isUnauthenticated(me.error)) toLogin()
  }, [me.data, me.error])

  React.useEffect(() => {
    if (me.data) applyTheme(me.data.ui_theme)
  }, [me.data])

  useAccountWeight(me.data?.ui_weight)

  if (!me.data) {
    if (me.error instanceof ConnectionLostError) {
      return (
        <OfflineState
          onRetry={() => {
            retryNow()
            void me.refetch()
          }}
        />
      )
    }
    return <ShellSkeleton />
  }

  if (me.data.user.must_change_password) {
    return (
      <MeContext.Provider value={me.data}>
        <PasswordGate me={me.data} />
        <SessionGate username={me.data.user.username} />
      </MeContext.Provider>
    )
  }

  return (
    <MeContext.Provider value={me.data}>
      <div className="flex min-h-dvh bg-bg text-text print:block">
        {/* أول ما يصله Tab: القائمة نحو ثلاثين رابطاً قبل المحتوى. */}
        <a
          href="#content"
          className="sr-only focus:not-sr-only focus:fixed focus:start-4 focus:top-2 focus:z-50 focus:flex focus:h-control focus:items-center focus:rounded-md focus:bg-primary focus:px-4 focus:text-sm focus:font-bold focus:text-on-primary print:hidden"
          onClick={(event) => {
            // التركيز ينتقل ولا يتغير الرابط: بعض الشاشات تقرأ حالتها منه.
            event.preventDefault()
            main.current?.focus()
          }}
        >
          انتقل إلى المحتوى
        </a>
        <div className="sticky top-0 hidden h-dvh shrink-0 xl:block print:hidden">
          <Sidebar me={me.data} />
        </div>
        <div className="flex min-w-0 flex-1 flex-col">
          <Topbar me={me.data} />
          <div className="print:hidden">
            <StatusBars />
            <DelegationBar me={me.data} />
          </div>
          <main
            ref={main}
            id="content"
            tabIndex={-1}
            className="mx-auto w-full max-w-content-max flex-1 px-content-x py-content-y outline-none print:p-0"
          >
            {children}
          </main>
        </div>
      </div>
      <SessionGate username={me.data.user.username} />
      <React.Suspense>
        <LeaveGuard />
      </React.Suspense>
    </MeContext.Provider>
  )
}
