"""Flujo OAuth con Google (iniciar la conexión y canjear el código)."""
import requests
from google_auth_oauthlib.flow import Flow

from . import conf


def _flow(request, state=None):
    return Flow.from_client_config(
        conf.client_config(request),
        scopes=conf.SCOPES,
        redirect_uri=conf.redirect_uri(request),
        state=state,
    )


def url_autorizacion(request):
    """Devuelve (url a la que enviar al usuario, datos a guardar en la sesión)."""
    flow = _flow(request)
    url, state = flow.authorization_url(access_type="offline", prompt="consent")
    return url, {"state": state, "verifier": flow.code_verifier}


def canjear(request, datos, code):
    """Cambia el código por los tokens. Devuelve (credenciales, permisos concedidos)."""
    flow = _flow(request, state=datos["state"])
    flow.code_verifier = datos["verifier"]
    flow.fetch_token(code=code)
    concedidos = set(flow.oauth2session.token.get("scope") or [])
    return flow.credentials, concedidos


def revocar(creds):
    """Avisa a Google de que el permiso ya no existe. Si falla no pasa nada."""
    token = creds.refresh_token or creds.token
    if not token:
        return
    try:
        requests.post(
            "https://oauth2.googleapis.com/revoke", params={"token": token}, timeout=5
        )
    except requests.RequestException:
        pass
