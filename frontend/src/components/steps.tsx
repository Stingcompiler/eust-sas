import { cn } from "@/lib/utils"

export type StepState = "done" | "current" | "pending"

/** مؤشر الخطوات (القالب هـ): خانة لكل خطوة بخط علوي، منجزة أو حالية أو منتظرة. صف واحد، وعلى الهاتف خانتان في الصف. */
export function Steps({ steps }: { steps: { label: string; hint: string; state: StepState }[] }) {
  return (
    <ol className="mb-6 grid grid-cols-2 gap-3 md:flex">
      {steps.map((step) => (
        <li
          key={step.label}
          aria-current={step.state === "current" ? "step" : undefined}
          className="flex flex-1 flex-col gap-1"
        >
          <span
            aria-hidden="true"
            className={cn(
              "h-bar rounded-pill",
              step.state === "done" && "bg-bar-actual",
              step.state === "current" && "bg-primary",
              step.state === "pending" && "bg-border-strong"
            )}
          />
          <span className="text-sm font-bold">{step.label}</span>
          <span className="text-sm text-text-muted">
            {step.state === "done" ? "أُنجزت" : step.hint}
          </span>
        </li>
      ))}
    </ol>
  )
}
