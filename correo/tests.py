import base64
import os
from datetime import datetime, timezone
from unittest import mock
from urllib.parse import parse_qs, urlparse

from cryptography.fernet import Fernet
from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from google.oauth2.credentials import Credentials

from contactos.models import Accion, Contacto

from . import cifrado, conf, gmail
from .models import CorreoVinculado, CuentaGmail

ENTORNO = {
    "GOOGLE_CLIENT_ID": "id-de-prueba.apps.googleusercontent.com",
    "GOOGLE_CLIENT_SECRET": "secreto-de-prueba",
    "GMAIL_ENCRYPTION_KEY": Fernet.generate_key().decode(),
}


def b64(texto, codec="utf-8"):
    return base64.urlsafe_b64encode(texto.encode(codec)).decode().rstrip("=")


class ConEntorno:
    def setUp(self):
        super().setUp()
        p = mock.patch.dict(os.environ, ENTORNO)
        p.start()
        self.addCleanup(p.stop)


# ------------------------------------------------------------------ puros

class CifradoTests(ConEntorno, SimpleTestCase):
    def test_ida_y_vuelta(self):
        self.assertEqual(cifrado.descifrar(cifrado.cifrar("hola")), "hola")
        self.assertNotIn("hola", cifrado.cifrar("hola"))

    def test_clave_distinta_no_descifra(self):
        token = cifrado.cifrar("secreto")
        with mock.patch.dict(os.environ, {"GMAIL_ENCRYPTION_KEY": Fernet.generate_key().decode()}):
            with self.assertRaises(ValueError):
                cifrado.descifrar(token)

    def test_sin_clave(self):
        with mock.patch.dict(os.environ, {"GMAIL_ENCRYPTION_KEY": ""}):
            with self.assertRaises(conf.ConfiguracionIncompleta):
                cifrado.cifrar("x")
        with mock.patch.dict(os.environ, {"GMAIL_ENCRYPTION_KEY": "no-es-una-clave"}):
            with self.assertRaises(conf.ConfiguracionIncompleta):
                cifrado.cifrar("x")


class InterpretacionTests(SimpleTestCase):
    def test_multipart_prefiere_texto_plano_y_lista_adjuntos(self):
        payload = {
            "mimeType": "multipart/mixed",
            "parts": [
                {
                    "mimeType": "multipart/alternative",
                    "parts": [
                        {"mimeType": "text/plain", "body": {"data": b64("Hola Ana")}},
                        {"mimeType": "text/html", "body": {"data": b64("<p>Hola <b>Ana</b></p>")}},
                    ],
                },
                {"mimeType": "application/pdf", "filename": "contrato.pdf", "body": {"attachmentId": "A1"}},
            ],
        }
        texto, adjuntos = gmail.extraer_cuerpo(payload)
        self.assertEqual(texto, "Hola Ana")
        self.assertEqual(adjuntos, ["contrato.pdf"])

    def test_solo_html_se_convierte_y_no_conserva_scripts(self):
        html = "<html><head><style>p{}</style></head><body><script>alert(1)</script><p>Línea 1</p><p>Línea&nbsp;2 &amp; más</p></body></html>"
        texto, _ = gmail.extraer_cuerpo({"mimeType": "text/html", "body": {"data": b64(html)}})
        self.assertNotIn("alert", texto)
        self.assertNotIn("<", texto)
        self.assertIn("Línea 1", texto)
        self.assertIn("& más", texto)

    def test_charset_latin1(self):
        parte = {
            "mimeType": "text/plain",
            "headers": [{"name": "Content-Type", "value": 'text/plain; charset="iso-8859-1"'}],
            "body": {"data": b64("Señor Peña", "latin-1")},
        }
        texto, _ = gmail.extraer_cuerpo(parte)
        self.assertEqual(texto, "Señor Peña")

    def test_resumen(self):
        r = gmail._resumen(
            {
                "id": "abc",
                "threadId": "h1",
                "internalDate": "1764806400000",
                "labelIds": ["INBOX", "UNREAD"],
                "snippet": "Buenas",
                "payload": {"headers": [{"name": "From", "value": "Ana <ana@x.es>"}, {"name": "Subject", "value": "Cita"}]},
            }
        )
        self.assertTrue(r["no_leido"])
        self.assertEqual(r["asunto"], "Cita")
        self.assertEqual(r["fecha"], datetime(2025, 12, 4, 0, 0, tzinfo=timezone.utc))

    def test_enviar_construye_mensaje_seguro(self):
        svc = mock.MagicMock()
        enviar = svc.users.return_value.messages.return_value.send
        enviar.return_value.execute.return_value = {"id": "n1", "threadId": "h1"}
        gmail.enviar(
            svc, "a@x.es", "Hola\r\nBcc: espia@x.es", "Cuerpo", hilo_id="h1",
            in_reply_to="<m1@x>\r\nX: y", referencias="<m0@x>",
        )
        cuerpo = enviar.call_args.kwargs["body"]
        self.assertEqual(cuerpo["threadId"], "h1")
        crudo = base64.urlsafe_b64decode(cuerpo["raw"]).decode()
        cabeceras = crudo.split("\n\n")[0]
        self.assertNotIn("\nBcc:", cabeceras)
        self.assertIn("Subject: Hola Bcc: espia@x.es", cabeceras)
        self.assertIn("In-Reply-To:", cabeceras)
        self.assertIn("References: <m0@x> <m1@x> X: y", cabeceras)


