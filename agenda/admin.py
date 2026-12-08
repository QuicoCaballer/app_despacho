from django.contrib import admin

from .models import Evento


@admin.register(Evento)
class EventoAdmin(admin.ModelAdmin):
    list_display = ("fecha", "hora", "titulo", "tipo", "contacto", "completado")
    list_filter = ("tipo", "completado")
    search_fields = ("titulo", "descripcion", "contacto__nombre", "contacto__apellidos")
    date_hierarchy = "fecha"

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        if obj.usuario_id and not obj.no_enviar:
            # Se enviará a Google en la próxima sincronización de su dueño
            type(obj).objects.filter(pk=obj.pk).update(google_pendiente=True)
