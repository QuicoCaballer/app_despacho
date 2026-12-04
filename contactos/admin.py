from django.contrib import admin

from .models import Accion, Contacto


@admin.register(Contacto)
class ContactoAdmin(admin.ModelAdmin):
    list_display = ("__str__", "tipo", "email", "telefono")
    list_filter = ("tipo",)
    search_fields = ("nombre", "apellidos", "email", "telefono")


@admin.register(Accion)
class AccionAdmin(admin.ModelAdmin):
    list_display = ("fecha", "contacto", "tipo", "usuario", "automatica")
    list_filter = ("tipo", "automatica")
    search_fields = ("contacto__nombre", "contacto__apellidos", "descripcion")
    date_hierarchy = "fecha"
