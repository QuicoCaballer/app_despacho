from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import Accion, Contacto


class HistorialTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("abogado", password="x")
        self.client.force_login(self.user)
        self.contacto = Contacto.objects.create(nombre="Ana", apellidos="López")

    def test_requiere_login(self):
        self.client.logout()
        url = reverse("contactos:historial", args=[self.contacto.pk])
        self.assertEqual(self.client.get(url).status_code, 302)

    def test_crear_contacto_registra_accion(self):
        self.client.post(reverse("contactos:crear"), {"nombre": "Luis", "tipo": "cliente"})
        luis = Contacto.objects.get(nombre="Luis")
        accion = luis.acciones.get()
        self.assertEqual(accion.tipo, Accion.Tipo.CREACION)
        self.assertTrue(accion.automatica)
        self.assertEqual(accion.usuario, self.user)

    def test_editar_registra_campos_cambiados(self):
        self.client.post(
            reverse("contactos:editar", args=[self.contacto.pk]),
            {"nombre": "Ana", "apellidos": "López", "tipo": "cliente", "telefono": "600"},
        )
        accion = self.contacto.acciones.get()
        self.assertEqual(accion.tipo, Accion.Tipo.EDICION)
        self.assertIn("teléfono", accion.descripcion.lower())

    def test_editar_sin_cambios_no_registra(self):
        self.client.post(
            reverse("contactos:editar", args=[self.contacto.pk]),
            {"nombre": "Ana", "apellidos": "López", "tipo": "cliente"},
        )
        self.assertEqual(self.contacto.acciones.count(), 0)

    def test_anadir_accion_manual(self):
        url = reverse("contactos:historial", args=[self.contacto.pk])
        r = self.client.post(
            url,
            {"tipo": "llamada", "fecha": "2026-12-01T10:30", "descripcion": "Llamada sobre la demanda"},
        )
        self.assertRedirects(r, url)
        accion = self.contacto.acciones.get()
        self.assertEqual(accion.tipo, Accion.Tipo.LLAMADA)
        self.assertFalse(accion.automatica)
        self.assertEqual(accion.usuario, self.user)
        self.assertContains(self.client.get(url), "Llamada sobre la demanda")

    def test_no_se_puede_anadir_tipo_automatico(self):
        url = reverse("contactos:historial", args=[self.contacto.pk])
        self.client.post(
            url, {"tipo": "creacion", "fecha": "2026-12-01T10:30", "descripcion": "x"}
        )
        self.assertEqual(self.contacto.acciones.count(), 0)

    def test_historial_de_otro_contacto_no_se_mezcla(self):
        otro = Contacto.objects.create(nombre="Otro")
        Accion.objects.create(contacto=otro, tipo="nota", descripcion="privado")
        r = self.client.get(reverse("contactos:historial", args=[self.contacto.pk]))
        self.assertNotContains(r, "privado")


class DatosPruebaTests(TestCase):
    def test_cargar_y_borrar_solo_toca_datos_de_prueba(self):
        from django.core.management import call_command

        real = Contacto.objects.create(nombre="Real", notas="nota mía")
        call_command("cargar_datos_prueba", verbosity=0)
        self.assertGreater(Contacto.objects.filter(notas__startswith="[PRUEBA]").count(), 20)
        self.assertGreater(Accion.objects.count(), 50)

        # Repetirlo no duplica
        total = Contacto.objects.count()
        call_command("cargar_datos_prueba", verbosity=0)
        self.assertEqual(Contacto.objects.count(), total)

        call_command("cargar_datos_prueba", "--borrar", verbosity=0)
        self.assertEqual(list(Contacto.objects.all()), [real])


class HistorialGeneralTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("abogado", password="x")
        self.client.force_login(self.user)
        self.ana = Contacto.objects.create(nombre="Ana", apellidos="López")
        self.luis = Contacto.objects.create(nombre="Luis", apellidos="Gil")
        self.url = reverse("contactos:historial_general")

    def test_requiere_login(self):
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)

    def test_portada_redirige_al_historial(self):
        self.assertRedirects(self.client.get("/"), self.url)

    def test_orden_y_enlace_al_contacto(self):
        from datetime import timedelta
        from django.utils import timezone

        ahora = timezone.now()
        Accion.objects.create(contacto=self.ana, tipo="nota", descripcion="vieja", fecha=ahora - timedelta(days=5))
        Accion.objects.create(contacto=self.luis, tipo="nota", descripcion="reciente", fecha=ahora)
        r = self.client.get(self.url)
        acciones = list(r.context["object_list"])
        self.assertEqual([a.descripcion for a in acciones], ["reciente", "vieja"])
        self.assertContains(r, reverse("contactos:historial", args=[self.luis.pk]))
        self.assertContains(r, reverse("contactos:historial", args=[self.ana.pk]))

    def test_filtros(self):
        Accion.objects.create(contacto=self.ana, tipo="llamada", descripcion="hablamos del contrato")
        Accion.objects.create(contacto=self.luis, tipo="email", descripcion="enviado el escrito")
        r = self.client.get(self.url, {"tipo": "llamada"})
        self.assertEqual(len(r.context["object_list"]), 1)
        r = self.client.get(self.url, {"q": "gil"})
        self.assertEqual([a.contacto for a in r.context["object_list"]], [self.luis])
        r = self.client.get(self.url, {"q": "contrato"})
        self.assertEqual([a.contacto for a in r.context["object_list"]], [self.ana])

    def test_pestanas(self):
        self.assertContains(self.client.get(self.url), 'class="activa">Historial')
        self.assertContains(self.client.get(reverse("contactos:lista")), 'class="activa">Contactos')
