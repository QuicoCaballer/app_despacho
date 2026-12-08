"""Sincronización de la agenda con el calendario principal de Google de cada usuario.

Reglas:
- Cada evento se sincroniza con el calendario de su dueño (`Evento.usuario`), usando
  las credenciales de ese usuario, aunque lo edite otra persona del despacho.
- Se sincroniza una ventana de fechas (30 días atrás, 180 adelante), no todo el historial.
- Lo importado de Google entra como evento privado: solo lo ve su dueño hasta que lo comparta.
- Si un evento cambió en los dos lados, gana la modificación más reciente.
- Nunca se invita a nadie ni se envían avisos a otros asistentes.
"""
import logging
from collections import Counter
from datetime import date, datetime, time, timedelta

from django.conf import settings
from django.db.models import Q
from django.utils import timezone
from googleapiclient.errors import HttpError

from contactos.models import Contacto
from correo import gmail
from correo.models import CuentaGmail

from . import google
from .models import Evento, GoogleBorrado

log = logging.getLogger(__name__)

VENTANA_ATRAS = timedelta(days=30)
VENTANA_ADELANTE = timedelta(days=180)
INTERVALO_AUTO = timedelta(minutes=10)
TIPOS_IGNORADOS = {"birthday", "workingLocation"}


# ------------------------------------------------------------ conversión

def _fecha_hora(texto):
    dt = datetime.fromisoformat(texto)
    return timezone.make_aware(dt) if timezone.is_naive(dt) else dt


def actualizado(item):
    return _fecha_hora(item["updated"])


def a_google(e, parche=False):
    """Cuerpo para crear o parchear el evento en Google."""
    cuerpo = {
        "summary": e.titulo,
        "description": e.descripcion,
        "location": e.lugar,
        "extendedProperties": {"private": {"despacho_id": str(e.pk), "despacho_tipo": e.tipo}},
    }
    if e.hora is None:
        cuerpo["start"] = {"date": e.fecha.isoformat()}
        cuerpo["end"] = {"date": (e.fecha + timedelta(days=1)).isoformat()}
        if parche:  # al pasar de "con hora" a "todo el día" hay que vaciar lo anterior
            for k in ("start", "end"):
                cuerpo[k].update({"dateTime": None, "timeZone": None})
    else:
        inicio = timezone.make_aware(datetime.combine(e.fecha, e.hora))
        fin = (
            timezone.make_aware(datetime.combine(e.fecha, e.hora_fin))
            if e.hora_fin
            else inicio + timedelta(hours=1)
        )
        cuerpo["start"] = {"dateTime": inicio.isoformat(), "timeZone": settings.TIME_ZONE}
        cuerpo["end"] = {"dateTime": fin.isoformat(), "timeZone": settings.TIME_ZONE}
        if parche:
            for k in ("start", "end"):
                cuerpo[k]["date"] = None
    return cuerpo


def desde_google(item):
    """Campos de la app a partir de un evento de Google, o None si no se importa
    (cancelado, rechazado, de varios días, cumpleaños…)."""
    if item.get("status") == "cancelled" or item.get("eventType") in TIPOS_IGNORADOS:
        return None
    for a in item.get("attendees", []) or []:
        if a.get("self") and a.get("responseStatus") == "declined":
            return None
    ini, fin = item.get("start", {}), item.get("end", {})
    if "date" in ini:
        f = date.fromisoformat(ini["date"])
        f_fin = date.fromisoformat(fin["date"]) if "date" in fin else f + timedelta(days=1)
        if (f_fin - f).days > 1:
            return None
        hora = hora_fin = None
    elif "dateTime" in ini:
        a = timezone.localtime(_fecha_hora(ini["dateTime"]))
        f, hora, hora_fin = a.date(), a.time().replace(second=0, microsecond=0), None
        if "dateTime" in fin:
            b = timezone.localtime(_fecha_hora(fin["dateTime"]))
            if b.date() == f:
                hora_fin = b.time().replace(second=0, microsecond=0)
            elif not (b.date() == f + timedelta(days=1) and b.time() == time(0, 0)):
                return None  # cruza la medianoche
            if hora_fin and hora_fin <= hora:
                hora_fin = None
    else:
        return None
    return {
        "titulo": (item.get("summary") or "(sin título)")[:200],
        "fecha": f,
        "hora": hora,
        "hora_fin": hora_fin,
        "lugar": (item.get("location") or "")[:200],
        "descripcion": (item.get("description") or "")[:5000],
    }


def _contacto_por_asistentes(item):
    for a in item.get("attendees", []) or []:
        email = (a.get("email") or "").strip()
        if email and not a.get("self"):
            c = Contacto.objects.filter(email__iexact=email).first()
            if c:
                return c
    return None