# ------------------------------------------------------------------ vistas

def msg(id="m1", remitente="Ana López <ana@cliente.es>", para="yo@gmail.com", asunto="Consulta", **kw):
    datos = {
        "id": id, "hilo": "h1", "asunto": asunto, "remitente": remitente,
        "fecha": datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc), "no_leido": False,
        "extracto": "…", "para": para, "cc": "", "responder_a": remitente,
        "message_id": "<abc@mail>", "referencias": "", "cuerpo": "Texto del correo <b>no html</b>",
        "adjuntos": ["a.pdf"],
    }
    datos.update(kw)
    return datos


class VistasBase(ConEntorno, TestCase):
    def setUp(self):
        super().setUp()
        U = get_user_model()
        self.user = U.objects.create_user("abogado", password="x")
        self.otro = U.objects.create_user("otro", password="x")
        self.client.force_login(self.user)
        self.cuenta = self.crear_cuenta(self.user, "yo@gmail.com")
        self.ana = Contacto.objects.create(nombre="Ana", apellidos="López", email="ana@cliente.es")
        self.luis = Contacto.objects.create(nombre="Luis", email="luis@x.es")
        self.svc = object()
        p = mock.patch.object(gmail, "servicio", return_value=self.svc)
        p.start()
        self.addCleanup(p.stop)

    def crear_cuenta(self, usuario, email):
        creds = Credentials(token="t", refresh_token="r", client_id="c", client_secret="s",
                            token_uri="https://oauth2.googleapis.com/token")
        c = CuentaGmail(usuario=usuario, email=email)
        c.guardar_credenciales(creds)
        c.save()
        return c


class AccesoTests(VistasBase):
    def test_requiere_login(self):
        self.client.logout()
        for nombre in ["correo:bandeja", "correo:conectar", "correo:redactar"]:
            self.assertEqual(self.client.get(reverse(nombre)).status_code, 302, nombre)

    def test_sin_cuenta_lleva_a_conectar(self):
        self.cuenta.delete()
        self.assertRedirects(self.client.get(reverse("correo:bandeja")), reverse("correo:conectar"))

    def test_credenciales_se_guardan_cifradas_y_se_recuperan(self):
        self.assertNotIn("refresh_token", self.cuenta.credenciales)
        self.assertEqual(self.cuenta.cargar_credenciales().refresh_token, "r")

    def test_permiso_revocado_borra_la_cuenta(self):
        with mock.patch.object(gmail, "servicio", side_effect=gmail.CuentaDesconectada):
            r = self.client.get(reverse("correo:bandeja"))
        self.assertRedirects(r, reverse("correo:conectar"))
        self.assertFalse(CuentaGmail.objects.filter(usuario=self.user).exists())

    def test_error_de_google_se_muestra(self):
        from googleapiclient.errors import HttpError
        resp = mock.Mock(status=403, reason="API no activada")
        with mock.patch.object(gmail, "listar_bandeja", side_effect=HttpError(resp, b"{}")):
            r = self.client.get(reverse("correo:bandeja"))
        self.assertEqual(r.status_code, 502)
        self.assertContains(r, "403", status_code=502)

    def test_metodos_que_cambian_cosas_exigen_post(self):
        for nombre in ["correo:iniciar_oauth", "correo:desconectar"]:
            self.assertEqual(self.client.get(reverse(nombre)).status_code, 405, nombre)
        self.assertEqual(self.client.get(reverse("correo:vincular", args=["m1"])).status_code, 405)
        self.assertEqual(self.client.get(reverse("correo:responder", args=["m1"])).status_code, 405)


