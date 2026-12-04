import os

from django.apps import AppConfig
from django.conf import settings


class CorreoConfig(AppConfig):
    name = "correo"

    def ready(self):
        # Google puede devolver permisos distintos de los pedidos; los
        # comprobamos nosotros a mano en vez de dejar que oauthlib falle.
        os.environ.setdefault("OAUTHLIB_RELAX_TOKEN_SCOPE", "1")
        # Solo en desarrollo: permite el retorno de OAuth por http://127.0.0.1
        if settings.DEBUG:
            os.environ.setdefault("OAUTHLIB_INSECURE_TRANSPORT", "1")
