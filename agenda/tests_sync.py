"""Pruebas de la sincronización con Google Calendar, contra un Google simulado."""
import os
from copy import deepcopy
from datetime import date, datetime, time, timedelta, timezone as utc_tz
from unittest import mock

from cryptography.fernet import Fernet
from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from google.oauth2.credentials import Credentials
from googleapiclient.errors import HttpError

from contactos.models import Contacto
from correo import conf, gmail
from correo.models import CuentaGmail

from . import sync
from .models import Evento, GoogleBorrado

UTC = utc_tz.utc
T0 = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)  # viernes
ENTORNO = {
    "GOOGLE_CLIENT_ID": "id", "GOOGLE_CLIENT_SECRET": "secreto",
    "GMAIL_ENCRYPTION_KEY": Fernet.generate_key().decode(),
}


def http_error(status):
    return HttpError(mock.Mock(status=status, reason=f"error {status}"), b"{}")


class GoogleFalso:
    """Un Google Calendar de mentira: guarda eventos y registra las llamadas."""

    def __init__(self, reloj):
        self.reloj = reloj
        self.eventos, self.n, self.llamadas = {}, 0, []
        self.fallar = {}  # operación -> excepción que lanzar

    def _op(self, nombre, id=None):
        self.llamadas.append((nombre, id))
        if nombre in self.fallar:
            raise self.fallar[nombre]

    def _ts(self):
        return self.reloj().isoformat()

    def op(self, nombre):
        return [i for n, i in self.llamadas if n == nombre]

    # --- lo que usa la app
    def listar(self, svc, desde, hasta):
        self._op("listar")
        salida = []
        for e in self.eventos.values():
            if e["status"] == "cancelled":
                continue
            f = date.fromisoformat((e["start"].get("date") or e["start"]["dateTime"])[:10])
            if desde.date() <= f <= hasta.date():
                salida.append(deepcopy(e))
        return salida

    def obtener(self, svc, id):
        self._op("obtener", id)
        e = self.eventos.get(id)
        return deepcopy(e) if e else None

    def insertar(self, svc, cuerpo):
        self._op("insertar")
        self.n += 1
        e = deepcopy(cuerpo)
        e.update(id=f"g{self.n}", status="confirmed", updated=self._ts())
        self.eventos[e["id"]] = e
        return deepcopy(e)

    def parchear(self, svc, id, cuerpo):
        self._op("parchear", id)
        e = self.eventos.get(id)
        if e is None or e["status"] == "cancelled":
            raise http_error(404)
        for k, v in cuerpo.items():
            e[k] = {a: b for a, b in v.items() if b is not None} if k in ("start", "end") else v
        e["updated"] = self._ts()
        return deepcopy(e)

    def borrar(self, svc, id):
        self._op("borrar", id)
        if id in self.eventos:
            self.eventos[id]["status"] = "cancelled"

    # --- lo que haría el usuario directamente en Google
    def crear_remoto(self, titulo, fecha, hora="10:30", fin="11:30", **extra):
        self.n += 1
        e = {"id": f"g{self.n}", "status": "confirmed", "summary": titulo, "updated": self._ts()}
        if hora:
            e["start"] = {"dateTime": f"{fecha}T{hora}:00+01:00"}
            e["end"] = {"dateTime": f"{fecha}T{fin}:00+01:00"}
        else:
            e["start"] = {"date": fecha}
            e["end"] = {"date": extra.pop("fecha_fin", (date.fromisoformat(fecha) + timedelta(days=1)).isoformat())}
        e.update(extra)
        self.eventos[e["id"]] = e
        return e["id"]

    def editar_remoto(self, id, **cambios):
        self.eventos[id].update(cambios)
        self.eventos[id]["updated"] = self._ts()


# --------------------------------------------------------------- conversión

