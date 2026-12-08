from datetime import date, time
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from contactos.models import Accion, Contacto

from .fechas import detectar_fechas
from .models import Evento

REF = date(2026, 12, 4)  # viernes


def uno(texto, ref=REF):
    r = detectar_fechas(texto, ref)
    assert len(r) == 1, r
    return r[0]


class DetectorTests(SimpleTestCase):
    def test_fecha_con_mes_y_hora(self):
        c = uno("Nos vemos el 15 de diciembre a las 10:30 en el despacho.")
        self.assertEqual((c.fecha, c.hora), (date(2026, 12, 15), time(10, 30)))

    def test_dia_de_la_semana_no_duplica(self):
        c = uno("El martes 15 de diciembre de 2026 a las 17h firmamos.")
        self.assertEqual((c.fecha, c.hora), (date(2026, 12, 15), time(17, 0)))

    def test_numericas(self):
        self.assertEqual(uno("Podría ser el 15/12/2026 a las 9").fecha, date(2026, 12, 15))
        self.assertEqual(uno("Te llamo el 20/12.").fecha, date(2026, 12, 20))
        self.assertEqual(uno("Fecha 2026-12-22 a las 08:15").hora, time(8, 15))
        self.assertEqual(uno("el 3-1-2027").fecha, date(2027, 1, 3))

    def test_relativas_cuentan_desde_la_fecha_del_correo(self):
        self.assertEqual(uno("Mañana a las 10 de la mañana").fecha, date(2026, 12, 5))
        self.assertEqual(uno("Pasado mañana tenemos la vista").fecha, date(2026, 12, 6))
        self.assertEqual(uno("Nos vemos el próximo lunes").fecha, date(2026, 12, 7))
        self.assertEqual(uno("el viernes a las 12").fecha, date(2026, 12, 11))  # hoy es viernes
        self.assertEqual(uno("Mañana te llamo", date(2026, 12, 20)).fecha, date(2026, 12, 21))

    def test_manana_como_franja_no_es_fecha(self):
        self.assertEqual(detectar_fechas("Por la mañana estoy libre, de lunes a viernes", REF), [])
        c = uno("Mañana por la mañana a las 10 pasamos por allí")
        self.assertEqual((c.fecha, c.hora), (date(2026, 12, 5), time(10, 0)))

    def test_dia_de_la_semana_con_numero_y_dia_suelto(self):
        self.assertEqual(uno("El martes 15 nos vemos").fecha, date(2026, 12, 15))
        self.assertEqual(uno("El plazo vence el día 18.").fecha, date(2026, 12, 18))
        # el miércoles 15 no existe en diciembre de 2026: no se inventa nada cercano
        self.assertEqual(detectar_fechas("el miércoles 15 a las 10", REF), [])
        # tampoco se reinterpreta como "próximo martes" una fecha pasada con día de la semana
        self.assertEqual(detectar_fechas("el martes 1 de diciembre a las 10", REF), [])

    def test_horas(self):
        self.assertEqual(uno("A las 5 de la tarde del 15 de diciembre").hora, time(17, 0))
        self.assertEqual(uno("el 15 de diciembre a las 5").hora, time(17, 0))
        self.assertEqual(uno("el 15 de diciembre a las 10 de la noche").hora, time(22, 0))
        self.assertEqual(uno("el 15 de diciembre\na las 10:30h").hora, time(10, 30))
        self.assertIsNone(uno("el 15 de diciembre, sin hora").hora)

    def test_dos_fechas_cada_una_con_su_hora(self):
        r = detectar_fechas("El 15 de diciembre a las 10:00 o el 17 de diciembre a las 12:30", REF)
        self.assertEqual([(c.fecha.day, c.hora) for c in r], [(15, time(10, 0)), (17, time(12, 30))])

    def test_pasado_y_futuro_lejano(self):
        self.assertEqual(detectar_fechas("Ayer era el 1 de diciembre", REF), [])
        self.assertEqual(uno("El 10 de enero tenemos la audiencia").fecha, date(2027, 1, 10))
        self.assertEqual(detectar_fechas("el 3 de marzo de 2020", REF), [])
        self.assertEqual(detectar_fechas("el 3 de marzo de 2031", REF), [])

    def test_ruido_que_no_son_fechas(self):
        for t in ["Mi teléfono es 600 123 456", "Precio 3.50 euros", "ref 12/2026",
                  "IP 192.168.1.10", "Tiene 31/45 puntos"]:
            self.assertEqual(detectar_fechas(t, REF), [], t)

    def test_se_ignora_lo_citado(self):
        texto = "> El 20 de diciembre a las 11:00\nEl lun, 4 dic 2026 a las 10:00, Ana escribió:\nSin fechas."
        self.assertEqual(detectar_fechas(texto, REF), [])
        self.assertEqual(detectar_fechas("Hola\n-----Mensaje original-----\nel 15 de diciembre", REF), [])

    def test_tipo_sugerido(self):
        self.assertEqual(uno("Te llamo el 20/12.").tipo, "llamada")
        self.assertEqual(uno("El plazo vence el día 18.").tipo, "plazo")
        self.assertEqual(uno("Tenemos la vista el 15 de diciembre").tipo, "vista")
        self.assertEqual(uno("Quedamos el 15 de diciembre").tipo, "reunion")


class AgendaTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("abogado", password="x")
        self.client.force_login(self.user)
        self.ana = Contacto.objects.create(nombre="Ana", apellidos="López")

    def datos(self, **extra):
        d = {"titulo": "Reunión con Ana", "tipo": "reunion", "fecha": "2026-12-15",
             "hora": "10:30", "contacto": self.ana.pk}
        d.update(extra)
        return d

    def test_requiere_login(self):
        self.client.logout()
        for url in ["agenda:mes", "agenda:crear"]:
            self.assertEqual(self.client.get(reverse(url)).status_code, 302, url)

    def test_crear_evento_con_contacto_anota_el_historial(self):
        r = self.client.post(reverse("agenda:crear"), self.datos())
        self.assertRedirects(r, reverse("agenda:mes") + "?mes=2026-12")
        e = Evento.objects.get()
        self.assertEqual((e.hora, e.usuario, e.tipo), (time(10, 30), self.user, "reunion"))
        a = Accion.objects.get(contacto=self.ana)
        self.assertEqual(a.tipo, Accion.Tipo.REUNION)
        self.assertIn("15/12/2026 a las 10:30", a.descripcion)

    def test_evento_sin_contacto_ni_hora(self):
        self.client.post(reverse("agenda:crear"), self.datos(contacto="", hora="", tipo="plazo", titulo="Recurso"))
        e = Evento.objects.get()
        self.assertIsNone(e.hora)
        self.assertEqual(Accion.objects.count(), 0)

    def test_validacion_de_horas_y_correo_id(self):
        for extra in [{"hora_fin": "09:00"}, {"hora": "", "hora_fin": "11:00"}, {"correo_id": "../x"}, {"fecha": ""}, {"titulo": ""}]:
            r = self.client.post(reverse("agenda:crear"), self.datos(**extra))
            self.assertEqual(r.status_code, 200, extra)
        self.assertEqual(Evento.objects.count(), 0)

    def test_formulario_prerrellenado_desde_la_url(self):
        r = self.client.get(reverse("agenda:crear"), {
            "fecha": "2026-12-15", "hora": "10:30", "tipo": "vista", "titulo": "Cita",
            "contacto": self.ana.pk, "correo_id": "abc123", "correo_asunto": "Asunto"})
        self.assertEqual(r.context["form"].initial["tipo"], "vista")
        self.assertEqual(r.context["form"].initial["contacto"], self.ana.pk)
        self.assertContains(r, 'value="2026-12-15"')
        self.assertContains(r, 'value="10:30"')
        r = self.client.get(reverse("agenda:crear"), {"tipo": "inventado", "contacto": "999"})
        self.assertEqual(r.context["form"].initial["tipo"], "reunion")
        self.assertNotIn("contacto", r.context["form"].initial)

    def test_editar_y_borrar(self):
        e = Evento.objects.create(titulo="A", fecha=date(2026, 12, 15))
        self.client.post(reverse("agenda:editar", args=[e.pk]), self.datos(titulo="B"))
        e.refresh_from_db()
        self.assertEqual(e.titulo, "B")
        self.assertEqual(self.client.get(reverse("agenda:borrar", args=[e.pk])).status_code, 200)
        self.client.post(reverse("agenda:borrar", args=[e.pk]))
        self.assertFalse(Evento.objects.exists())

    def test_marcar_hecho_y_redireccion_segura(self):
        e = Evento.objects.create(titulo="A", fecha=date(2026, 12, 15))
        url = reverse("agenda:hecho", args=[e.pk])
        self.assertEqual(self.client.get(url).status_code, 405)
        r = self.client.post(url, {"next": "https://malo.example/"})
        self.assertRedirects(r, reverse("agenda:mes") + "?mes=2026-12", fetch_redirect_response=False)
        e.refresh_from_db()
        self.assertTrue(e.completado)
        self.client.post(url)
        e.refresh_from_db()
        self.assertFalse(e.completado)

    def test_mes_coloca_los_eventos_en_su_dia(self):
        Evento.objects.create(titulo="Dentro", fecha=date(2026, 12, 15), hora=time(9, 0))
        Evento.objects.create(titulo="Mes pasado", fecha=date(2026, 11, 20))
        Evento.objects.create(titulo="Borde", fecha=date(2026, 11, 30))  # lunes, visible en la cuadrícula de diciembre
        r = self.client.get(reverse("agenda:mes"), {"mes": "2026-12"})
        dias = {d["fecha"]: d for sem in r.context["semanas"] for d in sem}
        self.assertEqual([e.titulo for e in dias[date(2026, 12, 15)]["eventos"]], ["Dentro"])
        self.assertEqual([e.titulo for e in dias[date(2026, 11, 30)]["eventos"]], ["Borde"])
        self.assertFalse(dias[date(2026, 11, 30)]["en_mes"])
        self.assertNotIn(date(2026, 11, 20), dias)
        self.assertEqual(r.context["titulo_mes"], "diciembre 2026")
        self.assertEqual((r.context["anterior"], r.context["siguiente"]), ("2026-11", "2027-01"))
        self.assertTrue(all(len(sem) == 7 for sem in r.context["semanas"]))

    def test_mes_invalido_usa_el_actual(self):
        self.assertEqual(self.client.get(reverse("agenda:mes"), {"mes": "basura"}).status_code, 200)
        self.assertEqual(self.client.get(reverse("agenda:mes"), {"mes": "2026-13"}).status_code, 200)

    def test_proximos_y_plazos_vencidos(self):
        hoy = date(2026, 12, 4)
        with mock.patch("django.utils.timezone.localdate", return_value=hoy):
            Evento.objects.create(titulo="Futuro", fecha=date(2026, 12, 10))
            Evento.objects.create(titulo="Hecho", fecha=date(2026, 12, 11), completado=True)
            Evento.objects.create(titulo="Pasado reunión", fecha=date(2026, 12, 1))
            Evento.objects.create(titulo="Plazo vencido", fecha=date(2026, 12, 1), tipo="plazo")
            Evento.objects.create(titulo="Plazo cumplido", fecha=date(2026, 12, 1), tipo="plazo", completado=True)
            r = self.client.get(reverse("agenda:mes"))
        self.assertEqual([e.titulo for e in r.context["proximos"]], ["Futuro"])
        self.assertEqual([e.titulo for e in r.context["vencidos"]], ["Plazo vencido"])

    def test_pestana_agenda_activa(self):
        self.assertContains(self.client.get(reverse("agenda:mes")), 'class="activa">Agenda')


class DatosPruebaTests(TestCase):
    def test_cargar_y_borrar_solo_toca_eventos_de_prueba(self):
        from django.core.management import call_command

        real = Evento.objects.create(titulo="Mío", fecha=date(2026, 12, 20), descripcion="nota mía")
        call_command("cargar_eventos_prueba", verbosity=0)
        n = Evento.objects.count()
        self.assertGreater(n, 30)
        call_command("cargar_eventos_prueba", verbosity=0)
        self.assertEqual(Evento.objects.count(), n)  # no duplica
        call_command("cargar_eventos_prueba", "--borrar", verbosity=0)
        self.assertEqual(list(Evento.objects.all()), [real])