# --------------------------------------------------------------- cuentas

def cuenta_de(usuario_id):
    """Cuenta con la sincronización activa del usuario, o None."""
    if not usuario_id:
        return None
    c = CuentaGmail.objects.filter(usuario_id=usuario_id, calendario_activo=True).first()
    return c if c and c.tiene_calendario else None


# ------------------------------------------------------- app → Google

def empujar(evento, svc):
    """Crea o actualiza el evento en Google. Devuelve 'ok' o 'bloqueado'."""
    try:
        if evento.google_id:
            try:
                item = google.parchear(svc, evento.google_id, a_google(evento, parche=True))
            except HttpError as e:
                if e.resp.status not in (404, 410):
                    raise
                item = google.insertar(svc, a_google(evento))  # lo borraron en Google
        else:
            item = google.insertar(svc, a_google(evento))
    except HttpError as e:
        if e.resp.status == 403 and evento.google_id:
            # Evento ajeno (organiza otra persona): no se puede modificar desde aquí
            Evento.objects.filter(pk=evento.pk).update(no_enviar=True, google_pendiente=False)
            return "bloqueado"
        raise
    Evento.objects.filter(pk=evento.pk).update(
        google_id=item["id"], google_actualizado=actualizado(item), google_pendiente=False
    )
    return "ok"


def enviar_cambio(evento):
    """Tras guardar un evento en la app: lo envía a Google si procede.
    Devuelve un aviso para mostrar al usuario, o None si todo fue bien."""
    cuenta = cuenta_de(evento.usuario_id)
    if cuenta is None or evento.no_enviar:
        return None
    Evento.objects.filter(pk=evento.pk).update(google_pendiente=True)
    try:
        evento.refresh_from_db()
        if empujar(evento, google.servicio(cuenta)) == "bloqueado":
            return "Este evento es de otra persona en Google Calendar y no se puede modificar desde aquí."
    except gmail.CuentaDesconectada:
        return "Guardado, pero la conexión con Google caducó: vuelve a conectar para sincronizar."
    except Exception:
        log.exception("No se pudo enviar el evento %s a Google Calendar", evento.pk)
        return "Guardado en la agenda, pero no se pudo enviar a Google Calendar. Se reintentará al sincronizar."
    return None


def al_borrar(evento):
    """Antes de borrar un evento de la app: borra su gemelo en Google (o lo anota
    para hacerlo después). Devuelve un aviso o None."""
    if not evento.google_id or not evento.usuario_id:
        return None
    solo_ignorar = evento.no_enviar
    cuenta = cuenta_de(evento.usuario_id)
    if cuenta is not None and not solo_ignorar:
        try:
            google.borrar(google.servicio(cuenta), evento.google_id)
            return None
        except Exception:
            log.exception("No se pudo borrar el evento %s en Google Calendar", evento.pk)
    GoogleBorrado.objects.get_or_create(
        usuario_id=evento.usuario_id,
        google_id=evento.google_id,
        defaults={"borrar_en_google": not solo_ignorar},
    )
    if not solo_ignorar:
        return "Borrado de la agenda; se borrará de Google Calendar en la próxima sincronización."
    return None


# ------------------------------------------------------- Google → app

def _quitar_hora_fin_por_defecto(local, campos):
    """Google exige hora de fin; la que pone la app por defecto (1 h) no se
    convierte en una hora de fin 'real' al volver."""
    if local.hora_fin is None and campos["hora"] and campos["hora_fin"]:
        if datetime.combine(campos["fecha"], campos["hora_fin"]) - datetime.combine(
            campos["fecha"], campos["hora"]
        ) == timedelta(hours=1):
            campos["hora_fin"] = None


def _aplicar_remoto(local, item, stats):
    campos = desde_google(item)
    if campos is None:
        return
    upd = actualizado(item)
    if local.google_actualizado and upd == local.google_actualizado:
        return  # nadie ha tocado el evento en Google
    if local.google_pendiente and local.modificado > upd:
        return  # lo de la app es más reciente: se enviará después
    _quitar_hora_fin_por_defecto(local, campos)
    Evento.objects.filter(pk=local.pk).update(
        **campos, google_actualizado=upd, google_pendiente=False
    )
    stats["actualizados"] += 1


