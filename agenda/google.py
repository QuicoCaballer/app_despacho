"""Llamadas a la API de Google Calendar. Todo el acceso a la red está aquí."""
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from correo import gmail

CALENDARIO = "primary"  # el calendario principal de cada usuario
MAX_PAGINAS = 10  # 10 × 250 = 2500 eventos por sincronización como máximo


def servicio(cuenta):
    return build(
        "calendar", "v3", credentials=gmail.credenciales(cuenta), cache_discovery=False
    )


def listar(svc, desde, hasta):
    """Eventos (periódicos ya expandidos) cuya fecha cae entre `desde` y `hasta`."""
    items, token = [], None
    for _ in range(MAX_PAGINAS):
        r = (
            svc.events()
            .list(
                calendarId=CALENDARIO,
                timeMin=desde.isoformat(),
                timeMax=hasta.isoformat(),
                singleEvents=True,
                maxResults=250,
                pageToken=token,
            )
            .execute()
        )
        items.extend(r.get("items", []))
        token = r.get("nextPageToken")
        if not token:
            break
    return items


def obtener(svc, event_id):
    """El evento, o None si ya no existe."""
    try:
        return svc.events().get(calendarId=CALENDARIO, eventId=event_id).execute()
    except HttpError as e:
        if e.resp.status in (404, 410):
            return None
        raise


def insertar(svc, cuerpo):
    return svc.events().insert(calendarId=CALENDARIO, body=cuerpo, sendUpdates="none").execute()


def parchear(svc, event_id, cuerpo):
    return (
        svc.events()
        .patch(calendarId=CALENDARIO, eventId=event_id, body=cuerpo, sendUpdates="none")
        .execute()
    )


def borrar(svc, event_id):
    try:
        svc.events().delete(calendarId=CALENDARIO, eventId=event_id, sendUpdates="none").execute()
    except HttpError as e:
        if e.resp.status not in (404, 410):
            raise
