import random
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from contactos.models import Accion, Contacto

MARCA = "[PRUEBA]"

# (nombre, apellidos, tipo)
CONTACTOS = [
    ("María", "García Soler", "cliente"),
    ("Antonio", "Martínez Ferrer", "cliente"),
    ("Carmen", "López Navarro", "cliente"),
    ("José", "Sánchez Pastor", "cliente"),
    ("Laura", "Fernández Gil", "cliente"),
    ("Manuel", "Ruiz Montoya", "cliente"),
    ("Elena", "Moreno Cano", "cliente"),
    ("Francisco", "Jiménez Ortega", "cliente"),
    ("Pilar", "Alonso Marín", "cliente"),
    ("David", "Romero Vidal", "cliente"),
    ("Isabel", "Torres Beltrán", "cliente"),
    ("Javier", "Domínguez Peris", "cliente"),
    ("Lucía", "Vázquez Server", "cliente"),
    ("Rafael", "Ramos Climent", "cliente"),
    ("Marta", "Gil Tormo", "cliente"),
    ("Sergio", "Blasco Mateu", "procurador"),
    ("Cristina", "Ibáñez Roig", "procurador"),
    ("Juzgado de Primera Instancia nº 5 de Valencia", "", "juzgado"),
    ("Juzgado de lo Social nº 2 de Valencia", "", "juzgado"),
    ("Audiencia Provincial de Valencia", "Sección 9ª", "juzgado"),
    ("Juzgado de Instrucción nº 3 de Sagunto", "", "juzgado"),
    ("Pablo", "Escrivá Llopis", "parte_contraria"),
    ("Inmaculada", "Cervera Bou", "parte_contraria"),
    ("Aseguradora Levante", "S.A.", "parte_contraria"),
    ("Vicente", "Part Gascó", "perito"),
    ("Ana", "Belda Sanchis", "perito"),
    ("Notaría Guillem", "", "otro"),
    ("Registro de la Propiedad nº 1", "Sagunto", "otro"),
    ("Gestoría Mediterráneo", "", "otro"),
    ("Tomás", "Ribera Sempere", "cliente"),  # contacto sin acciones (estado vacío)
]

ACCIONES = {
    "llamada": [
        "Llamada para informar del estado del procedimiento.",
        "Llamada para pedir documentación pendiente.",
        "Llamada para concertar cita en el despacho.",
        "Llamada sin respuesta, se deja mensaje.",
    ],
    "reunion": [
        "Reunión en el despacho para revisar la estrategia.",
        "Reunión previa a la vista oral.",
        "Primera reunión: exposición del caso y presupuesto.",
    ],
    "email": [
        "Enviado el borrador de la demanda para su revisión.",
        "Recibida la copia del contrato firmado.",
        "Enviada la factura de provisión de fondos.",
        "Confirmación de fecha de la vista.",
    ],
    "documento": [
        "Recibidas escrituras y nota simple.",
        "Presentado escrito en el juzgado.",
        "Notificación recibida y archivada en el expediente.",
        "Entregado el poder para pleitos firmado.",
    ],
    "nota": [
        "El cliente prefiere que le llamemos por las tardes.",
        "Pendiente de recibir el informe pericial.",
        "Posible acuerdo extrajudicial, a valorar la semana próxima.",
    ],
    "otro": [
        "Gestión realizada en el registro.",
        "Trámite presencial en el juzgado.",
    ],
}
PESOS = {"llamada": 30, "reunion": 12, "email": 25, "documento": 20, "nota": 10, "otro": 3}


def borrar_prueba():
    return Contacto.objects.filter(notas__startswith=MARCA).delete()


class Command(BaseCommand):
    help = (
        "Crea contactos e historial de ejemplo para probar la app. "
        "Todo lo creado lleva la marca [PRUEBA] en las notas, de modo que "
        "--borrar solo elimina datos de prueba y nunca contactos reales."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--borrar",
            action="store_true",
            help="Elimina los datos de prueba y no crea nada nuevo.",
        )

    @transaction.atomic
    def handle(self, *args, **opts):
        borrar_prueba()
        if opts["borrar"]:
            self.stdout.write(self.style.SUCCESS("Datos de prueba eliminados."))
            return

        rng = random.Random(42)
        ahora = timezone.now()
        usuarios = list(get_user_model().objects.filter(is_active=True)[:3]) or [None]
        tipos = list(PESOS)
        pesos = list(PESOS.values())

        n_acciones = 0
        for i, (nombre, apellidos, tipo) in enumerate(CONTACTOS):
            c = Contacto.objects.create(
                nombre=nombre,
                apellidos=apellidos,
                tipo=tipo,
                email=f"contacto{i + 1}@ejemplo.test" if tipo != "juzgado" else "",
                telefono=f"6{rng.randint(10, 99)} {rng.randint(100, 999)} {rng.randint(100, 999)}",
                direccion="Calle de Ejemplo, 12\n46500 Sagunto (Valencia)" if i % 3 == 0 else "",
                notas=f"{MARCA} Dato ficticio para pruebas.",
            )
            if nombre == "Tomás":
                continue  # sin historial, para ver el estado vacío

            creado = ahora - timedelta(days=rng.randint(60, 240), hours=rng.randint(0, 12))
            Contacto.objects.filter(pk=c.pk).update(creado=creado)

            filas = [
                Accion(
                    contacto=c,
                    tipo="creacion",
                    descripcion=f"Contacto creado como {c.get_tipo_display().lower()}.",
                    fecha=creado,
                    usuario=usuarios[0],
                    automatica=True,
                )
            ]
            # Los primeros contactos tienen mucho historial; el resto, poco.
            cantidad = rng.randint(12, 18) if i < 3 else rng.randint(1, 8)
            dias_max = (ahora - creado).days
            for _ in range(cantidad):
                t = rng.choices(tipos, pesos)[0]
                filas.append(
                    Accion(
                        contacto=c,
                        tipo=t,
                        descripcion=rng.choice(ACCIONES[t]),
                        fecha=ahora
                        - timedelta(days=rng.randint(0, max(dias_max, 1)), minutes=rng.randint(0, 600)),
                        usuario=rng.choice(usuarios),
                    )
                )
            if rng.random() < 0.5:
                filas.append(
                    Accion(
                        contacto=c,
                        tipo="edicion",
                        descripcion="Campos modificados: teléfono, email.",
                        fecha=creado + timedelta(days=rng.randint(1, max(dias_max, 2))),
                        usuario=rng.choice(usuarios),
                        automatica=True,
                    )
                )
            Accion.objects.bulk_create(filas)
            n_acciones += len(filas)

        self.stdout.write(
            self.style.SUCCESS(
                f"Creados {len(CONTACTOS)} contactos y {n_acciones} acciones de prueba."
            )
        )
