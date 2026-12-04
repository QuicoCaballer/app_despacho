from django.conf import settings
from django.db import models
from django.utils import timezone


class Contacto(models.Model):
    class Tipo(models.TextChoices):
        CLIENTE = "cliente", "Cliente"
        PROCURADOR = "procurador", "Procurador"
        JUZGADO = "juzgado", "Juzgado"
        PARTE_CONTRARIA = "parte_contraria", "Parte contraria"
        PERITO = "perito", "Perito"
        OTRO = "otro", "Otro"

    nombre = models.CharField(max_length=100)
    apellidos = models.CharField(max_length=150, blank=True)
    tipo = models.CharField(max_length=20, choices=Tipo.choices, default=Tipo.CLIENTE)
    email = models.EmailField(blank=True)
    telefono = models.CharField(max_length=30, blank=True)
    direccion = models.TextField(blank=True)
    notas = models.TextField(blank=True)
    creado = models.DateTimeField(auto_now_add=True)
    actualizado = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["apellidos", "nombre"]
        verbose_name_plural = "contactos"

    def __str__(self):
        return f"{self.nombre} {self.apellidos}".strip()


class Accion(models.Model):
    class Tipo(models.TextChoices):
        CREACION = "creacion", "Contacto creado"
        EDICION = "edicion", "Contacto editado"
        LLAMADA = "llamada", "Llamada"
        REUNION = "reunion", "Reunión"
        EMAIL = "email", "Email"
        DOCUMENTO = "documento", "Documento"
        NOTA = "nota", "Nota"
        OTRO = "otro", "Otro"

    # Tipos que se registran solos al crear o editar un contacto.
    TIPOS_AUTOMATICOS = (Tipo.CREACION, Tipo.EDICION)

    contacto = models.ForeignKey(
        Contacto, on_delete=models.CASCADE, related_name="acciones"
    )
    tipo = models.CharField(max_length=20, choices=Tipo.choices, default=Tipo.NOTA)
    descripcion = models.TextField(blank=True)
    fecha = models.DateTimeField(default=timezone.now)
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    automatica = models.BooleanField(default=False, editable=False)

    class Meta:
        ordering = ["-fecha", "-id"]
        verbose_name = "acción"
        verbose_name_plural = "acciones"

    def __str__(self):
        return f"{self.get_tipo_display()} · {self.contacto}"