class OAuthTests(VistasBase):
    def test_pagina_conectar_avisa_si_falta_configuracion(self):
        with mock.patch.dict(os.environ, {"GOOGLE_CLIENT_ID": ""}):
            r = self.client.get(reverse("correo:conectar"))
        self.assertContains(r, "GOOGLE_CLIENT_ID")
        self.assertNotContains(r, "secreto-de-prueba")

    def test_iniciar_redirige_a_google_con_parametros_seguros(self):
        r = self.client.post(reverse("correo:iniciar_oauth"))
        self.assertEqual(r.status_code, 302)
        url = urlparse(r["Location"])
        self.assertEqual(url.netloc, "accounts.google.com")
        q = parse_qs(url.query)
        self.assertEqual(q["access_type"], ["offline"])
        self.assertEqual(q["prompt"], ["consent"])
        self.assertEqual(q["code_challenge_method"], ["S256"])
        self.assertEqual(set(q["scope"][0].split()), set(conf.SCOPES))
        self.assertEqual(q["state"][0], self.client.session["gmail_oauth"]["state"])
        self.assertTrue(self.client.session["gmail_oauth"]["verifier"])

    def _callback(self, state="S", scopes=None, refresh="r", **extra):
        s = self.client.session
        s["gmail_oauth"] = {"state": "S", "verifier": "v"}
        s.save()
        self.cuenta.delete()
        creds = Credentials(token="t", refresh_token=refresh, client_id="c", client_secret="s",
                            token_uri="https://oauth2.googleapis.com/token")
        with mock.patch("correo.views.oauth.canjear", return_value=(creds, set(scopes or conf.SCOPES))), \
             mock.patch.object(gmail, "perfil_email", return_value="nuevo@gmail.com"):
            return self.client.get(reverse("correo:oauth_callback"), {"state": state, "code": "c", **extra})

    def test_callback_correcto_guarda_cuenta(self):
        r = self._callback()
        self.assertRedirects(r, reverse("correo:bandeja"), fetch_redirect_response=False)
        self.assertEqual(CuentaGmail.objects.get(usuario=self.user).email, "nuevo@gmail.com")

    def test_callback_con_state_incorrecto_se_rechaza(self):
        r = self._callback(state="OTRO")
        self.assertRedirects(r, reverse("correo:conectar"))
        self.assertFalse(CuentaGmail.objects.filter(usuario=self.user).exists())

    def test_callback_sin_sesion_previa_se_rechaza(self):
        self.cuenta.delete()
        r = self.client.get(reverse("correo:oauth_callback"), {"state": "S", "code": "c"})
        self.assertRedirects(r, reverse("correo:conectar"))
        self.assertFalse(CuentaGmail.objects.exists())

    def test_callback_con_permisos_incompletos_se_rechaza(self):
        r = self._callback(scopes=[conf.SCOPES[0]])
        self.assertRedirects(r, reverse("correo:conectar"))
        self.assertFalse(CuentaGmail.objects.filter(usuario=self.user).exists())

    def test_callback_sin_refresh_token_se_rechaza(self):
        r = self._callback(refresh=None)
        self.assertRedirects(r, reverse("correo:conectar"))
        self.assertFalse(CuentaGmail.objects.filter(usuario=self.user).exists())

    def test_callback_con_error_de_google(self):
        self.cuenta.delete()
        r = self.client.get(reverse("correo:oauth_callback"), {"error": "access_denied"})
        self.assertRedirects(r, reverse("correo:conectar"))

    def test_desconectar_revoca_y_borra(self):
        with mock.patch("correo.views.oauth.revocar") as revocar:
            self.client.post(reverse("correo:desconectar"))
        revocar.assert_called_once()
        self.assertFalse(CuentaGmail.objects.filter(usuario=self.user).exists())


