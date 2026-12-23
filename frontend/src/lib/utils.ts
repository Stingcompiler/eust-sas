/**
 * يجمع أسماء الأصناف. لا دمج ذكياً: أسماء رموزنا (text-muted, text-md) يخلطها مدمج
 * Tailwind الافتراضي بين اللون والحجم، فالمكوّن لا يعتمد على إسقاط صنف بآخر.
 */
export function cn(...parts: Array<string | false | null | undefined>): string {
  return parts.filter(Boolean).join(" ")
}
