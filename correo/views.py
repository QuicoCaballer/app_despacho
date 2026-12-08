from functools import wraps
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST
from googleapiclient.errors import HttpError

from agenda import sync as sync_agenda
from agenda.fechas import detectar_fechas
from agenda.models import Evento
from contactos.models import Accion, Contacto

from . import conf, gmail, oauth
from .conf import ConfiguracionIncompleta
from .forms import RedactarForm, ResponderForm, VincularForm
from .models import CorreoVinculado, CuentaGmail


def requiere_cuenta(vista):
    """Exige sesión iniciada y una cuenta de Gmail conectada, y traduce los
    errores típicos de Google a mensajes comprensibles."""

    @wraps(vista)
    def envuelta(request, *args, **kwargs):
        cuenta = CuentaGmail.objects.filter(usuario=request.user).first()
        if cuenta is None:
            return redirect("correo:conectar")
        try:
            return vista(request, cuenta, *args, **kwargs)
        except gmail.CuentaDesconectada:
            cuenta.delete()
            messages.warning(
                request,
                "La conexión con Gmail ha caducado o se revocó. Vuelve a conectarla.",
            )
            return redirect("correo:conectar")
        except ConfiguracionIncompleta as e:
            messages.error(request, str(e))
            return redirect("correo:conectar")
        except gmail.MensajeNoEncontrado:
            raise Http404("Mensaje no encontrado")
        except HttpError as e:
            return render(
                request,
                "correo/error.html",
                {"estado": e.resp.status, "motivo": getattr(e, "reason", "") or str(e)},
                status=502,
            )

    return login_required(envuelta)


# ------------------------------------------------------------- utilidades

def _registrar_vinculo(usuario, cuenta, contacto, datos):
    """Vincula un correo a un contacto y lo anota en el historial del contacto.
    Devuelve True si el vínculo es nuevo."""
    enviado = gmail.solo_email(datos["remitente"]) == cuenta.email.lower()
    vinculo, creado = CorreoVinculado.objects.get_or_create(
        usuario=usuario,
        mensaje_id=datos["id"],
        contacto=contacto,
        defaults={
            "hilo_id": datos.get("hilo", ""),
            "asunto": datos["asunto"][:300],
            "remitente": datos["remitente"][:500],
            "destinatarios": datos.get("para", "")[:1000],
            "fecha": datos["fecha"],
            "enviado": enviado,
        },
    )
    if creado:
        if enviado:
            texto = f"Correo enviado a {datos.get('para', '')}: «{datos['asunto']}»"
        else:
            texto = f"Correo recibido de {datos['remitente']}: «{datos['asunto']}»"
        Accion.objects.create(
            contacto=contacto,
            tipo=Accion.Tipo.EMAIL,
            descripcion=texto[:500],
            fecha=datos["fecha"],
            usuario=usuario,
            automatica=True,
        )
    return creado


def _fechas_detectadas(msg, contacto):
    """Fechas que aparecen en el correo, cada una con el enlace para añadirla a
    la agenda (el formulario sale ya rellenado y se confirma a mano)."""
    referencia = timezone.localtime(msg["fecha"]).date()
    hoy = timezone.localdate()
    texto = f"{msg['asunto']}\n{msg['cuerpo']}"
    resultado = []
    for c in detectar_fechas(texto, referencia):
        if c.fecha < hoy:
            continue
        datos = {
            "fecha": c.fecha.isoformat(),
            "tipo": c.tipo,
            "titulo": msg["asunto"][:200],
            "correo_id": msg["id"],
            "correo_asunto": msg["asunto"][:300],
        }
        if c.hora:
            datos["hora"] = c.hora.strftime("%H:%M")
        if contacto:
            datos["contacto"] = contacto.pk
        resultado.append(
            {"candidato": c, "url": f"{reverse('agenda:crear')}?{urlencode(datos)}"}
        )
    return resultado


def _contactos_sugeridos(cuenta, msg):
    correos = set(gmail.direcciones(msg["remitente"]) + gmail.direcciones(msg["para"]))
    correos.discard(cuenta.email.lower())
    if not correos:
        return Contacto.objects.none()
    q = Q()
    for c in correos:
        q |= Q(email__iexact=c)
    return Contacto.objects.filter(q)


# ----------------------------------------------------------- conexión OAuth

@login_required
def conectar(request):
    return render(
        request,
        "correo/conectar.html",
        {
            "cuenta": CuentaGmail.objects.filter(usuario=request.user).first(),
            "faltan": conf.faltan_variables(),
            "permisos": conf.SCOPES,
        },
    )


