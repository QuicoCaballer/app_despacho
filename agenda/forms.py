import re

from django import forms

from .models import Evento

FECHA = "%Y-%m-%d"
HORA = "%H:%M"


class EventoForm(forms.ModelForm):
    class Meta:
        model = Evento
        fields = [
            "titulo", "tipo", "fecha", "hora", "hora_fin", "lugar",
            "contacto", "descripcion", "privado", "correo_id", "correo_asunto",
        ]
        widgets = {
            "fecha": forms.DateInput(attrs={"type": "date"}, format=FECHA),
            "hora": forms.TimeInput(attrs={"type": "time"}, format=HORA),
            "hora_fin": forms.TimeInput(attrs={"type": "time"}, format=HORA),
            "descripcion": forms.Textarea(attrs={"rows": 4}),
            "correo_id": forms.HiddenInput(),
            "correo_asunto": forms.HiddenInput(),
        }
        labels = {"hora": "Hora de inicio", "hora_fin": "Hora de fin"}

    def __init__(self, *args, usuario=None, **kwargs):
        super().__init__(*args, **kwargs)
        # Solo el dueño de un evento decide si es privado
        dueno = self.instance.usuario_id
        if self.instance.pk and dueno and (usuario is None or dueno != usuario.pk):
            self.fields["privado"].disabled = True

    def clean_correo_id(self):
        valor = self.cleaned_data.get("correo_id", "")
        if valor and not re.fullmatch(r"[\w-]{1,64}", valor):
            raise forms.ValidationError("Identificador de correo no válido.")
        return valor

    def clean(self):
        datos = super().clean()
        hora, fin = datos.get("hora"), datos.get("hora_fin")
        if fin and not hora:
            self.add_error("hora_fin", "Indica primero la hora de inicio.")
        elif fin and hora and fin <= hora:
            self.add_error("hora_fin", "La hora de fin debe ser posterior a la de inicio.")
        return datos
