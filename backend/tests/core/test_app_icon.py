"""أيقونة التطبيق من شعار المؤسسة (D8، السؤال 273)."""

import io
import re
from pathlib import Path

import pytest
from django.conf import settings
from django.test import Client
from PIL import Image, ImageDraw

from core import app_icon
from core.roles import Role
from tests.core.test_org_logo import PNG, send
from tests.factories import UserFactory, client_for

pytestmark = pytest.mark.django_db

RED = (200, 16, 46)


def round_logo(size=(300, 400), box=(40, 30, 200, 190)) -> bytes:
    """دائرة حمراء في طرف ورقة شفافة: هوامشها لا يجوز أن تزيحها عن الوسط."""
    image = Image.new("RGBA", size, (0, 0, 0, 0))
    ImageDraw.Draw(image).ellipse(box, fill=RED)
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


@pytest.fixture
def admin(db):
    return client_for(UserFactory(username="admin", role=Role.SYS_ADMIN))


def icon(kind: str) -> Image.Image:
    response = Client().get(f"/api/org/icon/{kind}/")
    assert response.status_code == 200
    assert response["Content-Type"] == "image/png"
    return Image.open(io.BytesIO(response.content))


def test_without_a_logo_the_default_files_are_served():
    visitor = Client()
    assert visitor.get("/api/org/manifest/").status_code == 404
    assert visitor.get("/api/org/icon/icon-512/").status_code == 404


def test_the_logo_becomes_the_app_icon_in_every_size(admin):
    url = send(admin, round_logo()).json()["logo"]
    for kind, (size, rounded) in app_icon.KINDS.items():
        image = icon(kind)
        assert image.size == (size, size)
        pixels = image.convert("RGBA")
        assert pixels.getpixel((0, 0))[3] == (0 if rounded else 255)
        # الدائرة في وسط الورقة رغم هوامش ملفها، والشريط تحتها، والكحلي حولها.
        assert pixels.getpixel((size // 2, round(size * 0.44)))[:3] == RED
        assert pixels.getpixel((size // 2, round(size * 0.74)))[:3] == (0x2D, 0x64, 0xA7)
        assert pixels.getpixel((size // 2, round(size * 0.05)))[:3] == (0x1F, 0x2B, 0x47)

    manifest = Client().get("/api/org/manifest/")
    assert manifest["Content-Type"] == "application/manifest+json"
    version = url.split("?")[1]
    assert [i["src"] for i in manifest.json()["icons"]] == [
        f"/icons/icon-192.png?{version}",
        f"/icons/icon-512.png?{version}",
        f"/icons/icon-maskable-512.png?{version}",
    ]


def test_everything_drawn_stays_inside_the_circle_android_keeps(admin):
    send(admin, round_logo())
    image = icon("icon-maskable-512").convert("RGB")
    navy = (0x1F, 0x2B, 0x47)
    outside = [
        (x, y)
        for x in range(0, 512, 4)
        for y in range(0, 512, 4)
        if (x - 256) ** 2 + (y - 256) ** 2 > 205**2 and image.getpixel((x, y)) != navy
    ]
    assert outside == []


def test_a_square_logo_keeps_its_corners_inside_the_rounded_page(admin):
    out = io.BytesIO()
    Image.new("RGB", (400, 400), RED).save(out, "PNG")
    send(admin, out.getvalue())
    image = icon("icon-maskable-512").convert("RGB")
    red = [(x, y) for x in range(512) for y in range(512) if image.getpixel((x, y)) == RED]
    left, right = min(x for x, _ in red), max(x for x, _ in red)
    top, bottom = min(y for _, y in red), max(y for _, y in red)
    assert abs((right - left) - (bottom - top)) <= 1
    for corner in ((left, top), (right, top), (left, bottom), (right, bottom)):
        assert corner in red


def test_an_unreadable_logo_keeps_the_default_icon(admin):
    assert send(admin, PNG).status_code == 200
    assert Client().get("/api/org/manifest/").status_code == 404
    assert Client().get("/api/org/icon/icon-192/").status_code == 404


def test_an_unknown_icon_name_is_not_found(admin):
    send(admin, round_logo())
    assert Client().get("/api/org/icon/icon-9/").status_code == 404


def test_colours_match_the_design_tokens():
    css = (Path(settings.BASE_DIR).parent / "design/tokens.css").read_text()
    # أول قيمة لكل رمز هي الفاتحة.
    light = {
        name: re.search(rf"--{name}:\s*(#[0-9A-Fa-f]{{6}})", css)[1]
        for name in ("sidebar-bg", "primary", "bg")
    }
    assert light == {
        "sidebar-bg": app_icon.SIDEBAR_BG,
        "primary": app_icon.PRIMARY,
        "bg": app_icon.BG,
    }
