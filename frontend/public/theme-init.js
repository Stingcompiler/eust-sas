// يطبّق الوضع قبل أول رسم، فلا تومض الصفحة بالوضع الآخر (DESIGN_SYSTEM 10).
// ملف خارجي لا نص مضمَّن، لأن سياسة المحتوى لا تسمح بنص مضمَّن غير مُبصَم.
// يقرأ مفتاح التخزين الوحيد المسموح (lib/storage.ts: ui-theme) ولا يكتب شيئاً.
;(function () {
  var preference = null
  try {
    preference = window.localStorage.getItem("ui-theme")
  } catch {
    preference = null
  }
  var dark =
    preference === "DARK" ||
    (preference !== "LIGHT" && window.matchMedia("(prefers-color-scheme: dark)").matches)
  var root = document.documentElement
  root.setAttribute("data-theme", dark ? "dark" : "light")
})()
