import { beforeEach, describe, expect, it, vi } from "vitest"

import { activateUpdate, hasDirtyForm, setFormDirty, setWaitingWorker } from "@/lib/pwa/update"

describe("التحديث (R70)", () => {
  const postMessage = vi.fn()
  beforeEach(() => {
    postMessage.mockReset()
    setFormDirty("voucher", false)
    vi.stubGlobal("navigator", { serviceWorker: { addEventListener: vi.fn() } })
    setWaitingWorker({ postMessage } as unknown as ServiceWorker)
  })

  it("test_R70_waiting_worker_is_not_activated_over_a_dirty_form", () => {
    setFormDirty("voucher", true)
    expect(hasDirtyForm()).toBe(true)
    expect(activateUpdate("/vouchers/")).toBe(false)
    expect(postMessage).not.toHaveBeenCalled()
  })

  it("test_R70_navigation_without_changes_activates_waiting_worker", () => {
    expect(activateUpdate("/vouchers/")).toBe(true)
    expect(postMessage).toHaveBeenCalledWith({ type: "SKIP_WAITING" })
  })

  it("test_R70_login_screen_activates_even_with_registered_forms", () => {
    setFormDirty("voucher", true)
    expect(activateUpdate(undefined, { force: true })).toBe(true)
  })

  it("does nothing without a waiting worker", () => {
    setWaitingWorker(null)
    expect(activateUpdate("/")).toBe(false)
  })
})