class CorreoTests(VistasBase):
    def test_bandeja_muestra_correos_y_contactos_vinculados(self):
        m = {k: v for k, v in msg().items() if k != "cuerpo"}
        CorreoVinculado.objects.create(usuario=self.user, contacto=self.ana, mensaje_id="m1",
                                       fecha=m["fecha"], asunto="Consulta")
        with mock.patch.object(gmail, "listar_bandeja", return_value=([m], "TOKEN2")) as listar:
            r = self.client.get(reverse("correo:bandeja"), {"q": "from:ana", "page_token": "T1"})
        listar.assert_called_once_with(self.svc, "from:ana", "T1")
        self.assertContains(r, "Consulta")
        self.assertContains(r, "Ana López")
        self.assertContains(r, "page_token=TOKEN2")

    def test_mensaje_no_ejecuta_html_y_sugiere_contacto(self):
        with mock.patch.object(gmail, "obtener_mensaje", return_value=msg()):
            r = self.client.get(reverse("correo:mensaje", args=["m1"]))
        self.assertContains(r, "&lt;b&gt;no html&lt;/b&gt;")
        self.assertNotContains(r, "<b>no html</b>")
        self.assertEqual(list(r.context["sugeridos"]), [self.ana])
        self.assertEqual(r.context["form_vincular"].initial["contacto"], self.ana.pk)

    def test_mensaje_inexistente_da_404(self):
        with mock.patch.object(gmail, "obtener_mensaje", side_effect=gmail.MensajeNoEncontrado):
            self.assertEqual(self.client.get(reverse("correo:mensaje", args=["nada"])).status_code, 404)

    def test_vincular_crea_vinculo_y_accion_y_es_idempotente(self):
        with mock.patch.object(gmail, "obtener_mensaje", return_value=msg()):
            url = reverse("correo:vincular", args=["m1"])
            self.client.post(url, {"contacto": self.ana.pk})
            self.client.post(url, {"contacto": self.ana.pk})
        self.assertEqual(CorreoVinculado.objects.filter(contacto=self.ana).count(), 1)
        accion = Accion.objects.get(contacto=self.ana)
        self.assertEqual(accion.tipo, Accion.Tipo.EMAIL)
        self.assertIn("recibido de", accion.descripcion)
        self.assertIn("Consulta", accion.descripcion)

    def test_vincular_correo_enviado_por_mi(self):
        with mock.patch.object(gmail, "obtener_mensaje", return_value=msg(remitente="yo@gmail.com", para="ana@cliente.es")):
            self.client.post(reverse("correo:vincular", args=["m1"]), {"contacto": self.ana.pk})
        self.assertTrue(CorreoVinculado.objects.get().enviado)
        self.assertIn("enviado a", Accion.objects.get().descripcion)

    def test_los_vinculos_de_otro_usuario_no_se_ven(self):
        CorreoVinculado.objects.create(usuario=self.otro, contacto=self.luis, mensaje_id="m1",
                                       fecha=msg()["fecha"])
        with mock.patch.object(gmail, "obtener_mensaje", return_value=msg()):
            r = self.client.get(reverse("correo:mensaje", args=["m1"]))
        self.assertEqual(list(r.context["vinculos"]), [])

    def test_redactar_envia_y_vincula(self):
        with mock.patch.object(gmail, "enviar", return_value={"id": "n1", "threadId": "h9"}) as enviar:
            r = self.client.post(reverse("correo:redactar"), {
                "contacto": self.ana.pk, "para": "", "asunto": "Documentos\nBcc: x@x.es", "cuerpo": "Buenas"})
        self.assertRedirects(r, reverse("correo:bandeja"), fetch_redirect_response=False)
        enviar.assert_called_once_with(self.svc, "ana@cliente.es", "Documentos Bcc: x@x.es", "Buenas")
        v = CorreoVinculado.objects.get()
        self.assertTrue(v.enviado)
        self.assertEqual(v.mensaje_id, "n1")
        self.assertEqual(Accion.objects.get(contacto=self.ana).tipo, Accion.Tipo.EMAIL)

    def test_redactar_sin_vincular_no_toca_el_historial(self):
        with mock.patch.object(gmail, "enviar", return_value={"id": "n1"}):
            self.client.post(reverse("correo:redactar"), {"para": "a@x.es, b@x.es", "asunto": "Hola", "cuerpo": "x"})
        self.assertEqual(Accion.objects.count(), 0)

    def test_redactar_valida_destinatarios(self):
        with mock.patch.object(gmail, "enviar") as enviar:
            r = self.client.post(reverse("correo:redactar"), {"para": "no-es-un-correo", "asunto": "a", "cuerpo": "b"})
            self.assertEqual(r.status_code, 200)
            r = self.client.post(reverse("correo:redactar"), {"para": "", "asunto": "a", "cuerpo": "b"})
            self.assertEqual(r.status_code, 200)
            r = self.client.post(reverse("correo:redactar"), {"para": "a@x.es\nBcc: b@x.es", "asunto": "a", "cuerpo": "b"})
            self.assertEqual(r.status_code, 200)
        enviar.assert_not_called()

    def test_redactar_desde_contacto_prerrellena(self):
        r = self.client.get(reverse("correo:redactar"), {"contacto": self.ana.pk})
        self.assertEqual(r.context["form"].initial, {"contacto": self.ana.pk, "para": "ana@cliente.es"})

    def test_responder_usa_hilo_y_vincula_a_los_mismos_contactos(self):
        CorreoVinculado.objects.create(usuario=self.user, contacto=self.ana, mensaje_id="m1",
                                       fecha=msg()["fecha"])
        with mock.patch.object(gmail, "obtener_mensaje", return_value=msg()), \
             mock.patch.object(gmail, "enviar", return_value={"id": "r1", "threadId": "h1"}) as enviar:
            self.client.post(reverse("correo:responder", args=["m1"]), {"cuerpo": "Gracias"})
        enviar.assert_called_once_with(self.svc, "ana@cliente.es", "Re: Consulta", "Gracias",
                                       hilo_id="h1", in_reply_to="<abc@mail>", referencias="")
        self.assertEqual(CorreoVinculado.objects.filter(contacto=self.ana).count(), 2)
        self.assertTrue(CorreoVinculado.objects.get(mensaje_id="r1").enviado)

    def test_pestanas_de_navegacion(self):
        with mock.patch.object(gmail, "listar_bandeja", return_value=([], None)):
            r = self.client.get(reverse("correo:bandeja"))
        self.assertContains(r, 'class="activa">Correo')
        self.assertNotContains(r, 'class="activa">Contactos')


