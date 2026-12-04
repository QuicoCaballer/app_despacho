from django.contrib.auth.mixins import LoginRequiredMixin
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.urls import reverse, reverse_lazy
from django.views.generic import CreateView, DeleteView, ListView, UpdateView

from .forms import AccionForm
from .models import Accion, Contacto

CAMPOS = ["nombre", "apellidos", "tipo", "email", "telefono", "direccion", "notas"]

ETIQUETAS = {
    "nombre": "nombre",
    "apellidos": "apellidos",
    "tipo": "tipo",
    "email": "email",
    "telefono": "teléfono",
    "direccion": "dirección",
    "notas": "notas",
}


class ContactoListView(LoginRequiredMixin, ListView):
    model = Contacto
    paginate_by = 20

    def get_queryset(self):
        qs = super().get_queryset()
        q = self.request.GET.get("q", "").strip()
        tipo = self.request.GET.get("tipo", "")
        if q:
            qs = qs.filter(
                Q(nombre__icontains=q)
                | Q(apellidos__icontains=q)
                | Q(email__icontains=q)
                | Q(telefono__icontains=q)
            )
        if tipo:
            qs = qs.filter(tipo=tipo)
        return qs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["q"] = self.request.GET.get("q", "").strip()
        ctx["tipo_actual"] = self.request.GET.get("tipo", "")
        ctx["tipos"] = Contacto.Tipo.choices
        return ctx


class ContactoCreateView(LoginRequiredMixin, CreateView):
    model = Contacto
    fields = CAMPOS
    success_url = reverse_lazy("contactos:lista")

    def form_valid(self, form):
        respuesta = super().form_valid(form)
        Accion.objects.create(
            contacto=self.object,
            tipo=Accion.Tipo.CREACION,
            descripcion=f"Contacto creado como {self.object.get_tipo_display().lower()}.",
            usuario=self.request.user,
            automatica=True,
        )
        return respuesta


class ContactoUpdateView(LoginRequiredMixin, UpdateView):
    model = Contacto
    fields = CAMPOS
    success_url = reverse_lazy("contactos:lista")

    def form_valid(self, form):
        cambiados = [ETIQUETAS.get(campo, campo) for campo in form.changed_data]
        respuesta = super().form_valid(form)
        if cambiados:
            Accion.objects.create(
                contacto=self.object,
                tipo=Accion.Tipo.EDICION,
                descripcion="Campos modificados: " + ", ".join(cambiados) + ".",
                usuario=self.request.user,
                automatica=True,
            )
        return respuesta


class ContactoDeleteView(LoginRequiredMixin, DeleteView):
    model = Contacto
    success_url = reverse_lazy("contactos:lista")


class ContactoHistorialView(LoginRequiredMixin, CreateView):
    """Historial de acciones de un contacto, con formulario para añadir una."""

    model = Accion
    form_class = AccionForm
    template_name = "contactos/contacto_historial.html"

    def dispatch(self, request, *args, **kwargs):
        self.contacto = get_object_or_404(Contacto, pk=kwargs["pk"])
        return super().dispatch(request, *args, **kwargs)

    def form_valid(self, form):
        form.instance.contacto = self.contacto
        form.instance.usuario = self.request.user
        return super().form_valid(form)

    def get_success_url(self):
        return reverse("contactos:historial", args=[self.contacto.pk])

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["contacto"] = self.contacto
        ctx["acciones"] = self.contacto.acciones.select_related("usuario")
        return ctx


class HistorialGeneralView(LoginRequiredMixin, ListView):
    """Últimas acciones de todos los contactos, de más reciente a más antigua."""

    model = Accion
    template_name = "contactos/accion_list.html"
    paginate_by = 25

    def get_queryset(self):
        qs = Accion.objects.select_related("contacto", "usuario")
        q = self.request.GET.get("q", "").strip()
        tipo = self.request.GET.get("tipo", "")
        if q:
            qs = qs.filter(
                Q(contacto__nombre__icontains=q)
                | Q(contacto__apellidos__icontains=q)
                | Q(descripcion__icontains=q)
            )
        if tipo:
            qs = qs.filter(tipo=tipo)
        return qs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["q"] = self.request.GET.get("q", "").strip()
        ctx["tipo_actual"] = self.request.GET.get("tipo", "")
        ctx["tipos"] = Accion.Tipo.choices
        return ctx