@login_required
@require_POST
def iniciar_oauth(request):
    try:
        url, datos = oauth.url_autorizacion(request)
    except ConfiguracionIncompleta as e:
        messages.error(request, str(e))
        return redirect("correo:conectar")
    request.session["gmail_oauth"] = datos
    return redirect(url)


@login_required
def oauth_callback(request):
    datos = request.session.pop("gmail_oauth", None)
    if request.GET.get("error"):
        messages.error(request, "No se concedió el permiso en Google. No se ha conectado nada.")
        return redirect("correo:conectar")
    code, state = request.GET.get("code"), request.GET.get("state")
    if not datos or not code or not state or state != datos["state"]:
        messages.error(request, "La respuesta de Google no es válida. Inténtalo de nuevo.")
        return redirect("correo:conectar")
    try:
        creds, concedidos = oauth.canjear(request, datos, code)
    except ConfiguracionIncompleta as e:
        messages.error(request, str(e))
        return redirect("correo:conectar")
    except Exception:
        messages.error(request, "Google rechazó el código. Inténtalo de nuevo.")
        return redirect("correo:conectar")
    if not set(conf.SCOPES_GMAIL) <= set(concedidos):
        messages.error(
            request,
            "Hay que aceptar al menos los permisos de leer y enviar correo. Inténtalo de nuevo.",
        )
        return redirect("correo:conectar")
    if not creds.refresh_token:
        messages.error(
            request,
            "Google no envió el token de acceso permanente. Quita el acceso de esta app en "
            "myaccount.google.com/permissions y vuelve a conectar.",
        )
        return redirect("correo:conectar")
    try:
        email = gmail.perfil_email(creds)
    except HttpError as e:
        return render(
            request,
            "correo/error.html",
            {"estado": e.resp.status, "motivo": getattr(e, "reason", "") or str(e)},
            status=502,
        )
    cuenta = CuentaGmail.objects.filter(usuario=request.user).first() or CuentaGmail(
        usuario=request.user
    )
    cuenta.email = email
    cuenta.conectada_en = timezone.now()
    cuenta.permisos = " ".join(sorted(concedidos))
    cuenta.calendario_activo = cuenta.tiene_calendario
    cuenta.calendario_error = ""
    try:
        cuenta.guardar_credenciales(creds)
    except ConfiguracionIncompleta as e:
        messages.error(request, str(e))
        return redirect("correo:conectar")
    cuenta.save()
    if cuenta.tiene_calendario:
        messages.success(request, f"Gmail y Google Calendar conectados: {email}")
    else:
        messages.warning(
            request,
            f"Gmail conectado ({email}), pero sin permiso de calendario: la agenda no se "
            "sincronizará con Google Calendar. Puedes volver a conectar para activarlo.",
        )
    return redirect("correo:bandeja")


@login_required
@require_POST
def desconectar(request):
    cuenta = CuentaGmail.objects.filter(usuario=request.user).first()
    if cuenta:
        sync_agenda.al_desconectar(request.user)
        try:
            oauth.revocar(cuenta.cargar_credenciales())
        except (ValueError, ConfiguracionIncompleta):
            pass
        cuenta.delete()
        messages.success(request, "Gmail desconectado.")
    return redirect("correo:conectar")


@login_required
@require_POST
def calendario_alternar(request):
    cuenta = CuentaGmail.objects.filter(usuario=request.user).first()
    if cuenta is None:
        return redirect("correo:conectar")
    if not cuenta.tiene_calendario:
        messages.error(
            request,
            "Falta el permiso de Google Calendar. Vuelve a conectar con Google y acéptalo.",
        )
    else:
        cuenta.calendario_activo = not cuenta.calendario_activo
        cuenta.save(update_fields=["calendario_activo"])
        messages.success(
            request,
            "Sincronización con Google Calendar activada."
            if cuenta.calendario_activo
            else "Sincronización con Google Calendar desactivada.",
        )
    return redirect("correo:conectar")


# ------------------------------------------------------------------ correo

@requiere_cuenta
def bandeja(request, cuenta):
    q = request.GET.get("q", "").strip()
    token = request.GET.get("page_token", "")
    mensajes, siguiente = gmail.listar_bandeja(gmail.servicio(cuenta), q, token)
    vinculos = {}
    for v in CorreoVinculado.objects.filter(
        usuario=request.user, mensaje_id__in=[m["id"] for m in mensajes]
    ).select_related("contacto"):
        vinculos.setdefault(v.mensaje_id, []).append(v.contacto)
    for m in mensajes:
        m["contactos"] = vinculos.get(m["id"], [])
    return render(
        request,
        "correo/bandeja.html",
        {"cuenta": cuenta, "mensajes": mensajes, "siguiente": siguiente, "q": q},
    )


