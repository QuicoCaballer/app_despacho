"""Acceso a la API de Gmail. Todo lo que habla con Google está en este archivo."""
import base64
import re
from datetime import datetime, timezone as dt_timezone
from email.message import EmailMessage
from email.utils import getaddresses, parseaddr
from html.parser import HTMLParser

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError


class CuentaDesconectada(Exception):
    """El permiso se revocó, caducó o las credenciales guardadas no se pueden leer."""


class MensajeNoEncontrado(Exception):
    pass


# --------------------------------------------------------------- conexión

def credenciales(cuenta):
    """Credenciales vivas de la cuenta (renueva el token si hace falta)."""
    try:
        creds = cuenta.cargar_credenciales()
    except ValueError as e:
        raise CuentaDesconectada from e
    if not creds.valid:
        try:
            creds.refresh(Request())
        except RefreshError as e:
            raise CuentaDesconectada from e
        cuenta.guardar_credenciales(creds)
        cuenta.save(update_fields=["credenciales"])
    return creds


def servicio(cuenta):
    return build("gmail", "v1", credentials=credenciales(cuenta), cache_discovery=False)


def perfil_email(creds):
    s = build("gmail", "v1", credentials=creds, cache_discovery=False)
    return s.users().getProfile(userId="me").execute()["emailAddress"]


# ---------------------------------------------------------- interpretación

class _HtmlATexto(HTMLParser):
    SALTOS = {"br", "p", "div", "tr", "li", "h1", "h2", "h3", "h4", "table"}
    IGNORAR = {"script", "style", "head", "title"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.partes = []
        self._ignorando = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.IGNORAR:
            self._ignorando += 1
        elif tag in self.SALTOS:
            self.partes.append("\n")

    def handle_endtag(self, tag):
        if tag in self.IGNORAR:
            self._ignorando = max(0, self._ignorando - 1)
        elif tag in self.SALTOS:
            self.partes.append("\n")

    def handle_data(self, data):
        if not self._ignorando:
            self.partes.append(data)


def html_a_texto(html):
    """Convierte HTML a texto plano. Nunca se muestra HTML de un correo tal cual."""
    p = _HtmlATexto()
    p.feed(html)
    texto = "".join(p.partes)
    texto = re.sub(r"[ \t\xa0]+", " ", texto)
    texto = re.sub(r"\n\s*\n\s*\n+", "\n\n", texto)
    return texto.strip()


def _cabeceras(parte):
    return {h["name"].lower(): h["value"] for h in parte.get("headers", [])}


def _decodificar(parte):
    data = parte.get("body", {}).get("data", "")
    crudo = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))
    m = re.search(r'charset="?([\w-]+)', _cabeceras(parte).get("content-type", ""), re.I)
    try:
        return crudo.decode(m.group(1) if m else "utf-8", "replace")
    except LookupError:
        return crudo.decode("utf-8", "replace")


def extraer_cuerpo(payload):
    """Devuelve (texto, nombres_de_adjuntos). Prefiere text/plain."""
    planos, htmls, adjuntos = [], [], []

    def recorrer(parte):
        if parte.get("filename") and parte.get("body", {}).get("attachmentId"):
            adjuntos.append(parte["filename"])
            return
        tipo = parte.get("mimeType", "")
        if tipo == "text/plain" and parte.get("body", {}).get("data"):
            planos.append(_decodificar(parte))
        elif tipo == "text/html" and parte.get("body", {}).get("data"):
            htmls.append(_decodificar(parte))
        for sub in parte.get("parts", []) or []:
            recorrer(sub)

    recorrer(payload)
    if planos:
        texto = "\n\n".join(planos)
    else:
        texto = html_a_texto("\n".join(htmls))
    return texto.strip(), adjuntos


def _fecha(msg):
    ms = int(msg.get("internalDate", 0) or 0)
    return datetime.fromtimestamp(ms / 1000, tz=dt_timezone.utc)


def solo_email(direccion):
    return parseaddr(direccion or "")[1].lower()


def _resumen(msg):
    cab = _cabeceras(msg.get("payload", {}))
    return {
        "id": msg["id"],
        "hilo": msg.get("threadId", ""),
        "asunto": cab.get("subject", "").strip() or "(sin asunto)",
        "remitente": cab.get("from", ""),
        "fecha": _fecha(msg),
        "no_leido": "UNREAD" in msg.get("labelIds", []),
        "extracto": msg.get("snippet", ""),
    }


def _una_linea(valor):
    return " ".join(str(valor or "").split())


# ------------------------------------------------------------ operaciones

def listar_bandeja(svc, q="", page_token=None, max_results=20):
    resp = (
        svc.users()
        .messages()
        .list(
            userId="me",
            labelIds=["INBOX"],
            q=q or None,
            pageToken=page_token or None,
            maxResults=max_results,
        )
        .execute()
    )
    ids = [m["id"] for m in resp.get("messages", [])]
    obtenidos = {}

    def guardar(request_id, respuesta, excepcion):
        if excepcion is None:
            obtenidos[request_id] = respuesta

    if ids:
        lote = svc.new_batch_http_request(callback=guardar)
        for i in ids:
            lote.add(
                svc.users().messages().get(
                    userId="me",
                    id=i,
                    format="metadata",
                    metadataHeaders=["From", "Subject", "Date"],
                ),
                request_id=i,
            )
        lote.execute()
    mensajes = [_resumen(obtenidos[i]) for i in ids if i in obtenidos]
    return mensajes, resp.get("nextPageToken")


def obtener_mensaje(svc, msg_id):
    try:
        msg = svc.users().messages().get(userId="me", id=msg_id, format="full").execute()
    except HttpError as e:
        if e.resp.status in (400, 404):
            raise MensajeNoEncontrado from e
        raise
    cab = _cabeceras(msg.get("payload", {}))
    cuerpo, adjuntos = extraer_cuerpo(msg.get("payload", {}))
    resumen = _resumen(msg)
    resumen.update(
        {
            "para": cab.get("to", ""),
            "cc": cab.get("cc", ""),
            "responder_a": cab.get("reply-to", "") or cab.get("from", ""),
            "message_id": _una_linea(cab.get("message-id", "")),
            "referencias": _una_linea(cab.get("references", "")),
            "cuerpo": cuerpo,
            "adjuntos": adjuntos,
        }
    )
    return resumen


def direcciones(texto):
    """Lista de correos (sin nombres) que aparecen en una cabecera To/Cc/From."""
    return [e.lower() for _, e in getaddresses([texto or ""]) if e]


def enviar(svc, para, asunto, cuerpo, hilo_id=None, in_reply_to=None, referencias=None):
    msg = EmailMessage()
    msg["To"] = para
    msg["Subject"] = _una_linea(asunto)
    if in_reply_to:
        msg["In-Reply-To"] = _una_linea(in_reply_to)
        msg["References"] = _una_linea(
            f"{referencias} {in_reply_to}" if referencias else in_reply_to
        )
    msg.set_content(cuerpo)
    peticion = {"raw": base64.urlsafe_b64encode(msg.as_bytes()).decode()}
    if hilo_id:
        peticion["threadId"] = hilo_id
    return svc.users().messages().send(userId="me", body=peticion).execute()
