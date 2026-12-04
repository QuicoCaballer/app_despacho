from django import forms
from django.utils import timezone

from .models import Accion

FORMATO_FECHA = "%Y-%m-%dT%H:%M"


class AccionForm(forms.ModelForm):
    """Formulario para anotar a mano una acción en el historial."""

    tipo = forms.ChoiceField(
        choices=[
            (valor, etiqueta)
            for valor, etiqueta in Accion.Tipo.choices
            if valor not in Accion.TIPOS_AUTOMATICOS
        ],
        initial=Accion.Tipo.NOTA,
    )
    fecha = forms.DateTimeField(
        widget=forms.DateTimeInput(
            attrs={"type": "datetime-local"}, format=FORMATO_FECHA
        ),
        input_formats=[FORMATO_FECHA],
    )

    class Meta:
        model = Accion
        fields = ["tipo", "fecha", "descripcion"]
        widgets = {"descripcion": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["fecha"].initial = timezone.localtime().replace(
            second=0, microsecond=0
        )
        self.fields["descripcion"].required = True
