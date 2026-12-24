/** أكبر ضلع للشعار بعد تصغيره: يكفي الشاشة والمطبوع، ويبقى ملفه صغيراً. */
const MAX_SIDE = 512

export class LogoUnreadable extends Error {}

/**
 * الشعار PNG بضلع لا يتجاوز 512، يُصغَّر في المتصفح قبل رفعه. صورة من الهاتف تصير صغيرة،
 * ولا يخرج معها ما يحمله ملفها من بيانات الموقع والجهاز.
 */
export async function prepareLogo(file: File): Promise<File> {
  let image: ImageBitmap
  try {
    image = await createImageBitmap(file)
  } catch {
    throw new LogoUnreadable("تعذّرت قراءة الصورة. ارفع صورة PNG أو JPEG.")
  }
  const scale = Math.min(1, MAX_SIDE / Math.max(image.width, image.height))
  const canvas = document.createElement("canvas")
  canvas.width = Math.max(1, Math.round(image.width * scale))
  canvas.height = Math.max(1, Math.round(image.height * scale))
  canvas.getContext("2d")?.drawImage(image, 0, 0, canvas.width, canvas.height)
  image.close()
  const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, "image/png"))
  if (!blob) throw new LogoUnreadable("تعذّرت قراءة الصورة. ارفع صورة PNG أو JPEG.")
  return new File([blob], "logo.png", { type: "image/png" })
}