class FechasEnCorreoTests(VistasBase):
    def mensaje(self, **kw):
        return msg(fecha=datetime(2026, 12, 4, 9, 0, tzinfo=timezone.utc), **kw)

    def ver(self, m, hoy=datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)):
        with mock.patch.object(gmail, "obtener_mensaje", return_value=m), \
             mock.patch("django.utils.timezone.now", return_value=hoy):
            return self.client.get(reverse("correo:mensaje", args=[m["id"]]))

    def test_detecta_fechas_y_enlaza_con_la_agenda_rellenada(self):
        r = self.ver(self.mensaje(cuerpo="Podemos vernos el 15 de diciembre a las 10:30 en el despacho."))
        self.assertEqual(len(r.context["fechas"]), 1)
        url = urlparse(r.context["fechas"][0]["url"])
        self.assertEqual(url.path, reverse("agenda:crear"))
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        self.assertEqual(q["fecha"], "2026-12-15")
        self.assertEqual(q["hora"], "10:30")
        self.assertEqual(q["titulo"], "Consulta")
        self.assertEqual(q["correo_id"], "m1")
        self.assertEqual(q["contacto"], str(self.ana.pk))  # sugerido por el email del remitente
        self.assertContains(r, "Añadir a la agenda")

    def test_relativas_se_cuentan_desde_el_dia_del_correo_no_desde_hoy(self):
        # Correo del viernes 4/12: "el lunes" = 7/12. Hoy es 6/12, y el 7 sigue siendo futuro.
        r = self.ver(self.mensaje(cuerpo="Nos vemos el lunes a las 9"), hoy=datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc))
        self.assertEqual(r.context["fechas"][0]["candidato"].fecha.isoformat(), "2026-12-07")

    def test_fechas_ya_pasadas_no_se_ofrecen(self):
        r = self.ver(self.mensaje(cuerpo="Nos vemos el 15 de diciembre"), hoy=datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc))
        self.assertEqual(r.context["fechas"], [])
        self.assertNotContains(r, "Añadir a la agenda")

    def test_sin_fechas_no_hay_tarjeta(self):
        r = self.ver(self.mensaje(cuerpo="Gracias por todo."))
        self.assertNotContains(r, "<h2>Agenda</h2>")

    def test_eventos_ya_creados_desde_este_correo_aparecen(self):
        from agenda.models import Evento
        Evento.objects.create(titulo="Reunión con Ana", fecha=datetime(2026, 12, 15).date(),
                              correo_id="m1", usuario=self.user)
        Evento.objects.create(titulo="De otro usuario", fecha=datetime(2026, 12, 16).date(),
                              correo_id="m1", usuario=self.otro)
        r = self.ver(self.mensaje(cuerpo="Gracias."))
        self.assertContains(r, "Reunión con Ana")
        self.assertNotContains(r, "De otro usuario")

    def test_el_enlace_de_la_agenda_solo_lo_ve_quien_lo_creo(self):
        from agenda.models import Evento
        e = Evento.objects.create(titulo="X", fecha=datetime(2026, 12, 15).date(),
                                  correo_id="m1", correo_asunto="Consulta", usuario=self.otro)
        r = self.client.get(reverse("agenda:editar", args=[e.pk]))
        self.assertNotContains(r, "abrir correo")
        e.usuario = self.user
        e.save()
        r = self.client.get(reverse("agenda:editar", args=[e.pk]))
        self.assertContains(r, "abrir correo")


