import { errorMessage } from "@/api/client"
import { Button } from "@/components/ui/button"
import { InlineMessage, Skeleton } from "@/components/ui/feedback"

/** حالتا التحميل والخطأ لاستعلام واحد (DESIGN_SYSTEM 7.4). تُعرض حتى تصل بياناته. */
export function QueryState({ query }: { query: { error: unknown; refetch: () => unknown } }) {
  if (query.error) {
    return (
      <div className="flex flex-col items-start gap-3">
        <InlineMessage tone="danger">{errorMessage(query.error)}</InlineMessage>
        <Button variant="secondary" onClick={() => void query.refetch()}>
          إعادة المحاولة
        </Button>
      </div>
    )
  }
  return (
    <div className="flex flex-col gap-2" aria-busy="true">
      <Skeleton className="h-row w-full" />
      <Skeleton className="h-row w-full" />
      <Skeleton className="h-row w-full" />
    </div>
  )
}
