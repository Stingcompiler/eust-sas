"use client"

import * as React from "react"

import { useStaff } from "@/api/payroll"
import { Combobox, type Option } from "@/components/ui/combobox"

/** موظف من سجل الموظفين النشطين. القيمة رقم الموظف، أو رقم مستفيده في السندات. */
export function StaffPicker({
  by,
  ...props
}: {
  by: "employee" | "payee"
  id?: string
  value: Option | null
  onChange: (value: Option | null) => void
  onUnresolved?: (text: string) => void
  "aria-label"?: string
  "aria-invalid"?: boolean
  "aria-describedby"?: string
}) {
  const staff = useStaff()
  const options = (staff.data ?? []).map((row) => ({
    id: by === "payee" ? row.payee : row.id,
    name: row.name,
    note: row.staff_no,
  }))
  return (
    <Combobox
      {...props}
      options={options}
      loading={staff.isPending}
      placeholder="اسم الموظف"
      empty="لا موظف نشط بهذا الاسم. الموظفون يسجّلهم معدّ الرواتب."
    />
  )
}