class ConversionTests(SimpleTestCase):
    def test_a_google_con_hora(self):
        e = Evento(pk=5, titulo="Cita", tipo="vista", fecha=date(2026, 12, 15), hora=time(10, 30),
                   hora_fin=time(11, 15), lugar="Juzgado", descripcion="Notas")
        c = sync.a_google(e)
        self.assertEqual(c["start"]["dateTime"], "2026-12-15T10:30:00+01:00")
        self.assertEqual(c["end"]["dateTime"], "2026-12-15T11:15:00+01:00")
        self.assertEqual((c["summary"], c["location"], c["description"]), ("Cita", "Juzgado", "Notas"))
        self.assertEqual(c["extendedProperties"]["private"], {"despacho_id": "5", "despacho_tipo": "vista"})
        self.assertNotIn("attendees", c)  # nunca se invita a nadie

    def test_a_google_sin_hora_fin_dura_una_hora(self):
        c = sync.a_google(Evento(pk=1, titulo="x", fecha=date(2026, 12, 15), hora=time(17, 0)))
        self.assertEqual(c["end"]["dateTime"], "2026-12-15T18:00:00+01:00")

    def test_a_google_todo_el_dia_y_parche_vacia_lo_anterior(self):
        e = Evento(pk=1, titulo="Plazo", fecha=date(2026, 12, 31))
        self.assertEqual(sync.a_google(e)["end"], {"date": "2027-01-01"})
        p = sync.a_google(e, parche=True)
        self.assertIsNone(p["start"]["dateTime"])
        con_hora = sync.a_google(Evento(pk=1, titulo="x", fecha=date(2026, 12, 15), hora=time(9, 0)), parche=True)
        self.assertIsNone(con_hora["start"]["date"])

    def test_a_google_horario_de_verano(self):
        c = sync.a_google(Evento(pk=1, titulo="x", fecha=date(2027, 7, 15), hora=time(10, 0)))
        self.assertTrue(c["start"]["dateTime"].endswith("+02:00"))

    def test_desde_google(self):
        f = sync.desde_google({"summary": "Reunión", "location": "Despacho", "description": "Tema",
            "start": {"dateTime": "2026-12-15T09:30:00Z"}, "end": {"dateTime": "2026-12-15T10:30:00Z"}})
        self.assertEqual((f["fecha"], f["hora"], f["hora_fin"]), (date(2026, 12, 15), time(10, 30), time(11, 30)))
        self.assertEqual((f["titulo"], f["lugar"], f["descripcion"]), ("Reunión", "Despacho", "Tema"))
        d = sync.desde_google({"summary": "Plazo", "start": {"date": "2026-12-18"}, "end": {"date": "2026-12-19"}})
        self.assertEqual((d["fecha"], d["hora"]), (date(2026, 12, 18), None))
        self.assertEqual(sync.desde_google({"start": {"date": "2026-12-18"}, "end": {"date": "2026-12-19"}})["titulo"], "(sin título)")

    def test_desde_google_hasta_medianoche_es_valido(self):
        f = sync.desde_google({"summary": "x", "start": {"dateTime": "2026-12-15T22:00:00+01:00"},
                               "end": {"dateTime": "2026-12-16T00:00:00+01:00"}})
        self.assertEqual((f["hora"], f["hora_fin"]), (time(22, 0), None))

    def test_desde_google_no_importa(self):
        casos = {
            "cancelado": {"status": "cancelled", "start": {"date": "2026-12-18"}, "end": {"date": "2026-12-19"}},
            "varios días": {"summary": "x", "start": {"date": "2026-12-18"}, "end": {"date": "2026-12-21"}},
            "cruza medianoche": {"summary": "x", "start": {"dateTime": "2026-12-15T22:00:00+01:00"}, "end": {"dateTime": "2026-12-16T02:00:00+01:00"}},
            "rechazado": {"summary": "x", "start": {"date": "2026-12-18"}, "end": {"date": "2026-12-19"},
                          "attendees": [{"self": True, "responseStatus": "declined"}]},
            "cumpleaños": {"summary": "x", "eventType": "birthday", "start": {"date": "2026-12-18"}, "end": {"date": "2026-12-19"}},
            "sin fecha": {"summary": "x"},
        }
        for nombre, item in casos.items():
            self.assertIsNone(sync.desde_google(item), nombre)

    def test_texto_largo_se_recorta(self):
        f = sync.desde_google({"summary": "t" * 500, "description": "d" * 9000, "start": {"date": "2026-12-18"}, "end": {"date": "2026-12-19"}})
        self.assertEqual((len(f["titulo"]), len(f["descripcion"])), (200, 5000))


# ------------------------------------------------------------ sincronización