def traer(cuenta, svc):
    usuario = cuenta.usuario
    ahora = timezone.now()
    desde, hasta = ahora - VENTANA_ATRAS, ahora + VENTANA_ADELANTE
    items = google.listar(svc, desde, hasta)

    stats = Counter()
    por_gid = {
        e.google_id: e for e in Evento.objects.filter(usuario=usuario).exclude(google_id="")
    }
    ignorados = set(
        GoogleBorrado.objects.filter(usuario=usuario).values_list("google_id", flat=True)
    )
    vistos = set()
    for item in items:
        gid = item["id"]
        vistos.add(gid)
        if gid in ignorados:
            continue
        local = por_gid.get(gid)
        if local is None:
            dsp = ((item.get("extendedProperties") or {}).get("private") or {}).get("despacho_id", "")
            if dsp.isdigit():  # evento que la app creó antes: se vuelve a enlazar
                local = Evento.objects.filter(pk=int(dsp), usuario=usuario, google_id="").first()
                if local:
                    Evento.objects.filter(pk=local.pk).update(google_id=gid)
                    local.google_id = gid
                    por_gid[gid] = local
        if item.get("status") == "cancelled":
            if local:
                local.delete()
                stats["borrados"] += 1
            continue
        if local is not None:
            _aplicar_remoto(local, item, stats)
            continue
        campos = desde_google(item)
        if campos is None:
            stats["omitidos"] += 1
            continue
        Evento.objects.create(
            usuario=usuario,
            tipo=Evento.Tipo.OTRO,
            origen=Evento.ORIGEN_GOOGLE,
            privado=True,
            google_id=gid,
            google_actualizado=actualizado(item),
            no_enviar=bool(item.get("recurringEventId")),
            contacto=_contacto_por_asistentes(item),
            **campos,
        )
        stats["nuevos"] += 1

    # Enlazados dentro de la ventana que Google ya no devuelve: ¿borrados o movidos?
    for gid, local in por_gid.items():
        if gid in vistos or not (desde.date() <= local.fecha <= hasta.date()):
            continue
        item = google.obtener(svc, gid)
        if item is None or item.get("status") == "cancelled":
            local.delete()
            stats["borrados"] += 1
        else:
            _aplicar_remoto(local, item, stats)
    return stats


def empujar_pendientes(cuenta, svc):
    hoy = timezone.localdate()
    pendientes = Evento.objects.filter(
        usuario=cuenta.usuario,
        no_enviar=False,
        fecha__gte=hoy - VENTANA_ATRAS,
        fecha__lte=hoy + VENTANA_ADELANTE,
    ).filter(Q(google_pendiente=True) | Q(google_id=""))
    enviados = 0
    for e in pendientes:
        if empujar(e, svc) == "ok":
            enviados += 1
    return enviados


def sincronizar(cuenta):
    svc = google.servicio(cuenta)
    for t in GoogleBorrado.objects.filter(usuario=cuenta.usuario, borrar_en_google=True):
        google.borrar(svc, t.google_id)
        t.delete()
    stats = traer(cuenta, svc)
    stats["enviados"] = empujar_pendientes(cuenta, svc)
    cuenta.calendario_sincronizado_en = timezone.now()
    cuenta.calendario_error = ""
    cuenta.save(update_fields=["calendario_sincronizado_en", "calendario_error"])
    return stats


def sincronizar_seguro(usuario):
    """Sincroniza al usuario. Devuelve (estadísticas, error); nunca lanza excepciones
    de red. (None, None) si el usuario no tiene la sincronización activa."""
    cuenta = cuenta_de(usuario.pk)
    if cuenta is None:
        return None, None
    cuenta.calendario_ultimo_intento = timezone.now()
    cuenta.save(update_fields=["calendario_ultimo_intento"])
    try:
        return sincronizar(cuenta), None
    except gmail.CuentaDesconectada:
        cuenta.delete()
        return None, "La conexión con Google caducó o se revocó. Vuelve a conectarla."
    except HttpError as e:
        motivo = getattr(e, "reason", "") or str(e)
        error = f"Google Calendar devolvió un error ({e.resp.status}): {motivo}"
    except Exception:
        log.exception("Fallo al sincronizar con Google Calendar")
        error = "No se pudo conectar con Google Calendar."
    cuenta.calendario_error = error[:300]
    cuenta.save(update_fields=["calendario_error"])
    return None, error


def toca_sincronizar(cuenta):
    return (
        cuenta.calendario_ultimo_intento is None
        or timezone.now() - cuenta.calendario_ultimo_intento > INTERVALO_AUTO
    )


def al_desconectar(usuario):
    """Limpieza local al desconectar Google. Lo importado que nadie ha compartido ni
    vinculado a un contacto se borra; lo demás pasa a ser un evento normal de la app."""
    propios = Evento.objects.filter(usuario=usuario)
    propios.filter(origen=Evento.ORIGEN_GOOGLE).filter(
        Q(privado=False) | Q(contacto__isnull=False)
    ).update(origen=Evento.ORIGEN_APP)
    propios.filter(origen=Evento.ORIGEN_GOOGLE).delete()
    propios.update(google_id="", google_actualizado=None, google_pendiente=False, no_enviar=False)
