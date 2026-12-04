from django.contrib import admin

from .models import CorreoVinculado, CuentaGmail


@admin.register(CuentaGmail)
class CuentaGmailAdmin(admin.ModelAdmin):
    list_display = ("email", "usuario", "conectada_en")
    exclude = ("credenciales",)  # los tokens nunca se muestran
    readonly_fields = ("conectada_en",)


@admin.register(CorreoVinculado)
class CorreoVinculadoAdmin(admin.ModelAdmin):
    list_display = ("fecha", "asunto", "contacto", "usuario", "enviado")
    list_filter = ("enviado",)
    search_fields = ("asunto", "remitente", "contacto__nombre", "contacto__apellidos")