class Base(TestCase):
    def setUp(self):
        p = mock.patch.dict(os.environ, ENTORNO)
        p.start()
        self.addCleanup(p.stop)
        U = get_user_model()
        self.user = U.objects.create_user("abogado", password="x")
        self.otro = U.objects.create_user("otro", password="x")
        self.client.force_login(self.user)
        self.ahora = T0
        self.ana = Contacto.objects.create(nombre="Ana", apellidos="López", email="ana@cliente.es")
        self.cuenta = self.cuenta_para(self.user)
        self.fake = GoogleFalso(lambda: self.ahora)
        self.servicios = []

        def servicio(cuenta):
            self.servicios.append(cuenta.usuario_id)
            return object()

        for p in (
            mock.patch("django.utils.timezone.now", side_effect=lambda: self.ahora),
            mock.patch.multiple(
                "agenda.google", servicio=servicio, listar=self.fake.listar, obtener=self.fake.obtener,
                insertar=self.fake.insertar, parchear=self.fake.parchear, borrar=self.fake.borrar),
        ):
            p.start()
            self.addCleanup(p.stop)

    def cuenta_para(self, usuario, calendario=True, activo=True):
        creds = Credentials(token="t", refresh_token="r", client_id="c", client_secret="s",
                            token_uri="https://oauth2.googleapis.com/token")
        c = CuentaGmail(usuario=usuario, email=f"{usuario.username}@gmail.com",
                        permisos=" ".join(conf.SCOPES if calendario else conf.SCOPES_GMAIL),
                        calendario_activo=activo)
        c.guardar_credenciales(creds)
        c.save()
        return c

    def avanzar(self, **kw):
        self.ahora += timedelta(**kw)

    def datos(self, **extra):
        d = {"titulo": "Reunión con Ana", "tipo": "reunion", "fecha": "2026-12-15", "hora": "10:30",
             "contacto": self.ana.pk}
        d.update(extra)
        return d

    def crear(self, **extra):
        self.client.post(reverse("agenda:crear"), self.datos(**extra))
        return Evento.objects.latest("id")

    def mensajes(self, respuesta):
        return [str(m) for m in respuesta.context["messages"]]

    def sincronizar(self):
        return sync.sincronizar(CuentaGmail.objects.get(usuario=self.user))


