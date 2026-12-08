import calendar
from collections import defaultdict
from datetime import date, timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST
from django.views.generic import CreateView, DeleteView, UpdateView

from contactos.models import Accion, Contacto
from correo.models import CuentaGmail

from . import sync
from .forms import EventoForm
from .models import Evento

MESES = [
    "enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
    "agosto", "septiembre", "octubre", "noviembre", "diciembre",
]
VERBO = {"reunion": "reunión", "llamada": "llamada", "plazo": "plazo", "vista": "vista", "otro": "evento"}
TIPO_ACCION = {"reunion": Accion.Tipo.REUNION, "llamada": Accion.Tipo.LLAMADA}


def _mes_de(texto, hoy):
    try:
        anio, mes = (int(x) for x in texto.split("-"))
        return date(anio, mes, 1)
    except (ValueError, AttributeError):
        return hoy.replace(day=1)


def _mes_mas(d, n):
    indice = d.year * 12 + d.month - 1 + n
    return date(indice // 12, indice % 12 + 1, 1)


@login_required
def mes(request):
    hoy = timezone.localdate()
    cuenta = CuentaGmail.objects.filter(usuario=request.user).first()
    if cuenta and cuenta.calendario_activo and cuenta.tiene_calendario and sync.toca_sincronizar(cuenta):
        _, error = sync.sincronizar_seguro(request.user)
        if error:
            messages.error(request, error)
        cuenta = CuentaGmail.objects.filter(usuario=request.user).first()
    visibles = Evento.objects.visibles_para(request.user)
    primero = _mes_de(request.GET.get("mes", ""), hoy)
    semanas_fechas = calendar.Calendar(firstweekday=0).monthdatescalendar(
        primero.year, primero.month
    )
    inicio, fin = semanas_fechas[0][0], semanas_fechas[-1][-1]
    por_dia = defaultdict(list)
    for e in visibles.filter(fecha__range=(inicio, fin)).select_related("contacto"):
        por_dia[e.fecha].append(e)
    semanas = [
        [
            {
                "fecha": d,
                "en_mes": d.month == primero.month,
                "es_hoy": d == hoy,
                "eventos": por_dia.get(d, []),
            }
            for d in semana
        ]
        for semana in semanas_fechas
    ]
    proximos = visibles.filter(completado=False, fecha__gte=hoy).select_related("contacto")[:10]
    vencidos = visibles.filter(
        tipo=Evento.Tipo.PLAZO, completado=False, fecha__lt=hoy
    ).select_related("contacto")
    return render(
        request,
        "agenda/mes.html",
        {
            "semanas": semanas,
            "titulo_mes": f"{MESES[primero.month - 1]} {primero.year}",
            "anterior": _mes_mas(primero, -1).strftime("%Y-%m"),
            "siguiente": _mes_mas(primero, 1).strftime("%Y-%m"),
            "es_mes_actual": primero == hoy.replace(day=1),
            "proximos": proximos,
            "vencidos": vencidos,
            "hoy": hoy,
            "cuenta_google": cuenta,
            "estado_google": _estado_google(cuenta),
        },
    )


def _estado_google(cuenta):
    if cuenta is None:
        return "sin_cuenta"
    if not cuenta.tiene_calendario:
        return "sin_permiso"
    return "activo" if cuenta.calendario_activo else "desactivado"


def _volver_a(evento):
    return f"{reverse('agenda:mes')}?mes={evento.fecha:%Y-%m}"


class EventoCreateView(LoginRequiredMixin, CreateView):
    model = Evento
    form_class = EventoForm
    template_name = "agenda/evento_form.html"

    def get_initial(self):
        g = self.request.GET
        inicial = {
            "titulo": g.get("titulo", "")[:200],
            "tipo": g.get("tipo") if g.get("tipo") in Evento.Tipo.values else Evento.Tipo.REUNION,
            "fecha": g.get("fecha", ""),
            "hora": g.get("hora", ""),
            "correo_id": g.get("correo_id", ""),
            "correo_asunto": g.get("correo_asunto", "")[:300],
        }
        pk = g.get("contacto", "")
        if pk.isdigit() and Contacto.objects.filter(pk=int(pk)).exists():
            inicial["contacto"] = int(pk)
        return inicial

    def get_form_kwargs(self):
        return {**super().get_form_kwargs(), "usuario": self.request.user}

    def form_valid(self, form):
        form.instance.usuario = self.request.user
        respuesta = super().form_valid(form)
        e = self.object
        aviso = sync.enviar_cambio(e)
        if aviso:
            messages.warning(self.request, aviso)
        if e.contacto:
            cuando = f"{e.fecha:%d/%m/%Y}" + (f" a las {e.hora:%H:%M}" if e.hora else "")
            Accion.objects.create(
                contacto=e.contacto,
                tipo=TIPO_ACCION.get(e.tipo, Accion.Tipo.OTRO),
                descripcion=f"Agendada {VERBO[e.tipo]}: «{e.titulo}» el {cuando}.",
                usuario=self.request.user,
                automatica=True,
            )
        return respuesta

    def get_success_url(self):
        return _volver_a(self.object)


class EventoUpdateView(LoginRequiredMixin, UpdateView):
    form_class = EventoForm
    template_name = "agenda/evento_form.html"

    def get_queryset(self):
        return Evento.objects.visibles_para(self.request.user)

    def get_form_kwargs(self):
        return {**super().get_form_kwargs(), "usuario": self.request.user}

    def form_valid(self, form):
        respuesta = super().form_valid(form)
        aviso = sync.enviar_cambio(self.object)
        if aviso:
            messages.warning(self.request, aviso)
        return respuesta

    def get_success_url(self):
        return _volver_a(self.object)


class EventoDeleteView(LoginRequiredMixin, DeleteView):
    template_name = "agenda/evento_confirm_delete.html"
    success_url = reverse_lazy("agenda:mes")

    def get_queryset(self):
        return Evento.objects.visibles_para(self.request.user)

    def form_valid(self, form):
        aviso = sync.al_borrar(self.object)
        respuesta = super().form_valid(form)
        if aviso:
            messages.warning(self.request, aviso)
        return respuesta


@login_required
@require_POST
def alternar_hecho(request, pk):
    evento = get_object_or_404(Evento.objects.visibles_para(request.user), pk=pk)
    evento.completado = not evento.completado
    evento.save(update_fields=["completado"])
    destino = request.POST.get("next", "")
    if not url_has_allowed_host_and_scheme(destino, allowed_hosts={request.get_host()}):
        destino = _volver_a(evento)
    return redirect(destino)


@login_required
@require_POST
def sincronizar(request):
    stats, error = sync.sincronizar_seguro(request.user)
    if error:
        messages.error(request, error)
    elif stats is None:
        messages.info(
            request,
            "La sincronización con Google Calendar no está activada. Puedes activarla en Correo → Cuenta.",
        )
    else:
        partes = [
            f"{stats[k]} {texto}"
            for k, texto in (
                ("nuevos", "traídos de Google"),
                ("actualizados", "actualizados"),
                ("borrados", "borrados"),
                ("enviados", "enviados a Google"),
            )
            if stats[k]
        ]
        messages.success(request, "Sincronizado: " + ", ".join(partes) + "." if partes else "Sincronizado. Todo estaba al día.")
    destino = request.POST.get("next", "")
    if not url_has_allowed_host_and_scheme(destino, allowed_hosts={request.get_host()}):
        destino = reverse("agenda:mes")
    return redirect(destino)
