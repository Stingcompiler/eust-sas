from django.urls import include, path

from core.admin_site import admin_site, admin_static
from core.api.oversight import FileView

urlpatterns = [
    # لوحة Django admin تحت /api/ وبمسار غير افتراضي: عامل الخدمة لا يلمسها، ولا يُحفظ ردّها (R31).
    path(f"api/{admin_site.url_prefix}static/<path:path>", admin_static),
    path(f"api/{admin_site.url_prefix}", admin_site.urls),
    path("api/", include("core.api.urls")),
    path("files/<int:pk>/", FileView.as_view()),
]
