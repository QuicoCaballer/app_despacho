import json

from django.conf import settings
from django.db import models
from django.utils import timezone
from google.oauth2.credentials import Credentials

from contactos.models import Contacto

from . import conf
from .cifrado import cifrar, descifrar


class CuentaGmail(models.Model):
    """Cuenta de Gmail conectada por un usuario de la app (una por usuario)."""

    usuario = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="cuenta_gmail"
    )
    email = models.EmailField()
    credenciales = models.TextField(editable=False)  # JSON cifrado con Fernet
    conectada_en = models.DateTimeField(default=timezone.now)
    permisos = models.TextField(blank=True, editable=False)  # permisos concedidos por Google
    calendario_activo = models.BooleanField(default=False)
    calendario_ultimo_intento = models.DateTimeField(null=True, blank=True)
    calendario_sincronizado_en = models.DateTimeField(null=True, blank=True)
    calendario_error = models.CharField(max_length=300, blank=True)

    class Meta:
        verbose_name = "cuenta de Gmail"
        verbose_name_plural = "cuentas de Gmail"

    def __str__(self):
        return f"{self.email} ({self.usuario})"

    @property
    def tiene_calendario(self):
        return conf.SCOPE_CALENDAR in self.permisos.split()

    def guardar_credenciales(self, creds):
        self.credenciales = cifrar(creds.to_json())

    def cargar_credenciales(self):
        info = json.loads(descifrar(self.credenciales))
        return Credentials.from_authorized_user_info(info, scopes=conf.SCOPES)


class CorreoVinculado(models.Model):
    """Correo de Gmail asociado a un contacto. Se guarda una copia de los
    metadatos (no del cuerpo) para poder mostrarlo sin consultar Gmail."""

    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+"
    )
    contacto = models.ForeignKey(
        Contacto, on_delete=models.CASCADE, related_name="correos"
    )
    mensaje_id = models.CharField(max_length=64)
    hilo_id = models.CharField(max_length=64, blank=True)
    asunto = models.CharField(max_length=300, blank=True)
    remitente = models.CharField(max_length=500, blank=True)
    destinatarios = models.CharField(max_length=1000, blank=True)
    fecha = models.DateTimeField()
    enviado = models.BooleanField(default=False)
    vinculado_en = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-fecha"]
        constraints = [
            models.UniqueConstraint(
                fields=["usuario", "mensaje_id", "contacto"], name="vinculo_unico"
            )
        ]

    def __str__(self):
        return f"{self.asunto or '(sin asunto)'} → {self.contacto}"
