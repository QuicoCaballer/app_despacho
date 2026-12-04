import re

from django import forms
from django.core.exceptions import ValidationError
from django.core.validators import validate_email

from contactos.models import Contacto


class RedactarForm(forms.Form):
    contacto = forms.ModelChoiceField(
        queryset=Contacto.objects.all(),
        required=False,
        empty_label="— Sin vincular —",
        label="Vincular a contacto",
    )
    para = forms.CharField(
        required=False,
        max_length=500,
        label="Para",
        help_text="Varias direcciones separadas por comas. Si eliges un contacto con email, puedes dejarlo vacío.",
    )
    asunto = forms.CharField(max_length=300)
    cuerpo = forms.CharField(widget=forms.Textarea(attrs={"rows": 12}))

    def clean_asunto(self):
        return " ".join(self.cleaned_data["asunto"].split())

    def clean(self):
        datos = super().clean()
        para = (datos.get("para") or "").strip()
        contacto = datos.get("contacto")
        if not para and contacto and contacto.email:
            para = contacto.email
        if "para" in self.errors:
            return datos
        if not para:
            self.add_error("para", "Indica al menos un destinatario.")
            return datos
        partes = [p.strip() for p in re.split(r"[;,]", para) if p.strip()]
        if len(partes) > 10:
            self.add_error("para", "Máximo 10 destinatarios.")
            return datos
        try:
            for p in partes:
                validate_email(p)
        except ValidationError:
            self.add_error("para", "Hay una dirección de correo no válida.")
            return datos
        datos["para"] = ", ".join(partes)
        return datos


class VincularForm(forms.Form):
    contacto = forms.ModelChoiceField(queryset=Contacto.objects.all())


class ResponderForm(forms.Form):
    cuerpo = forms.CharField(widget=forms.Textarea(attrs={"rows": 8}))