class EnvioTests(Base):
    def test_crear_evento_lo_envia_a_google(self):
        e = self.crear()
        self.assertEqual(len(self.fake.eventos), 1)
        g = self.fake.eventos[e.google_id]
        self.assertEqual(g["summary"], "Reunión con Ana")
        self.assertEqual(g["start"]["dateTime"], "2026-12-15T10:30:00+01:00")
        self.assertFalse(e.google_pendiente)
        self.assertIsNotNone(e.google_actualizado)

    def test_editar_actualiza_el_mismo_evento_y_no_se_reimporta(self):
        e = self.crear()
        self.avanzar(minutes=5)
        self.client.post(reverse("agenda:editar", args=[e.pk]), self.datos(titulo="Cambiado", hora="12:00"))
        self.assertEqual(len(self.fake.eventos), 1)
        self.assertEqual(self.fake.eventos[e.google_id]["summary"], "Cambiado")
        self.assertEqual(self.fake.eventos[e.google_id]["start"]["dateTime"], "2026-12-15T12:00:00+01:00")
        self.avanzar(minutes=5)
        stats = self.sincronizar()
        self.assertEqual((Evento.objects.count(), stats["nuevos"], stats["actualizados"]), (1, 0, 0))

    def test_quitar_la_hora_lo_convierte_en_todo_el_dia_en_google(self):
        e = self.crear()
        self.client.post(reverse("agenda:editar", args=[e.pk]), self.datos(hora=""))
        self.assertEqual(self.fake.eventos[e.google_id]["start"], {"date": "2026-12-15"})

    def test_borrar_borra_en_google(self):
        e = self.crear()
        self.client.post(reverse("agenda:borrar", args=[e.pk]))
        self.assertFalse(Evento.objects.exists())
        self.assertEqual(self.fake.eventos[e.google_id]["status"], "cancelled")

    def test_borrado_fallido_se_reintenta_y_no_se_reimporta(self):
        e = self.crear()
        gid = e.google_id
        self.fake.fallar["borrar"] = http_error(500)
        r = self.client.post(reverse("agenda:borrar", args=[e.pk]), follow=True)
        self.assertTrue(GoogleBorrado.objects.filter(google_id=gid).exists())
        self.assertTrue(any("próxima sincronización" in m for m in self.mensajes(r)))
        self.fake.fallar.clear()
        self.sincronizar()
        self.assertEqual(self.fake.eventos[gid]["status"], "cancelled")
        self.assertFalse(GoogleBorrado.objects.exists())
        self.assertFalse(Evento.objects.exists())

    def test_fallo_al_enviar_no_pierde_el_evento_y_se_reintenta(self):
        self.fake.fallar["insertar"] = ConnectionError("sin red")
        r = self.client.post(reverse("agenda:crear"), self.datos(), follow=True)
        e = Evento.objects.get()
        self.assertTrue(e.google_pendiente)
        self.assertEqual(e.google_id, "")
        self.assertTrue(any("no se pudo enviar" in m for m in self.mensajes(r)))
        self.fake.fallar.clear()
        self.avanzar(minutes=1)
        self.assertEqual(self.sincronizar()["enviados"], 1)
        e.refresh_from_db()
        self.assertTrue(e.google_id)
        self.assertFalse(e.google_pendiente)
        self.assertEqual(len(self.fake.eventos), 1)

    def test_sin_sincronizacion_no_se_llama_a_google(self):
        CuentaGmail.objects.filter(pk=self.cuenta.pk).update(calendario_activo=False)
        self.crear()
        self.assertEqual(self.fake.llamadas, [])
        self.assertEqual(Evento.objects.count(), 1)

    def test_sin_permiso_de_calendario_no_se_llama_a_google(self):
        CuentaGmail.objects.filter(pk=self.cuenta.pk).update(permisos=" ".join(conf.SCOPES_GMAIL))
        self.crear()
        self.assertEqual(self.fake.llamadas, [])

    def test_otro_usuario_que_edita_usa_las_credenciales_del_dueno(self):
        e = self.crear()
        self.cuenta_para(self.otro)
        self.client.force_login(self.otro)
        self.servicios.clear()
        self.client.post(reverse("agenda:editar", args=[e.pk]), self.datos(titulo="Editado por otro"))
        self.assertEqual(self.servicios, [self.user.pk])
        self.assertEqual(self.fake.eventos[e.google_id]["summary"], "Editado por otro")

    def test_evento_ajeno_en_google_queda_bloqueado(self):
        e = self.crear()
        self.fake.fallar["parchear"] = http_error(403)
        r = self.client.post(reverse("agenda:editar", args=[e.pk]), self.datos(titulo="X"), follow=True)
        e.refresh_from_db()
        self.assertTrue(e.no_enviar)
        self.assertEqual(e.titulo, "X")
        self.assertTrue(any("de otra persona" in m for m in self.mensajes(r)))

    def test_evento_borrado_en_google_se_recrea_si_se_edita_en_la_app(self):
        e = self.crear()
        self.fake.eventos[e.google_id]["status"] = "cancelled"
        self.client.post(reverse("agenda:editar", args=[e.pk]), self.datos(titulo="Otra vez"))
        e.refresh_from_db()
        self.assertEqual(self.fake.eventos[e.google_id]["summary"], "Otra vez")
        self.assertEqual(self.fake.eventos[e.google_id]["status"], "confirmed")

    def test_eventos_sin_dueno_no_se_envian(self):
        Evento.objects.create(titulo="Semilla", fecha=date(2026, 12, 15))
        self.sincronizar()
        self.assertEqual(self.fake.op("insertar"), [])

    def test_fuera_de_la_ventana_no_se_envia(self):
        Evento.objects.create(titulo="Lejano", fecha=date(2027, 12, 15), usuario=self.user)
        Evento.objects.create(titulo="Antiguo", fecha=date(2026, 6, 1), usuario=self.user)
        Evento.objects.create(titulo="Cercano", fecha=date(2026, 12, 20), usuario=self.user)
        self.assertEqual(self.sincronizar()["enviados"], 1)

    def test_hora_de_fin_por_defecto_no_se_convierte_en_real(self):
        e = self.crear()  # sin hora_fin: en Google dura 1 h
        self.avanzar(minutes=5)
        self.fake.editar_remoto(e.google_id, summary="Título nuevo")
        self.avanzar(minutes=5)
        self.sincronizar()
        e.refresh_from_db()
        self.assertEqual((e.titulo, e.hora_fin), ("Título nuevo", None))


