from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from contactos.models import Contacto


class EventoQuerySet(models.QuerySet):
    def visibles_para(self, usuario):
        """Los eventos del despacho y los privados que son del propio usuario."""
        return self.filter(Q(privado=False) | Q(usuario=usuario))


class Evento(models.Model):
    class Tipo(models.TextChoices):
        REUNION = "reunion", "Reunión"
        LLAMADA = "llamada", "Llamada"
        PLAZO = "plazo", "Plazo / deadline"
        VISTA = "vista", "Vista / juicio"
        OTRO = "otro", "Otro"

    titulo = models.CharField(max_length=200)
    tipo = models.CharField(max_length=20, choices=Tipo.choices, default=Tipo.REUNION)
    fecha = models.DateField()
    hora = models.TimeField(null=True, blank=True, help_text="Vacío = todo el día")
    hora_fin = models.TimeField(null=True, blank=True)
    lugar = models.CharField(max_length=200, blank=True)
    descripcion = models.TextField(blank=True)
    contacto = models.ForeignKey(
        Contacto, null=True, blank=True, on_delete=models.SET_NULL, related_name="eventos"
    )
    completado = models.BooleanField(default=False)
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        editable=False,
    )
    # Correo de Gmail del que salió el evento (solo lo puede abrir quien lo creó)
    correo_id = models.CharField(max_length=64, blank=True)
    correo_asunto = models.CharField(max_length=300, blank=True)
    creado = models.DateTimeField(auto_now_add=True)
    modificado = models.DateTimeField(auto_now=True)

    privado = models.BooleanField(
        "solo visible para mí",
        default=False,
        help_text="Si está marcado, el resto del despacho no ve este evento.",
    )

    # --- Sincronización con Google Calendar (la gestiona agenda/sync.py)
    ORIGEN_APP, ORIGEN_GOOGLE = "app", "google"
    origen = models.CharField(
        max_length=10,
        choices=[(ORIGEN_APP, "Creado en la app"), (ORIGEN_GOOGLE, "Importado de Google")],
        default=ORIGEN_APP,
        editable=False,
    )
    google_id = models.CharField(max_length=255, blank=True, editable=False)
    google_actualizado = models.DateTimeField(null=True, blank=True, editable=False)
    google_pendiente = models.BooleanField(default=False, editable=False)
    # Instancias de eventos periódicos y eventos bloqueados: nunca se envían cambios a Google
    no_enviar = models.BooleanField(default=False, editable=False)

    objects = EventoQuerySet.as_manager()

    class Meta:
        ordering = ["fecha", models.F("hora").asc(nulls_first=True), "id"]

    def __str__(self):
        return f"{self.titulo} ({self.fecha:%d/%m/%Y})"

    @property
    def vencido(self):
        return (
            self.tipo == self.Tipo.PLAZO
            and not self.completado
            and self.fecha < timezone.localdate()
        )


class GoogleBorrado(models.Model):
    """Evento borrado en la app cuyo gemelo en Google Calendar hay que borrar
    (o, si `borrar_en_google` es falso, no volver a importar)."""

    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+"
    )
    google_id = models.CharField(max_length=255)
    borrar_en_google = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["usuario", "google_id"], name="borrado_unico")
        ]
