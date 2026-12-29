"use client"

import * as React from "react"
import Link from "next/link"
import { useQueryClient } from "@tanstack/react-query"

import { queryKeys } from "@/api/auth"
import { PageHeader } from "@/components/page"
import { buttonClass } from "@/components/ui/button"
import { Card } from "@/components/ui/card"

/**
 * صفحة ليست في قائمة المستخدم فُتحت بعنوانها. لا يُطلب من بياناتها شيء. والقائمة تُقرأ من جديد مرة:
 * من مُنح الصلاحية والصفحة مفتوحة تظهر له شاشته دون إعادة تحميل.
 */
export function NoAccess() {
  const queryClient = useQueryClient()
  React.useEffect(() => {
    void queryClient.invalidateQueries({ queryKey: queryKeys.me })
  }, [queryClient])
  return (
    <>
      <PageHeader title="لا صلاحية لهذه الصفحة" />
      <Card>
        <div className="flex flex-col items-start gap-4">
          <p className="text-base text-text-secondary">
            هذه الصفحة ليست من صلاحيات حسابك. إن كنت تحتاجها في عملك فاطلبها من مدير النظام.
          </p>
          <Link href="/" className={buttonClass("primary")}>
            العودة إلى لوحة التحكم
          </Link>
        </div>
      </Card>
    </>
  )
}