@requiere_cuenta
def mensaje(request, cuenta, msg_id):
    msg = gmail.obtener_mensaje(gmail.servicio(cuenta), msg_id)
    vinculos = CorreoVinculado.objects.filter(
        usuario=request.user, mensaje_id=msg_id
    ).select_related("contacto")
    ya = [v.contacto_id for v in vinculos]
    sugeridos = _contactos_sugeridos(cuenta, msg).exclude(pk__in=ya)
    contacto_agenda = (vinculos[0].contacto if vinculos else None) or sugeridos.first()
    return render(
        request,
        "correo/mensaje.html",
        {
            "cuenta": cuenta,
            "m": msg,
            "vinculos": vinculos,
            "sugeridos": sugeridos,
            "form_vincular": VincularForm(
                initial={"contacto": sugeridos.first().pk if sugeridos.exists() else None}
            ),
            "form_responder": ResponderForm(),
            "fechas": _fechas_detectadas(msg, contacto_agenda),
            "eventos": Evento.objects.filter(correo_id=msg_id, usuario=request.user),
        },
    )


@requiere_cuenta
@require_POST
def vincular(request, cuenta, msg_id):
    form = VincularForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Elige un contacto.")
        return redirect("correo:mensaje", msg_id=msg_id)
    msg = gmail.obtener_mensaje(gmail.servicio(cuenta), msg_id)
    contacto = form.cleaned_data["contacto"]
    if _registrar_vinculo(request.user, cuenta, contacto, msg):
        messages.success(request, f"Correo vinculado a {contacto}.")
    else:
        messages.info(request, f"Ese correo ya estaba vinculado a {contacto}.")
    return redirect("correo:mensaje", msg_id=msg_id)


@requiere_cuenta
@require_POST
def responder(request, cuenta, msg_id):
    form = ResponderForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Escribe el texto de la respuesta.")
        return redirect("correo:mensaje", msg_id=msg_id)
    svc = gmail.servicio(cuenta)
    original = gmail.obtener_mensaje(svc, msg_id)
    destinatario = gmail.solo_email(original["responder_a"])
    if not destinatario:
        messages.error(request, "No se pudo determinar a quién responder.")
        return redirect("correo:mensaje", msg_id=msg_id)
    asunto = original["asunto"]
    if not asunto.lower().startswith("re:"):
        asunto = f"Re: {asunto}"
    enviado = gmail.enviar(
        svc,
        destinatario,
        asunto,
        form.cleaned_data["cuerpo"],
        hilo_id=original["hilo"],
        in_reply_to=original["message_id"],
        referencias=original["referencias"],
    )
    # La respuesta se vincula a los mismos contactos que el correo original.
    datos = {
        "id": enviado["id"],
        "hilo": enviado.get("threadId", original["hilo"]),
        "asunto": asunto,
        "remitente": cuenta.email,
        "para": destinatario,
        "fecha": timezone.now(),
    }
    contactos = Contacto.objects.filter(
        pk__in=CorreoVinculado.objects.filter(
            usuario=request.user, mensaje_id=msg_id
        ).values("contacto_id")
    )
    for c in contactos:
        _registrar_vinculo(request.user, cuenta, c, datos)
    messages.success(request, f"Respuesta enviada a {destinatario}.")
    return redirect("correo:bandeja")


@requiere_cuenta
def redactar(request, cuenta):
    if request.method == "POST":
        form = RedactarForm(request.POST)
        if form.is_valid():
            d = form.cleaned_data
            enviado = gmail.enviar(gmail.servicio(cuenta), d["para"], d["asunto"], d["cuerpo"])
            if d["contacto"]:
                _registrar_vinculo(
                    request.user,
                    cuenta,
                    d["contacto"],
                    {
                        "id": enviado["id"],
                        "hilo": enviado.get("threadId", ""),
                        "asunto": d["asunto"],
                        "remitente": cuenta.email,
                        "para": d["para"],
                        "fecha": timezone.now(),
                    },
                )
            messages.success(request, f"Correo enviado a {d['para']}.")
            return redirect("correo:bandeja")
    else:
        inicial = {}
        pk = request.GET.get("contacto", "")
        if pk.isdigit():
            c = Contacto.objects.filter(pk=int(pk)).first()
            if c:
                inicial = {"contacto": c.pk, "para": c.email}
        form = RedactarForm(initial=inicial)
    return render(request, "correo/redactar.html", {"cuenta": cuenta, "form": form})
