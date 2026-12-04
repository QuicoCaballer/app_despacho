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
