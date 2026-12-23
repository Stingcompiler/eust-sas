/**
 * رابط التثبيت تحت كرت الدخول (DESIGN_SYSTEM 16.1).
 * يظهر حين يتيح المتصفح التثبيت، ويختفي في التطبيق المثبَّت. على أجهزة Apple لا حدث تثبيت،
 * فيُعرض شرح الخطوتين.
 */
import * as React from "react"

type InstallPromptEvent = Event & { prompt: () => Promise<void> }

export type InstallMode = "none" | "prompt" | "apple"

export function isStandalone(): boolean {
  const nav = navigator as Navigator & { standalone?: boolean }
  return window.matchMedia("(display-mode: standalone)").matches || nav.standalone === true
}

export function isAppleMobile(): boolean {
  const ua = navigator.userAgent
  const touchMac = ua.includes("Macintosh") && navigator.maxTouchPoints > 1
  return /iPhone|iPad|iPod/.test(ua) || touchMac
}

export function useInstall(): { mode: InstallMode; install: () => void } {
  const [mode, setMode] = React.useState<InstallMode>("none")
  const promptRef = React.useRef<InstallPromptEvent | null>(null)

  React.useEffect(() => {
    if (isStandalone()) return
    // يُحدَّد بعد التركيب لأنه يعتمد على المتصفح، والصفحة مولَّدة ثابتة.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    if (isAppleMobile()) setMode("apple")
    const onPrompt = (event: Event) => {
      event.preventDefault()
      promptRef.current = event as InstallPromptEvent
      setMode("prompt")
    }
    const onInstalled = () => setMode("none")
    window.addEventListener("beforeinstallprompt", onPrompt)
    window.addEventListener("appinstalled", onInstalled)
    return () => {
      window.removeEventListener("beforeinstallprompt", onPrompt)
      window.removeEventListener("appinstalled", onInstalled)
    }
  }, [])

  const install = React.useCallback(() => {
    const event = promptRef.current
    if (!event) return
    promptRef.current = null
    void event.prompt().finally(() => setMode("none"))
  }, [])

  return { mode, install }
}
