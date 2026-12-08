"""Configuración de la conexión con Gmail. Todo viene del archivo .env."""
import os

from django.urls import reverse

# Gmail (obligatorios): leer correos y enviarlos. No se puede borrar ni modificar nada.
SCOPES_GMAIL = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.send",
]
# Google Calendar (opcional): ver y editar eventos del calendario.
SCOPE_CALENDAR = "https://www.googleapis.com/auth/calendar.events"
SCOPES = SCOPES_GMAIL + [SCOPE_CALENDAR]

VARIABLES = ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "GMAIL_ENCRYPTION_KEY")


class ConfiguracionIncompleta(Exception):
    def __init__(self, faltan):
        self.faltan = list(faltan)
        super().__init__("Faltan variables en .env: " + ", ".join(self.faltan))


def faltan_variables():
    return [v for v in VARIABLES if not os.environ.get(v)]


def comprobar():
    faltan = faltan_variables()
    if faltan:
        raise ConfiguracionIncompleta(faltan)


def redirect_uri(request):
    return os.environ.get("GOOGLE_REDIRECT_URI") or request.build_absolute_uri(
        reverse("correo:oauth_callback")
    )


def client_config(request):
    comprobar()
    return {
        "web": {
            "client_id": os.environ["GOOGLE_CLIENT_ID"],
            "client_secret": os.environ["GOOGLE_CLIENT_SECRET"],
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": [redirect_uri(request)],
        }
    }