class ImportacionTests(Base):
    def test_trae_eventos_de_google_como_privados(self):
        self.fake.crear_remoto("Dentista", "2026-12-16", "09:30", "10:00")
        self.fake.crear_remoto("Cita con Ana", "2026-12-17", "12:00", "13:00",
                               attendees=[{"email": "ANA@cliente.es"}, {"email": "yo@gmail.com", "self": True}])
        stats = self.sincronizar()
        self.assertEqual(stats["nuevos"], 2)
        d = Evento.objects.get(titulo="Dentista")
        self.assertEqual((d.origen, d.privado, d.tipo, d.usuario, d.hora, d.no_enviar), ("google", True, "otro", self.user, time(9, 30), False))
        self.assertEqual(Evento.objects.get(titulo="Cita con Ana").contacto, self.ana)
        self.assertEqual(self.fake.op("insertar"), [])  # lo importado no se reenvía

    def test_sincronizar_dos_veces_no_duplica(self):
        self.fake.crear_remoto("Dentista", "2026-12-16")
        self.sincronizar()
        self.avanzar(minutes=1)
        stats = self.sincronizar()
        self.assertEqual((Evento.objects.count(), stats["nuevos"], stats["actualizados"]), (1, 0, 0))

    def test_los_privados_solo_los_ve_su_dueno(self):
        self.fake.crear_remoto("Dentista", "2026-12-16")
        self.sincronizar()
        e = Evento.objects.get()
        r = self.client.get(reverse("agenda:mes"), {"mes": "2026-12"})
        self.assertEqual(sum(len(d["eventos"]) for s in r.context["semanas"] for d in s), 1)
        self.client.force_login(self.otro)
        r = self.client.get(reverse("agenda:mes"), {"mes": "2026-12"})
        self.assertEqual(sum(len(d["eventos"]) for s in r.context["semanas"] for d in s), 0)
        self.assertEqual(list(r.context["proximos"]), [])
        self.assertEqual(self.client.get(reverse("agenda:editar", args=[e.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("agenda:borrar", args=[e.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("agenda:hecho", args=[e.pk])).status_code, 404)
        self.assertTrue(Evento.objects.filter(pk=e.pk).exists())

    def test_compartir_un_evento_importado(self):
        self.fake.crear_remoto("Reunión de equipo", "2026-12-16")
        self.sincronizar()
        e = Evento.objects.get()
        self.client.post(reverse("agenda:editar", args=[e.pk]), self.datos(titulo="Reunión de equipo", fecha="2026-12-16", privado=""))
        self.client.force_login(self.otro)
        self.assertEqual(self.client.get(reverse("agenda:editar", args=[e.pk])).status_code, 200)

    def test_solo_el_dueno_cambia_la_privacidad(self):
        e = self.crear()
        self.client.force_login(self.otro)
        self.client.post(reverse("agenda:editar", args=[e.pk]), self.datos(privado="on"))
        e.refresh_from_db()
        self.assertFalse(e.privado)
        self.client.force_login(self.user)
        self.client.post(reverse("agenda:editar", args=[e.pk]), self.datos(privado="on"))
        e.refresh_from_db()
        self.assertTrue(e.privado)

    def test_cambio_en_google_actualiza_la_app_y_conserva_lo_local(self):
        gid = self.fake.crear_remoto("Dentista", "2026-12-16", "09:30", "10:00")
        self.sincronizar()
        Evento.objects.update(contacto=self.ana, tipo="llamada")
        self.avanzar(minutes=5)
        self.fake.editar_remoto(gid, summary="Dentista (cambiado)", start={"dateTime": "2026-12-17T11:00:00+01:00"}, end={"dateTime": "2026-12-17T11:30:00+01:00"})
        self.avanzar(minutes=5)
        self.assertEqual(self.sincronizar()["actualizados"], 1)
        e = Evento.objects.get()
        self.assertEqual((e.titulo, e.fecha, e.hora, e.contacto, e.tipo), ("Dentista (cambiado)", date(2026, 12, 17), time(11, 0), self.ana, "llamada"))

    def test_borrado_en_google_borra_en_la_app(self):
        gid = self.fake.crear_remoto("Dentista", "2026-12-16")
        self.sincronizar()
        self.fake.eventos[gid]["status"] = "cancelled"
        self.assertEqual(self.sincronizar()["borrados"], 1)
        self.assertFalse(Evento.objects.exists())

    def test_evento_movido_fuera_de_la_ventana_se_actualiza_no_se_borra(self):
        gid = self.fake.crear_remoto("Dentista", "2026-12-16")
        self.sincronizar()
        self.avanzar(minutes=5)
        self.fake.editar_remoto(gid, start={"date": "2027-09-01"}, end={"date": "2027-09-02"})
        self.sincronizar()
        self.assertEqual(Evento.objects.get().fecha, date(2027, 9, 1))

    def test_no_se_importan_varios_dias_rechazados_ni_cumpleanos(self):
        self.fake.crear_remoto("Vacaciones", "2026-12-20", None, fecha_fin="2026-12-27")
        self.fake.crear_remoto("Rechazado", "2026-12-21", attendees=[{"self": True, "responseStatus": "declined"}])
        self.fake.crear_remoto("Cumple", "2026-12-22", None, eventType="birthday")
        self.fake.crear_remoto("Fuera de ventana", "2027-08-01")
        stats = self.sincronizar()
        self.assertEqual((stats["nuevos"], Evento.objects.count()), (0, 0))

    def test_instancia_periodica_no_se_envia_ni_se_reimporta(self):
        gid = self.fake.crear_remoto("Semanal", "2026-12-16", recurringEventId="base")
        self.sincronizar()
        e = Evento.objects.get()
        self.assertTrue(e.no_enviar)
        self.client.post(reverse("agenda:editar", args=[e.pk]), self.datos(titulo="Local", fecha="2026-12-16"))
        self.assertEqual(self.fake.op("parchear"), [])
        self.client.post(reverse("agenda:borrar", args=[e.pk]))
        self.assertEqual(self.fake.op("borrar"), [])
        self.assertEqual(self.fake.eventos[gid]["status"], "confirmed")
        self.avanzar(minutes=5)
        self.sincronizar()
        self.assertFalse(Evento.objects.exists())
        self.assertEqual(self.fake.op("borrar"), [])


class ConflictoTests(Base):
    def importar(self):
        gid = self.fake.crear_remoto("Original", "2026-12-16", "09:00", "10:00")
        self.sincronizar()
        return gid, Evento.objects.get()

    def test_gana_lo_local_si_es_mas_reciente(self):
        gid, e = self.importar()
        self.avanzar(minutes=5)
        self.fake.editar_remoto(gid, summary="Remoto")
        self.avanzar(minutes=5)
        self.fake.fallar["parchear"] = ConnectionError()
        self.client.post(reverse("agenda:editar", args=[e.pk]), self.datos(titulo="Local", fecha="2026-12-16", hora="09:00"))
        self.fake.fallar.clear()
        self.avanzar(minutes=5)
        self.sincronizar()
        e.refresh_from_db()
        self.assertEqual((e.titulo, self.fake.eventos[gid]["summary"]), ("Local", "Local"))
        self.assertFalse(e.google_pendiente)

    def test_gana_lo_remoto_si_es_mas_reciente(self):
        gid, e = self.importar()
        self.avanzar(minutes=5)
        self.fake.fallar["parchear"] = ConnectionError()
        self.client.post(reverse("agenda:editar", args=[e.pk]), self.datos(titulo="Local", fecha="2026-12-16", hora="09:00"))
        self.fake.fallar.clear()
        self.avanzar(minutes=5)
        self.fake.editar_remoto(gid, summary="Remoto")
        self.avanzar(minutes=5)
        self.sincronizar()
        e.refresh_from_db()
        self.assertEqual((e.titulo, self.fake.eventos[gid]["summary"]), ("Remoto", "Remoto"))
        self.assertFalse(e.google_pendiente)


class DesconexionTests(Base):
    def test_reconectar_vuelve_a_enlazar_sin_duplicar(self):
        e = self.crear()
        gid = e.google_id
        sync.al_desconectar(self.user)
        e.refresh_from_db()
        self.assertEqual(e.google_id, "")
        self.avanzar(minutes=5)
        self.sincronizar()
        e.refresh_from_db()
        self.assertEqual((e.google_id, len(self.fake.eventos), Evento.objects.count()), (gid, 1, 1))

    def test_al_desconectar_se_borra_lo_privado_y_se_conserva_lo_compartido_o_vinculado(self):
        self.fake.crear_remoto("Privado", "2026-12-16")
        self.fake.crear_remoto("Compartido", "2026-12-17")
        self.fake.crear_remoto("Con contacto", "2026-12-18")
        self.sincronizar()
        Evento.objects.filter(titulo="Compartido").update(privado=False)
        Evento.objects.filter(titulo="Con contacto").update(contacto=self.ana)
        sync.al_desconectar(self.user)
        self.assertEqual(sorted(Evento.objects.values_list("titulo", flat=True)), ["Compartido", "Con contacto"])
        self.assertEqual(set(Evento.objects.values_list("origen", flat=True)), {"app"})

    def test_la_vista_desconectar_limpia_y_los_borrados_pendientes_sobreviven(self):
        self.fake.crear_remoto("Privado", "2026-12-16")
        self.sincronizar()
        GoogleBorrado.objects.create(usuario=self.user, google_id="zzz")
        with mock.patch("correo.views.oauth.revocar"):
            self.client.post(reverse("correo:desconectar"))
        self.assertFalse(Evento.objects.exists())
        self.assertTrue(GoogleBorrado.objects.exists())


class VistasSyncTests(Base):
    def test_boton_sincronizar(self):
        self.fake.crear_remoto("Dentista", "2026-12-16")
        e = Evento.objects.create(titulo="Mío", fecha=date(2026, 12, 20), usuario=self.user)
        r = self.client.post(reverse("agenda:sincronizar"), follow=True)
        self.assertTrue(any("1 traídos de Google" in m and "1 enviados a Google" in m for m in self.mensajes(r)))
        self.assertEqual(self.client.get(reverse("agenda:sincronizar")).status_code, 405)
        self.client.logout()
        self.assertEqual(self.client.post(reverse("agenda:sincronizar")).status_code, 302)

    def test_boton_sincronizar_redireccion_segura(self):
        r = self.client.post(reverse("agenda:sincronizar"), {"next": "https://malo.example/"})
        self.assertRedirects(r, reverse("agenda:mes"), fetch_redirect_response=False)

    def test_boton_sincronizar_sin_activar(self):
        CuentaGmail.objects.filter(pk=self.cuenta.pk).update(calendario_activo=False)
        r = self.client.post(reverse("agenda:sincronizar"), follow=True)
        self.assertTrue(any("no está activada" in m for m in self.mensajes(r)))
        self.assertEqual(self.fake.llamadas, [])

    def test_sincronizacion_automatica_al_abrir_con_limite_de_tiempo(self):
        self.client.get(reverse("agenda:mes"))
        self.assertEqual(len(self.fake.op("listar")), 1)
        self.avanzar(minutes=5)
        self.client.get(reverse("agenda:mes"))
        self.assertEqual(len(self.fake.op("listar")), 1)
        self.avanzar(minutes=6)
        self.client.get(reverse("agenda:mes"))
        self.assertEqual(len(self.fake.op("listar")), 2)

    def test_error_de_google_se_muestra_y_no_rompe_la_agenda(self):
        self.fake.fallar["listar"] = http_error(403)
        r = self.client.get(reverse("agenda:mes"))
        self.assertEqual(r.status_code, 200)
        self.assertTrue(any("403" in m for m in self.mensajes(r)))
        self.assertIn("403", CuentaGmail.objects.get().calendario_error)
        self.avanzar(minutes=1)
        self.client.get(reverse("agenda:mes"))  # no reintenta en cada carga
        self.assertEqual(len(self.fake.op("listar")), 1)

    def test_error_de_red_inesperado(self):
        self.fake.fallar["listar"] = ConnectionError("caído")
        stats, error = sync.sincronizar_seguro(self.user)
        self.assertIsNone(stats)
        self.assertIn("No se pudo conectar", error)

    def test_permiso_revocado_borra_la_cuenta(self):
        with mock.patch("agenda.google.servicio", side_effect=gmail.CuentaDesconectada):
            stats, error = sync.sincronizar_seguro(self.user)
        self.assertIn("Vuelve a conectarla", error)
        self.assertFalse(CuentaGmail.objects.exists())

    def test_estado_en_la_pagina(self):
        self.assertEqual(self.client.get(reverse("agenda:mes")).context["estado_google"], "activo")
        CuentaGmail.objects.update(calendario_activo=False)
        self.assertEqual(self.client.get(reverse("agenda:mes")).context["estado_google"], "desactivado")
        CuentaGmail.objects.update(permisos=" ".join(conf.SCOPES_GMAIL))
        self.assertEqual(self.client.get(reverse("agenda:mes")).context["estado_google"], "sin_permiso")
        CuentaGmail.objects.all().delete()
        self.assertEqual(self.client.get(reverse("agenda:mes")).context["estado_google"], "sin_cuenta")
