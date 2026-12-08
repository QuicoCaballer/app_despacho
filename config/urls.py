from django.contrib import admin
from django.urls import include, path
from django.views.generic import RedirectView

urlpatterns = [
    path("admin/", admin.site.urls),
    path("cuentas/", include("django.contrib.auth.urls")),
    path("contactos/", include("contactos.urls")),
    path("correo/", include("correo.urls")),
    path("agenda/", include("agenda.urls")),
    path("", RedirectView.as_view(pattern_name="contactos:historial_general")),
]
