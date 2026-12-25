"""أيقونة التطبيق المثبَّت من شعار المؤسسة (D8، السؤال 273): الشعار ترويسة ورقة بيضاء على الكحلي.

تُرسم عند الطلب من ملف الشعار نفسه ولا تُخزَّن. بلا شعار، أو بملف لا يُقرأ، يعطي nginx الأيقونة
الافتراضية من `design/pwa/`.
"""

import io
from functools import lru_cache

from django.conf import settings
from PIL import Image, ImageChops, ImageDraw

from core import attachments

# الألوان نسخة من design/tokens.css، فالخلفية لا تراه في صورتها. يطابقهما اختبار.
SIDEBAR_BG = "#1F2B47"
PRIMARY = "#2D64A7"
BG = "#F7F8FA"

# اسم الملف في /icons/ ← (الضلع، زوايا مدوّرة). ما سوى "any" يملأ المربع: النظام يقصّه بنفسه.
KINDS = {
    "icon-192": (192, True),
    "icon-512": (512, True),
    "icon-maskable-512": (512, False),
    "apple-touch-icon": (180, False),
}

# شبكة الرسم 512. الورقة كلها داخل الدائرة الآمنة للأيقونة القابلة للقص (نصف قطرها 205).
_GRID = 512
_CORNER = 112
_PAGE = (102, 86, 410, 426)
_PAGE_RADIUS = 104
_LOGO_BOX = (128, 100, 384, 350)
_BAR = (159, 366, 353, 392)
_OVERSAMPLE = 4
_MAX_PIXELS = 4096 * 4096
_WHITE_NOISE = 16
_SHRINK = (1, 0.95, 0.9, 0.85, 0.8)


def _logo(content: bytes) -> Image.Image:
    """الشعار على أبيض بلا الهوامش الفارغة حوله، فيتوسط الورقة أياً كان ملفه."""
    source = Image.open(io.BytesIO(content), formats=["PNG", "JPEG"])
    if source.width * source.height > _MAX_PIXELS:
        raise ValueError("logo too large")
    rgba = source.convert("RGBA")
    flat = Image.new("RGBA", rgba.size, "white")
    flat.alpha_composite(rgba)
    logo = flat.convert("RGB")
    box = _ink(logo).getbbox()
    return logo.crop(box) if box else logo


def _ink(image: Image.Image) -> Image.Image:
    """ما ليس أبيض."""
    white = Image.new("RGB", image.size, "white")
    gray = ImageChops.difference(image, white).convert("L")
    return gray.point(lambda value: 255 if value > _WHITE_NOISE else 0)


def _place(logo: Image.Image, box: tuple[int, ...], page: Image.Image) -> Image.Image:
    """الشعار في وسط ترويسة الورقة. يصغر قليلاً إن كانت زوايا الورقة ستقص من رسمه."""
    left, top, right, bottom = box
    fit = min((right - left) / logo.width, (bottom - top) / logo.height)
    outside = ImageChops.invert(page)
    for shrink in _SHRINK:
        size = (
            max(1, round(logo.width * fit * shrink)),
            max(1, round(logo.height * fit * shrink)),
        )
        sheet = Image.new("RGB", page.size, "white")
        at = ((left + right - size[0]) // 2, (top + bottom - size[1]) // 2)
        sheet.paste(logo.resize(size, Image.Resampling.LANCZOS), at)
        if ImageChops.multiply(_ink(sheet), outside).getbbox() is None:
            break
    return sheet


def _draw(content: bytes, size: int, rounded: bool) -> bytes:
    logo = _logo(content)
    side = _GRID * _OVERSAMPLE

    def scaled(box: tuple[int, ...]) -> tuple[int, ...]:
        return tuple(value * _OVERSAMPLE for value in box)

    page = Image.new("L", (side, side), 0)
    ImageDraw.Draw(page).rounded_rectangle(scaled(_PAGE), _PAGE_RADIUS * _OVERSAMPLE, fill=255)
    sheet = _place(logo, scaled(_LOGO_BOX), page)
    bar = scaled(_BAR)
    ImageDraw.Draw(sheet).rounded_rectangle(bar, (bar[3] - bar[1]) // 2, fill=PRIMARY)
    canvas = Image.new("RGBA", (side, side), SIDEBAR_BG)
    canvas.paste(sheet, (0, 0), page)
    if rounded:
        mask = Image.new("L", canvas.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle(
            (0, 0, side - 1, side - 1), _CORNER * _OVERSAMPLE, fill=255
        )
        canvas.putalpha(mask)
    else:
        canvas = canvas.convert("RGB")
    out = io.BytesIO()
    canvas.resize((size, size), Image.Resampling.LANCZOS).save(out, "PNG", optimize=True)
    return out.getvalue()


@lru_cache(maxsize=8)
def render(sha: str, kind: str) -> bytes | None:
    """ملف PNG، أو None حين لا يُقرأ الشعار."""
    size, rounded = KINDS[kind]
    try:
        return _draw(attachments.path_for(sha).read_bytes(), size, rounded)
    except OSError, ValueError, SyntaxError, Image.DecompressionBombError:
        return None


def manifest(sha: str) -> dict:
    """ملف التعريف نفسه الذي يبنيه `manifest.webmanifest/route.ts`، بأيقونات الشعار.

    البصمة في الرابط: المتصفح يعرف بها أن الأيقونة تغيّرت.
    """

    def icon(kind: str, purpose: str) -> dict:
        size = KINDS[kind][0]
        return {
            "src": f"/icons/{kind}.png?v={sha[:12]}",
            "sizes": f"{size}x{size}",
            "type": "image/png",
            "purpose": purpose,
        }

    return {
        "id": "/",
        "start_url": "/",
        "scope": "/",
        "name": settings.PWA_NAME,
        "short_name": settings.PWA_SHORT_NAME,
        "lang": "ar",
        "dir": "rtl",
        "display": "standalone",
        "theme_color": BG,
        "background_color": BG,
        "icons": [
            icon("icon-192", "any"),
            icon("icon-512", "any"),
            icon("icon-maskable-512", "maskable"),
        ],
    }
