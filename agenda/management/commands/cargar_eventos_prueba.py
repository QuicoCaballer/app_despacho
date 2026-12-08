import random
from datetime import time, timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from agenda.models import Evento
from contactos.models import Contacto

MARCA = "[PRUEBA]"

PLANTILLAS = {
    "reunion": ["Reunión con {c}", "Primera cita con {c}", "Revisión del caso de {c}", "Firma de documentos con {c}"],
    "llamada": ["Llamar a {c}", "Llamada de seguimiento a {c}", "Pedir documentación a {c}"],
    "plazo": ["Plazo: contestación a la demanda ({c})", "Plazo: presentar recurso ({c})", "Vence el plazo de alegaciones ({c})", "Plazo: aportar documentación ({c})"],
    "vista": ["Vista oral — {c}", "Juicio — {c}", "Audiencia previa — {c}"],
    "otro": ["Entrega de escritos en el juzgado", "Gestión en el registro", "Formación interna"],
}
LUGARES = ["Despacho", "Juzgado de Valencia", "Videollamada", "Oficina del cliente", ""]


def borrar_prueba():
    return Evento.objects.filter(descripcion__startswith=MARCA).delete()


class Command(BaseCommand):
    help = (
        "Crea eventos de ejemplo alrededor de la fecha actual. Llevan la marca "
        "[PRUEBA] en la descripción, así que --borrar solo elimina esos."
    )

    def add_arguments(self, parser):
        parser.add_argument("--borrar", action="store_true", help="Elimina los eventos de prueba.")

    @transaction.atomic
    def handle(self, *args, **opts):
        borrar_prueba()
        if opts["borrar"]:
            self.stdout.write(self.style.SUCCESS("Eventos de prueba eliminados."))
            return

        rng = random.Random(7)
        hoy = timezone.localdate()
        contactos = list(Contacto.objects.filter(tipo="cliente", notas__startswith="[PRUEBA]")) or list(
            Contacto.objects.all()[:15]
        )
        tipos = ["reunion"] * 8 + ["llamada"] * 7 + ["plazo"] * 6 + ["vista"] * 3 + ["otro"] * 2
        creados = 0
        for i in range(34):
            tipo = rng.choice(tipos)
            c = rng.choice(contactos) if contactos and not (tipo == "otro") else None
            nombre = str(c) if c else ""
            fecha = hoy + timedelta(days=rng.randint(-12, 40))
            if fecha.weekday() >= 5:  # sin fines de semana, salvo algún despiste
                fecha += timedelta(days=7 - fecha.weekday()) if rng.random() < 0.9 else timedelta(0)
            todo_el_dia = tipo == "plazo" or rng.random() < 0.1
            hora = None if todo_el_dia else time(rng.choice([9, 10, 11, 12, 16, 17, 18]), rng.choice([0, 30]))
            fin = None
            if hora and tipo in ("reunion", "vista") and rng.random() < 0.7:
                fin = time(min(hora.hour + 1, 21), hora.minute)
            Evento.objects.create(
                titulo=rng.choice(PLANTILLAS[tipo]).format(c=nombre or "el despacho"),
                tipo=tipo,
                fecha=fecha,
                hora=hora,
                hora_fin=fin,
                lugar=rng.choice(LUGARES) if tipo != "plazo" else "",
                descripcion=f"{MARCA} Evento ficticio para pruebas.",
                contacto=c,
                completado=fecha < hoy and rng.random() < 0.6,
            )
            creados += 1
        # Un día con muchos eventos, para ver cómo se apretan en la cuadrícula
        for h in (9, 10, 12, 16, 18):
            Evento.objects.create(
                titulo=f"Cita {h}:00", tipo="reunion", fecha=hoy + timedelta(days=3 if (hoy + timedelta(days=3)).weekday() < 5 else 5),
                hora=time(h, 0), descripcion=f"{MARCA} Día cargado.", contacto=rng.choice(contactos) if contactos else None,
            )
            creados += 1
        self.stdout.write(self.style.SUCCESS(f"Creados {creados} eventos de prueba."))