class CalendarioEnCuentaTests(VistasBase):
    def _callback(self, scopes):
        s = self.client.session
        s["gmail_oauth"] = {"state": "S", "verifier": "v"}
        s.save()
        self.cuenta.delete()
        creds = Credentials(token="t", refresh_token="r", client_id="c", client_secret="s",
                            token_uri="https://oauth2.googleapis.com/token")
        with mock.patch("correo.views.oauth.canjear", return_value=(creds, set(scopes))), \
             mock.patch.object(gmail, "perfil_email", return_value="nuevo@gmail.com"), \
             mock.patch.object(gmail, "listar_bandeja", return_value=([], None)):
            return self.client.get(reverse("correo:oauth_callback"), {"state": "S", "code": "c"}, follow=True)

    def test_se_pide_el_permiso_de_calendario(self):
        r = self.client.post(reverse("correo:iniciar_oauth"))
        scopes = set(parse_qs(urlparse(r["Location"]).query)["scope"][0].split())
        self.assertIn(conf.SCOPE_CALENDAR, scopes)

    def test_conexion_con_calendario_activa_la_sincronizacion(self):
        r = self._callback(conf.SCOPES)
        c = CuentaGmail.objects.get()
        self.assertTrue(c.tiene_calendario)
        self.assertTrue(c.calendario_activo)
        self.assertTrue(any("Google Calendar conectados" in str(m) for m in r.context["messages"]))

    def test_conexion_sin_calendario_sigue_valiendo_para_el_correo(self):
        r = self._callback(conf.SCOPES_GMAIL)
        c = CuentaGmail.objects.get()
        self.assertFalse(c.tiene_calendario)
        self.assertFalse(c.calendario_activo)
        self.assertTrue(any("sin permiso de calendario" in str(m) for m in r.context["messages"]))

    def test_activar_y_desactivar_la_sincronizacion(self):
        CuentaGmail.objects.update(permisos=" ".join(conf.SCOPES), calendario_activo=False)
        self.client.post(reverse("correo:calendario_alternar"))
        self.assertTrue(CuentaGmail.objects.get().calendario_activo)
        self.client.post(reverse("correo:calendario_alternar"))
        self.assertFalse(CuentaGmail.objects.get().calendario_activo)
        self.assertEqual(self.client.get(reverse("correo:calendario_alternar")).status_code, 405)

    def test_no_se_puede_activar_sin_el_permiso(self):
        CuentaGmail.objects.update(permisos=" ".join(conf.SCOPES_GMAIL), calendario_activo=False)
        r = self.client.post(reverse("correo:calendario_alternar"), follow=True)
        self.assertFalse(CuentaGmail.objects.get().calendario_activo)
        self.assertTrue(any("Falta el permiso" in str(m) for m in r.context["messages"]))

    def test_la_pagina_de_cuenta_explica_el_estado(self):
        CuentaGmail.objects.update(permisos=" ".join(conf.SCOPES_GMAIL))
        self.assertContains(self.client.get(reverse("correo:conectar")), "Volver a conectar con Google")
        CuentaGmail.objects.update(permisos=" ".join(conf.SCOPES), calendario_activo=True)
        r = self.client.get(reverse("correo:conectar"))
        self.assertContains(r, "activada")
        self.assertContains(r, "privados")
